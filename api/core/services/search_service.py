import os
import time
import json
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime
from opensearchpy import OpenSearch, RequestsHttpConnection
from opensearchpy.exceptions import ConflictError, ConnectionError as OSConnectionError, ConnectionTimeout, NotFoundError, RequestError
from sqlalchemy.orm import Session

from core.models.models_per_tenant import Invoice, Client, Payment, Expense, BankStatement, InventoryItem, Reminder
from core.models.database import get_tenant_context
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import and_, or_
import re

logger = logging.getLogger(__name__)

def _looks_like_encrypted_data(value: str) -> bool:
    """
    Check if a value looks like encrypted data (base64 encoded).
    This is used to detect when decryption failed and we're showing raw encrypted data.
    """
    if not isinstance(value, str) or len(value) < 30:
        return False

    # Base64 pattern check
    base64_pattern = re.compile(r'^[A-Za-z0-9+/]*={0,2}$')

    # If it contains common plain text patterns, it's probably not encrypted
    if '@' in value and '.' in value:  # Looks like email
        return False
    if ' ' in value:  # Has spaces - likely plain text
        return False

    return base64_pattern.match(value) is not None and len(value) > 30

def _sanitize_value(value: str, fallback: str = '') -> str:
    """
    Sanitize a value for search display.
    If the value looks like encrypted data, return the fallback instead.
    """
    if value is None:
        return fallback
    if _looks_like_encrypted_data(value):
        logger.warning(f"Detected encrypted data in search results, replacing with fallback")
        return fallback
    return value

# Rows scanned in Python when a search field is encrypted at rest (SQL can't match it).
FALLBACK_SCAN_LIMIT = 2000


def _like_pattern(query: str) -> str:
    """ILIKE pattern that treats % and _ in the user's query literally."""
    escaped = query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f"%{escaped}%"


def _wildcard_term(query: str) -> str:
    """Lower-cased wildcard pattern; the user's own * and ? are taken literally."""
    escaped = query.lower().replace('\\', '\\\\').replace('*', '\\*').replace('?', '\\?')
    return f"*{escaped}*"


def _matches(query: str, *values: Any) -> bool:
    """Case-insensitive substring match over decrypted model values."""
    needle = query.lower()
    return any(needle in str(v).lower() for v in values if v)


def _merge_by_id(*groups: List[Any]) -> List[Any]:
    """Concatenate model lists, keeping the first occurrence of each id."""
    seen, merged = set(), []
    for group in groups:
        for row in group:
            if row.id not in seen:
                seen.add(row.id)
                merged.append(row)
    return merged


class SearchService:
    # Seconds between reconnection attempts while OpenSearch is unreachable.
    RECONNECT_INTERVAL = 60

    def __init__(self):
        self.host = os.getenv('OPENSEARCH_HOST', 'localhost')
        self.port = int(os.getenv('OPENSEARCH_PORT', '9200'))
        self.configured = os.getenv('OPENSEARCH_ENABLED', 'true').lower() == 'true'
        self.enabled = False
        self.client = None
        self._last_attempt = 0.0
        self._ready_tenants = set()
        self._failed_batches = 0
        if self.configured:
            self._connect()

    def _connect(self) -> bool:
        """Try to reach OpenSearch; sets ``enabled`` and ``client``."""
        self._last_attempt = time.monotonic()
        try:
            client = OpenSearch(
                hosts=[{'host': self.host, 'port': self.port}],
                http_compress=True,
                connection_class=RequestsHttpConnection,
                use_ssl=False,
                verify_certs=False,
                ssl_assert_hostname=False,
                ssl_show_warn=False,
                timeout=5,
                max_retries=1,
                retry_on_timeout=True
            )
            client.cluster.health()
        except Exception as e:
            logger.warning(f"OpenSearch unavailable at {self.host}:{self.port}: {e}. Using database search.")
            self.enabled, self.client = False, None
            return False
        logger.info(f"OpenSearch connected at {self.host}:{self.port}")
        self.enabled, self.client = True, client
        return True

    # ── stale organizations ──────────────────────────────────────────────────
    # An organization whose committed changes could not be sent has an index that
    # is behind the database. Its searches use the database until it is reindexed.
    # Shared between processes through Redis when configured.
    _STALE_NS = "search_index_stale"
    _STALE_TTL = 90 * 24 * 3600

    def mark_stale(self, tenant_id: int) -> None:
        from core.utils import shared_state
        try:
            shared_state.put(self._STALE_NS, str(tenant_id), {"since": time.time()}, ttl_seconds=self._STALE_TTL)
        except Exception as e:
            logger.error(f"Could not record stale search index for organization {tenant_id}: {e}")

    def is_stale(self, tenant_id: int) -> bool:
        from core.utils import shared_state
        try:
            return shared_state.get(self._STALE_NS, str(tenant_id)) is not None
        except Exception:
            return True  # unknown → don't trust the index

    def clear_stale(self, tenant_id: int) -> None:
        from core.utils import shared_state
        try:
            shared_state.delete(self._STALE_NS, str(tenant_id))
        except Exception as e:
            logger.error(f"Could not clear stale search index flag for organization {tenant_id}: {e}")

    def _drop_connection(self) -> None:
        """Stop using OpenSearch until the next reconnection attempt."""
        self.enabled, self.client = False, None
        self._last_attempt = time.monotonic()

    def available(self) -> bool:
        """True when OpenSearch can be used; retries a lost connection now and then."""
        if self.enabled and self.client:
            return True
        if self.configured and time.monotonic() - self._last_attempt >= self.RECONNECT_INTERVAL:
            return self._connect()
        return False

    def _get_tenant_index(self, entity_type: str, tenant_id: int = None) -> str:
        """Get tenant-specific index name"""
        if tenant_id is None:
            tenant_id = get_tenant_context()
        if not tenant_id:
            raise ValueError("Tenant context is required for search operations")
        return f"tenant_{tenant_id}_{entity_type}"

    def _ensure_indices(self, tenant_id: Optional[int] = None):
        """Create an organization's indices if they don't exist (once per process)."""
        if not self.enabled or not self.client:
            return
        if tenant_id is None:
            tenant_id = get_tenant_context()
        if not tenant_id or tenant_id in self._ready_tenants:
            return

        indices = ['invoices', 'clients', 'payments', 'expenses', 'statements', 'attachments', 'inventory', 'reminders']

        for entity_type in indices:
            index_name = self._get_tenant_index(entity_type, tenant_id)
            try:
                if not self.client.indices.exists(index=index_name):
                    mapping = self._get_mapping(entity_type)
                    self.client.indices.create(
                        index=index_name,
                        body={'mappings': mapping}
                    )
                    logger.info(f"Created index: {index_name}")
            except Exception as e:
                logger.warning(f"Error creating index {index_name}: {e}")
                return
        self._ready_tenants.add(tenant_id)
                # Don't disable search entirely, just log the error

    def _get_mapping(self, entity_type: str) -> Dict[str, Any]:
        """Get mapping configuration for entity type"""
        base_mapping = {
            'properties': {
                'id': {'type': 'keyword'},
                'tenant_id': {'type': 'keyword'},
                'created_at': {'type': 'date'},
                'updated_at': {'type': 'date'},
                'searchable_text': {
                    'type': 'text',
                    'analyzer': 'standard'
                }
            }
        }

        entity_mappings = {
            'invoices': {
                'properties': {
                    **base_mapping['properties'],
                    'number': {'type': 'keyword'},
                    'client_name': {'type': 'text'},
                    'client_id': {'type': 'keyword'},
                    'status': {'type': 'keyword'},
                    'amount': {'type': 'float'},
                    'currency': {'type': 'keyword'},
                    'description': {'type': 'text'},
                    'attachment_filename': {'type': 'text'},
                    'attachment_content': {'type': 'text'}
                }
            },
            'clients': {
                'properties': {
                    **base_mapping['properties'],
                    'name': {'type': 'text'},
                    'email': {'type': 'keyword'},
                    'phone': {'type': 'keyword'},
                    'address': {'type': 'text'},
                    'company': {'type': 'text'}
                }
            },
            'payments': {
                'properties': {
                    **base_mapping['properties'],
                    'invoice_id': {'type': 'keyword'},
                    'invoice_number': {'type': 'keyword'},
                    'client_name': {'type': 'text'},
                    'amount': {'type': 'float'},
                    'currency': {'type': 'keyword'},
                    'payment_method': {'type': 'keyword'},
                    'notes': {'type': 'text'}
                }
            },
            'expenses': {
                'properties': {
                    **base_mapping['properties'],
                    'vendor': {'type': 'text'},
                    'category': {'type': 'keyword'},
                    'amount': {'type': 'float'},
                    'currency': {'type': 'keyword'},
                    'description': {'type': 'text'},
                    'receipt_filename': {'type': 'text'},
                    'receipt_content': {'type': 'text'},
                    'owner_id': {'type': 'long'}
                }
            },
            'statements': {
                'properties': {
                    **base_mapping['properties'],
                    'original_filename': {'type': 'text'},
                    'bank_name': {'type': 'text'},
                    'account_number': {'type': 'keyword'},
                    'statement_content': {'type': 'text'}
                }
            },
            'attachments': {
                'properties': {
                    **base_mapping['properties'],
                    'filename': {'type': 'text'},
                    'entity_type': {'type': 'keyword'},
                    'entity_id': {'type': 'keyword'},
                    'file_content': {'type': 'text'},
                    'file_path': {'type': 'keyword'}
                }
            },
            'inventory': {
                'properties': {
                    **base_mapping['properties'],
                    'name': {'type': 'text'},
                    'sku': {'type': 'keyword'},
                    'description': {'type': 'text'},
                    'category': {'type': 'keyword'},
                    'quantity': {'type': 'integer'},
                    'unit_price': {'type': 'float'},
                    'currency': {'type': 'keyword'}
                }
            },
            'reminders': {
                'properties': {
                    **base_mapping['properties'],
                    'title': {'type': 'text'},
                    'description': {'type': 'text'},
                    'status': {'type': 'keyword'},
                    'priority': {'type': 'keyword'},
                    'due_date': {'type': 'date'},
                    'assigned_to_name': {'type': 'text'}
                }
            }
        }

        return entity_mappings.get(entity_type, base_mapping)

    # ── documents ────────────────────────────────────────────────────────────
    # Builders read decrypted values from ORM objects; they never send anything.

    @staticmethod
    def _ts(value) -> Optional[str]:
        return value.isoformat() if value else None

    def _invoice_doc(self, invoice: Invoice, tenant_id: int) -> Dict[str, Any]:
        client_name = _sanitize_value(invoice.client.name, '') if invoice.client else ''
        return {
            'id': str(invoice.id),
            'tenant_id': tenant_id,
            'number': invoice.number,
            'client_id': str(invoice.client_id),
            'client_name': client_name,
            'status': invoice.status,
            'amount': float(invoice.amount or 0),
            'currency': invoice.currency or 'USD',
            'description': invoice.notes or '',
            'attachment_filename': invoice.attachment_filename or '',
            'created_at': self._ts(invoice.created_at),
            'updated_at': self._ts(invoice.updated_at),
            'searchable_text': f"{invoice.number} {client_name} {invoice.notes or ''} {invoice.attachment_filename or ''}",
        }

    def _client_doc(self, client: Client, tenant_id: int) -> Dict[str, Any]:
        return {
            'id': str(client.id),
            'tenant_id': tenant_id,
            'name': client.name,
            'email': client.email or '',
            'phone': client.phone or '',
            'address': client.address or '',
            'company': client.company or '',
            'created_at': self._ts(client.created_at),
            'updated_at': self._ts(client.updated_at),
            'searchable_text': f"{client.name} {client.email or ''} {client.company or ''} {client.address or ''}",
        }

    def _payment_doc(self, payment: Payment, tenant_id: int) -> Dict[str, Any]:
        invoice = payment.invoice
        number = invoice.number if invoice else ''
        client_name = _sanitize_value(invoice.client.name, '') if invoice and invoice.client else ''
        return {
            'id': str(payment.id),
            'tenant_id': tenant_id,
            'invoice_id': str(payment.invoice_id),
            'invoice_number': number,
            'client_name': client_name,
            'amount': float(payment.amount or 0),
            'currency': payment.currency or 'USD',
            'payment_method': payment.payment_method or '',
            'notes': payment.notes or '',
            'created_at': self._ts(payment.created_at),
            'updated_at': self._ts(payment.updated_at),
            'searchable_text': f"{number} {client_name} {payment.payment_method or ''} {payment.notes or ''}",
        }

    def _inventory_doc(self, item: InventoryItem, tenant_id: int) -> Dict[str, Any]:
        category = item.category.name if item.category else ''
        return {
            'id': str(item.id),
            'tenant_id': tenant_id,
            'name': item.name,
            'sku': item.sku or '',
            'description': item.description or '',
            'category': category,
            'quantity': item.current_stock or 0,
            'unit_price': float(item.unit_price or 0),
            'currency': item.currency or 'USD',
            'created_at': self._ts(item.created_at),
            'updated_at': self._ts(item.updated_at),
            'searchable_text': f"{item.name} {item.sku or ''} {item.description or ''} {category}",
        }

    def _expense_doc(self, expense: Expense, tenant_id: int) -> Dict[str, Any]:
        return {
            'id': str(expense.id),
            'tenant_id': tenant_id,
            'vendor': expense.vendor or '',
            'category': expense.category or '',
            'amount': float(expense.amount or 0),
            'currency': expense.currency or 'USD',
            'description': expense.notes or '',
            'receipt_filename': expense.receipt_filename or '',
            # Who the expense belongs to, for members limited to their own expenses
            # (same rule as expenses._shared.mobile_scope_filter).
            'owner_id': expense.created_by_user_id if expense.created_by_user_id is not None else expense.user_id,
            'created_at': self._ts(expense.created_at),
            'updated_at': self._ts(expense.updated_at),
            'searchable_text': f"{expense.vendor or ''} {expense.category or ''} {expense.notes or ''} {expense.receipt_filename or ''}",
        }

    def _reminder_doc(self, reminder: Reminder, tenant_id: int) -> Dict[str, Any]:
        return {
            'id': str(reminder.id),
            'tenant_id': tenant_id,
            'title': reminder.title,
            'description': reminder.description or '',
            'status': reminder.status,
            'priority': reminder.priority,
            'due_date': self._ts(reminder.due_date),
            'assigned_to_name': '',
            'created_at': self._ts(reminder.created_at),
            'updated_at': self._ts(reminder.updated_at),
            'searchable_text': f"{reminder.title} {reminder.description or ''}",
        }

    def _statement_doc(self, statement: BankStatement, tenant_id: int) -> Dict[str, Any]:
        return {
            'id': str(statement.id),
            'tenant_id': tenant_id,
            'original_filename': statement.original_filename,
            'bank_name': statement.bank_name or '',
            'account_number': '',
            'statement_content': statement.notes or '',
            'status': statement.status,
            'extracted_count': statement.extracted_count or 0,
            'created_at': self._ts(statement.created_at),
            'updated_at': self._ts(statement.updated_at),
            'searchable_text': f"{statement.original_filename} {statement.stored_filename or ''} {statement.bank_name or ''} {statement.notes or ''}",
        }

    _BUILDERS = {
        Invoice: ('invoices', '_invoice_doc'),
        Client: ('clients', '_client_doc'),
        Payment: ('payments', '_payment_doc'),
        InventoryItem: ('inventory', '_inventory_doc'),
        Expense: ('expenses', '_expense_doc'),
        Reminder: ('reminders', '_reminder_doc'),
        BankStatement: ('statements', '_statement_doc'),
    }

    @classmethod
    def entity_type_for(cls, obj) -> Optional[str]:
        """Index type for a tracked model instance, else None."""
        entry = cls._BUILDERS.get(type(obj))
        return entry[0] if entry else None

    def build_document(self, obj, tenant_id: int) -> Optional[Dict[str, Any]]:
        """Search document for ``obj``, or None when it must not be searchable."""
        entry = self._BUILDERS.get(type(obj))
        if entry is None or getattr(obj, 'is_deleted', False):
            return None
        return getattr(self, entry[1])(obj, tenant_id)

    # ── sending ──────────────────────────────────────────────────────────────

    def apply_changes(self, changes: Dict[tuple, tuple]) -> None:
        """Send committed changes: ``{(tenant_id, entity_type, id): (version, doc or None)}``.

        None removes the document. ``version`` (nanoseconds, taken when the change was
        flushed, i.e. while the row was locked) is an OpenSearch external version, so a
        late request carrying an older change can't overwrite a newer one. Nothing is raised: the database change is already
        committed. Organizations whose changes could not be sent are marked stale
        (searched from the database until reindexed). A connection failure stops the
        batch so later writes wait for the reconnection interval instead of timing out
        one by one.
        """
        if not changes or not self.configured:
            return
        if not self.available():
            for tenant_id in {key[0] for key in changes}:
                self.mark_stale(tenant_id)
            return
        failed = set()
        items = list(changes.items())
        for n, ((tenant_id, entity_type, entity_id), (version, doc)) in enumerate(items):
            index_name = self._get_tenant_index(entity_type, tenant_id)
            versioning = {'version': version, 'version_type': 'external'}
            try:
                if doc is None:
                    self.client.delete(index=index_name, id=str(entity_id), ignore=[404], **versioning)
                else:
                    self._ensure_indices(tenant_id)
                    self.client.index(index=index_name, id=str(entity_id), body=doc, **versioning)
            except ConflictError:
                continue  # a newer version of this record is already indexed
            except (OSConnectionError, ConnectionTimeout) as e:
                logger.error(f"OpenSearch unreachable while updating {index_name}: {e}")
                self._drop_connection()
                failed.update(key[0] for key, _ in items[n:])
                break
            except Exception as e:
                logger.error(f"Search index update failed for {index_name}/{entity_id}: {e}")
                failed.add(tenant_id)
        for tenant_id in failed:
            self.mark_stale(tenant_id)
        self._failed_batches += 1 if failed else 0

    def _index_now(self, obj) -> None:
        """Index one object immediately (reindex and explicit callers)."""
        tenant_id = get_tenant_context()
        entity_type = self.entity_type_for(obj)
        if not tenant_id or entity_type is None:
            return
        self.apply_changes({(tenant_id, entity_type, str(obj.id)): (time.time_ns(), self.build_document(obj, tenant_id))})

    def index_invoice(self, invoice: Invoice, client: Client = None):
        self._index_now(invoice)

    def index_client(self, client: Client):
        self._index_now(client)

    def index_payment(self, payment: Payment, invoice: Invoice = None, client: Client = None):
        self._index_now(payment)

    def index_inventory_item(self, item: InventoryItem):
        self._index_now(item)

    def index_expense(self, expense: Expense):
        self._index_now(expense)

    def index_reminder(self, reminder: Reminder):
        self._index_now(reminder)

    def index_bank_statement(self, statement: BankStatement):
        self._index_now(statement)

    def search(self, query: str, entity_types: List[str] = None, limit: int = 50, db: Session = None,
               expense_owner_id: Optional[int] = None) -> Dict[str, Any]:
        """Search across all indexed documents with database fallback.

        ``expense_owner_id`` limits expense hits to that member's own expenses.
        """
        logger.info(f"Search query: '{query}', entity_types: {entity_types}, limit: {limit}")
        logger.info(f"OpenSearch enabled: {self.enabled}, client available: {self.client is not None}")

        tenant_id = get_tenant_context()
        if tenant_id and db is not None and self.configured and self.is_stale(tenant_id):
            logger.info(f"Search index for organization {tenant_id} is behind; using database search")
            return self._database_fallback_search(query, entity_types, limit, db, expense_owner_id)
        if self.available():
            result = self._opensearch_search(query, entity_types, limit, expense_owner_id)
            if 'error' not in result or not get_tenant_context() or db is None:
                return result
            logger.warning("OpenSearch search failed; using database search")
            return self._database_fallback_search(query, entity_types, limit, db, expense_owner_id)
        else:
            logger.info("Using database fallback search")
            return self._database_fallback_search(query, entity_types, limit, db, expense_owner_id)

    def _opensearch_search(self, query: str, entity_types: List[str] = None, limit: int = 50,
                           expense_owner_id: Optional[int] = None) -> Dict[str, Any]:
        """Search using OpenSearch"""
        try:
            # Ensure indices exist for current tenant
            self._ensure_indices()

            if not entity_types:
                entity_types = ['invoices', 'clients', 'payments', 'expenses', 'statements', 'attachments', 'inventory', 'reminders']

            # Get tenant context with fallback
            tenant_id = get_tenant_context()
            if not tenant_id:
                logger.warning("Search refused: no organization context")
                return {'results': [], 'total': 0, 'error': 'No organization context'}

            indices = [self._get_tenant_index(et, tenant_id) for et in entity_types]
            logger.info(f"Searching indices: {indices}")

            search_body = {
                'query': {
                    'bool': {
                        'filter': [
                            {'term': {'tenant_id': tenant_id}}
                        ]
                    }
                },
                'highlight': {
                    'fields': {
                        'searchable_text': {},
                        'name': {},
                        'description': {}
                    }
                },
                'sort': [
                    {'_score': {'order': 'desc'}},
                    {'created_at': {'order': 'desc'}}
                ],
                'size': limit
            }

            # Use different query strategy for short terms vs long terms
            if len(query) <= 4:
                # For short queries, use wildcard search for better partial matching
                term = _wildcard_term(query)
                search_body['query']['bool']['should'] = [
                    {
                        'wildcard': {
                            'original_filename': {'value': term, 'case_insensitive': True}
                        }
                    },
                    {
                        'wildcard': {
                            'searchable_text': {'value': term, 'case_insensitive': True}
                        }
                    }
                ]
                # With a filter clause present, "should" is optional unless we say otherwise:
                # without this every document in the organization matches.
                search_body['query']['bool']['minimum_should_match'] = 1
                # Remove the empty 'must' array
                search_body['query']['bool'].pop('must', None)
            else:
                # For longer queries, use multi_match with fuzziness
                search_body['query']['bool']['must'] = [
                    {
                        'multi_match': {
                            'query': query,
                            'fields': ['searchable_text^2', 'name', 'number', 'description', 'filename', 'client_name', 'vendor', 'title', 'email', 'phone', 'company', 'sku', 'category', 'payment_method', 'invoice_number', 'original_filename', 'bank_name'],
                            'type': 'best_fields',
                            'fuzziness': 'AUTO'
                        }
                    }
                ]

            # Add tenant filter
            search_body['query']['bool']['filter'] = [
                {'term': {'tenant_id': tenant_id}}
            ]
            if expense_owner_id is not None and 'expenses' in entity_types:
                # Expense hits must belong to the member; other types are unaffected.
                search_body['query']['bool']['filter'].append({
                    'bool': {
                        'should': [
                            {'bool': {'must_not': {'term': {'_index': self._get_tenant_index('expenses', tenant_id)}}}},
                            {'term': {'owner_id': expense_owner_id}},
                        ],
                        'minimum_should_match': 1,
                    }
                })
            logger.info(f"Added tenant filter for tenant_id: {tenant_id}")

            logger.info(f"OpenSearch query body: {search_body}")
            response = self.client.search(
                index=','.join(indices),
                body=search_body
            )

            total_hits = response['hits']['total']['value']
            logger.info(f"OpenSearch returned {total_hits} total hits")

            results = []
            for hit in response['hits']['hits']:
                source = hit['_source']
                result = {
                    'id': source['id'],
                    'type': hit['_index'].split('_')[-1],  # Extract entity type from index name
                    'score': hit['_score'],
                    'data': source,
                    'highlights': hit.get('highlight', {})
                }
                results.append(result)
                logger.debug(f"Found {result['type']} with score {result['score']}: {result['data'].get('original_filename', result['data'].get('name', 'N/A'))}")

            return {
                'results': results,
                'total': total_hits,
                'query': query
            }

        except Exception as e:
            logger.error(f"Error searching with OpenSearch: {e}")
            return {'results': [], 'total': 0, 'error': str(e)}

    def _database_fallback_search(self, query: str, entity_types: List[str] = None, limit: int = 50, db: Session = None,
                                  expense_owner_id: Optional[int] = None) -> Dict[str, Any]:
        """Fallback search using database queries when OpenSearch is not available"""
        if not db:
            logger.warning("Database session not provided for fallback search")
            return {'results': [], 'total': 0, 'fallback': True}

        try:
            results = []

            if not entity_types:
                entity_types = ['invoices', 'clients', 'payments', 'expenses', 'statements', 'attachments', 'inventory', 'reminders']

            # Calculate per-type limit with a minimum to ensure each type gets a fair chance
            per_type_limit = max(5, limit // len(entity_types))

            # Search invoices
            if 'invoices' in entity_types:
                live = db.query(Invoice).options(joinedload(Invoice.client)).filter(Invoice.is_deleted == False)
                # The number is plain text: match it in SQL across every invoice.
                by_number = (
                    live.filter(Invoice.number.ilike(_like_pattern(query), escape='\\'))
                    .order_by(Invoice.id.desc())
                    .limit(per_type_limit)
                    .all()
                )
                # Notes and the client name are encrypted at rest: match them after
                # decryption over the most recent invoices.
                recent = live.order_by(Invoice.id.desc()).limit(FALLBACK_SCAN_LIMIT).all()
                by_text = [
                    inv for inv in recent
                    if _matches(query, inv.notes, inv.client.name if inv.client else None)
                ]
                invoices = _merge_by_id(by_number, by_text)[:per_type_limit]

                for inv in invoices:
                    results.append({
                        'id': str(inv.id),
                        'type': 'invoices',
                        'score': 1.0,
                        'data': {
                            'id': str(inv.id),
                            'number': inv.number,
                            'client_name': _sanitize_value(inv.client.name, 'Unknown') if inv.client else '',
                            'amount': float(inv.amount or 0),
                            'currency': inv.currency or 'USD',
                            'status': inv.status,
                            'created_at': inv.created_at.isoformat() if inv.created_at else None
                        },
                        'highlights': {}
                    })

            # Search clients
            if 'clients' in entity_types:
                # name, email and company are encrypted at rest: match them after decryption
                candidates = db.query(Client).order_by(Client.id.desc()).limit(FALLBACK_SCAN_LIMIT).all()
                clients = [
                    c for c in candidates if _matches(query, c.name, c.email, c.company)
                ][:per_type_limit]

                for client in clients:
                    results.append({
                        'id': str(client.id),
                        'type': 'clients',
                        'score': 1.0,
                        'data': {
                            'id': str(client.id),
                            'name': client.name,
                            'email': client.email or '',
                            'company': client.company or '',
                            'created_at': client.created_at.isoformat() if client.created_at else None
                        },
                        'highlights': {}
                    })

            # Search inventory
            if 'inventory' in entity_types:
                inventory_items = db.query(InventoryItem).filter(
                    or_(
                        InventoryItem.name.ilike(_like_pattern(query), escape='\\'),
                        InventoryItem.sku.ilike(_like_pattern(query), escape='\\'),
                        InventoryItem.description.ilike(_like_pattern(query), escape='\\')
                    )
                ).limit(per_type_limit).all()

                for item in inventory_items:
                    results.append({
                        'id': str(item.id),
                        'type': 'inventory',
                        'score': 1.0,
                        'data': {
                            'id': str(item.id),
                            'name': item.name,
                            'sku': item.sku or '',
                            'quantity': item.current_stock or 0,
                            'unit_price': float(item.unit_price or 0),
                            'created_at': item.created_at.isoformat() if item.created_at else None
                        },
                        'highlights': {}
                    })

            # Search expenses
            if 'expenses' in entity_types:
                live = db.query(Expense).filter(Expense.is_deleted == False)
                if expense_owner_id is not None:
                    live = live.filter(or_(
                        Expense.created_by_user_id == expense_owner_id,
                        and_(Expense.created_by_user_id.is_(None), Expense.user_id == expense_owner_id),
                    ))
                # The category is plain text: match it in SQL across every expense.
                by_category = (
                    live.filter(Expense.category.ilike(_like_pattern(query), escape='\\'))
                    .order_by(Expense.id.desc())
                    .limit(per_type_limit)
                    .all()
                )
                # Vendor, notes and receipt name are encrypted at rest: match them after
                # decryption over the most recent expenses.
                recent = live.order_by(Expense.id.desc()).limit(FALLBACK_SCAN_LIMIT).all()
                by_text = [e for e in recent if _matches(query, e.vendor, e.notes, e.receipt_filename)]
                expenses = _merge_by_id(by_category, by_text)[:per_type_limit]

                for expense in expenses:
                    results.append({
                        'id': str(expense.id),
                        'type': 'expenses',
                        'score': 1.0,
                        'data': {
                            'id': str(expense.id),
                            'vendor': expense.vendor or '',
                            'category': expense.category or '',
                            'amount': float(expense.amount or 0),
                            'currency': expense.currency or 'USD',
                            'created_at': expense.created_at.isoformat() if expense.created_at else None
                        },
                        'highlights': {}
                    })

            # Search reminders
            if 'reminders' in entity_types:
                reminders = db.query(Reminder).filter(
                    Reminder.is_deleted == False,
                    or_(
                        Reminder.title.ilike(_like_pattern(query), escape='\\'),
                        Reminder.description.ilike(_like_pattern(query), escape='\\')
                    )
                ).limit(per_type_limit).all()

                for reminder in reminders:
                    results.append({
                        'id': str(reminder.id),
                        'type': 'reminders',
                        'score': 1.0,
                        'data': {
                            'id': str(reminder.id),
                            'title': reminder.title,
                            'description': reminder.description or '',
                            'status': reminder.status,
                            'priority': reminder.priority,
                            'due_date': reminder.due_date.isoformat() if reminder.due_date else None,
                            'created_at': reminder.created_at.isoformat() if reminder.created_at else None
                        },
                        'highlights': {}
                    })

            # Search bank statements
            if 'statements' in entity_types:
                try:
                    statements = db.query(BankStatement).filter(
                        BankStatement.is_deleted == False,
                        or_(
                            BankStatement.original_filename.ilike(_like_pattern(query), escape='\\'),
                            BankStatement.stored_filename.ilike(_like_pattern(query), escape='\\'),
                            BankStatement.bank_name.ilike(_like_pattern(query), escape='\\'),
                            BankStatement.notes.ilike(_like_pattern(query), escape='\\')
                        )
                    ).limit(per_type_limit).all()

                    for statement in statements:
                        results.append({
                            'id': str(statement.id),
                            'type': 'statements',
                            'score': 1.0,
                            'data': {
                                'id': str(statement.id),
                                'original_filename': statement.original_filename,
                                'status': statement.status,
                                'extracted_count': statement.extracted_count or 0,
                                'created_at': statement.created_at.isoformat() if statement.created_at else None
                            },
                            'highlights': {}
                        })
                except Exception as e:
                    logger.warning(f"Error searching bank statements: {e}")
                    # Continue with other entity types if bank statements table doesn't exist
                    pass

            return {
                'results': results[:limit],
                'total': len(results),
                'query': query,
                'fallback': True
            }

        except Exception as e:
            logger.error(f"Error in database fallback search: {e}")
            return {'results': [], 'total': 0, 'error': str(e), 'fallback': True}

    def delete_document(self, entity_type: str, entity_id: str):
        """Delete a document from the index"""
        if not self.available():
            return

        try:
            index_name = self._get_tenant_index(entity_type)
            self.client.delete(
                index=index_name,
                id=str(entity_id),
                ignore=[404]
            )
            logger.debug(f"Deleted {entity_type} {entity_id} from index")
        except Exception as e:
            logger.error(f"Error deleting {entity_type} {entity_id}: {e}")

    def reindex_all(self, db: Session):
        """Reindex all documents for the current tenant"""
        if not self.available():
            return

        try:
            # Clear existing indices
            entity_types = ['invoices', 'clients', 'payments', 'expenses', 'statements', 'attachments', 'inventory', 'reminders']
            for entity_type in entity_types:
                index_name = self._get_tenant_index(entity_type)
                try:
                    self.client.indices.delete(index=index_name, ignore=[404])
                except Exception:
                    pass

            # Recreate indices
            tenant_id = get_tenant_context()
            # Searches use the database while the index is rebuilt.
            self.mark_stale(tenant_id)
            failures_before = self._failed_batches
            self._ready_tenants.discard(tenant_id)
            self._ensure_indices(tenant_id)

            # Reindex all data
            tenant_id = get_tenant_context()

            # Index invoices
            invoices = db.query(Invoice).filter(Invoice.is_deleted == False).all()
            for invoice in invoices:
                client = db.query(Client).filter(Client.id == invoice.client_id).first()
                self.index_invoice(invoice, client)

            # Index clients
            clients = db.query(Client).all()
            for client in clients:
                self.index_client(client)

            # Index payments
            payments = db.query(Payment).all()
            for payment in payments:
                invoice = db.query(Invoice).filter(Invoice.id == payment.invoice_id).first()
                client = db.query(Client).filter(Client.id == invoice.client_id).first() if invoice else None
                self.index_payment(payment, invoice, client)

            # Index inventory items
            inventory_items = db.query(InventoryItem).all()
            for item in inventory_items:
                self.index_inventory_item(item)

            # Index expenses
            expenses = db.query(Expense).filter(Expense.is_deleted == False).all()
            for expense in expenses:
                self.index_expense(expense)

            # Index reminders
            reminders = db.query(Reminder).filter(Reminder.is_deleted == False).all()
            for reminder in reminders:
                self.index_reminder(reminder)

            # Index bank statements
            statements = db.query(BankStatement).filter(BankStatement.is_deleted == False).all()
            for statement in statements:
                self.index_bank_statement(statement)

            if self._failed_batches == failures_before and self.enabled:
                self.clear_stale(tenant_id)
                logger.info(f"Reindexed all documents for tenant {tenant_id}")
            else:
                logger.error(f"Reindex for tenant {tenant_id} was incomplete; index stays marked stale")

        except Exception as e:
            logger.error(f"Error reindexing: {e}")
            raise

# Global search service instance
search_service = SearchService()
