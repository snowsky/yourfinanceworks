from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional
import logging

from core.models.database import get_db
from core.models.models import MasterUser
from core.routers.auth import get_current_user
from core.routers.expenses._shared import expense_scope, filter_search_results_to_scope, resolved_scope
from core.services.search_service import search_service
from core.services.search_visibility import filter_search_results_visibility
from core.utils.feature_gate import require_feature

logger = logging.getLogger(__name__)

# Hits the caller can't see are dropped after the search runs, so ask for more than
# the page needs and trim afterwards.
OVERFETCH_FACTOR = 3
MAX_FETCH = 300


def _fetch_limit(limit: int) -> int:
    return min(limit * OVERFETCH_FACTOR, MAX_FETCH)


def _money(data: dict) -> str:
    """Amount with its own currency code (hits come in many currencies)."""
    amount = data.get('amount') or 0
    currency = data.get('currency')
    try:
        text = f"{float(amount):,.2f}"
    except (TypeError, ValueError):
        text = str(amount)
    return f"{text} {currency}" if currency else text


def _interleave_by_type(results: list) -> list:
    """Round-robin hits across entity types, keeping each type's own order.

    The database fallback returns hits grouped by type with equal scores; trimming
    that list would keep only the first types. OpenSearch hits are score-ordered
    and are left alone.
    """
    buckets: dict = {}
    for r in results:
        buckets.setdefault(r.get('type'), []).append(r)
    merged = []
    while any(buckets.values()):
        for hits in buckets.values():
            if hits:
                merged.append(hits.pop(0))
    return merged

router = APIRouter(prefix="/search", tags=["search"])

@router.get("")
@require_feature("advanced_search")
async def global_search(
    q: str = Query(..., min_length=1, description="Search query"),
    types: Optional[str] = Query(None, description="Comma-separated entity types to search (invoices,clients,payments,expenses,statements,attachments,inventory,reminders)"),
    limit: int = Query(50, ge=1, le=100, description="Maximum number of results"),
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
    scope_user_id: Optional[int] = Depends(expense_scope),
):
    """Global search across all system entities"""
    try:
        entity_types = None
        if types:
            entity_types = [t.strip() for t in types.split(',') if t.strip()]
        
        results = search_service.search(
            query=q,
            entity_types=entity_types,
            limit=_fetch_limit(limit),
            db=db,
            expense_owner_id=resolved_scope(scope_user_id),
        )
        visible = filter_search_results_visibility(db, results['results'], current_user)
        visible = filter_search_results_to_scope(db, visible, scope_user_id)
        hidden = len(results['results']) - len(visible)
        if results.get('fallback'):
            visible = _interleave_by_type(visible)
        results['results'] = visible[:limit]
        if hidden:
            results['total'] = max(0, (results.get('total') or 0) - hidden)
        
        # Enhance results with URLs and additional metadata
        enhanced_results = []
        for result in results['results']:
            entity_type = result['type']
            entity_id = result['data']['id']
            
            # Generate appropriate URLs and metadata based on entity type
            url = None
            title = None
            subtitle = None
            
            if entity_type == 'invoices':
                url = f"/invoices/view/{entity_id}"
                title = f"Invoice {result['data'].get('number', entity_id)}"
                subtitle = f"Client: {result['data'].get('client_name', 'Unknown')} • {_money(result['data'])}"
            elif entity_type == 'clients':
                url = f"/clients/{entity_id}"
                title = result['data'].get('name', f'Client {entity_id}')
                subtitle = result['data'].get('email', result['data'].get('company', ''))
            elif entity_type == 'payments':
                url = f"/payments"
                title = f"Payment for Invoice {result['data'].get('invoice_number', entity_id)}"
                subtitle = f"{_money(result['data'])} • {result['data'].get('payment_method', 'Unknown method')}"
            elif entity_type == 'expenses':
                url = f"/expenses/view/{entity_id}"
                title = f"Expense #{entity_id}"
                subtitle = f"{result['data'].get('vendor', 'Unknown vendor')} • {_money(result['data'])}"
            elif entity_type == 'statements':
                url = f"/statements?id={entity_id}"
                title = f"Bank Statement #{entity_id}"
                subtitle = result['data'].get('original_filename', 'Unknown file')
            elif entity_type == 'attachments':
                # Link to the record the file belongs to
                parent_type = str(result['data'].get('entity_type') or '').lower()
                parent_id = result['data'].get('entity_id')
                if parent_id and parent_type.startswith('expense'):
                    url = f"/expenses/edit/{parent_id}"
                elif parent_id and parent_type.startswith('invoice'):
                    url = f"/invoices/edit/{parent_id}"
                elif parent_id and parent_type.startswith('inventory'):
                    url = f"/inventory/view/{parent_id}"
                else:
                    url = None
                title = result['data'].get('filename', f'Attachment {entity_id}')
                subtitle = f"{result['data'].get('entity_type', 'Unknown')} attachment"
            elif entity_type == 'inventory':
                url = f"/inventory/view/{entity_id}"
                title = result['data'].get('name', f'Item {entity_id}')
                sku = result['data'].get('sku', '')
                qty = result['data'].get('quantity', 0)
                subtitle = f"SKU: {sku} • Qty: {qty}" if sku else f"Qty: {qty}"
            elif entity_type == 'reminders':
                url = f"/reminders"
                title = result['data'].get('title', f'Reminder {entity_id}')
                priority = result['data'].get('priority', 'medium')
                status = result['data'].get('status', 'pending')
                subtitle = f"{priority.title()} priority • {status.title()}"
            
            enhanced_result = {
                'id': entity_id,
                'type': entity_type,
                'title': title,
                'subtitle': subtitle,
                'url': url,
                'score': result['score'],
                'highlights': result.get('highlights', {}),
                'data': result['data']
            }
            enhanced_results.append(enhanced_result)
        
        return {
            'query': q,
            'results': enhanced_results,
            'total': results['total'],
            'types_searched': entity_types or ['all']
        }
        
    except Exception:
        logger.exception("Error in global search")
        raise HTTPException(status_code=500, detail="Search failed")

@router.post("/reindex")
@require_feature("advanced_search")
async def reindex_all_data(
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Reindex all data for the current tenant (admin only)"""
    if current_user.role != 'admin' and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="Only admins can reindex data")
    if not search_service.available():
        raise HTTPException(status_code=409, detail="Search index is not available; nothing to reindex")

    try:
        search_service.reindex_all(db)
        
        from core.models.database import get_tenant_context
        return {
            'message': 'Reindexing completed successfully',
            'tenant_id': get_tenant_context()
        }
        
    except Exception:
        logger.exception("Error reindexing data")
        raise HTTPException(status_code=500, detail="Reindexing failed")

@router.get("/suggestions")
@require_feature("advanced_search")
async def search_suggestions(
    q: str = Query(..., min_length=1, description="Partial search query"),
    limit: int = Query(10, ge=1, le=20, description="Maximum number of suggestions"),
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
    scope_user_id: Optional[int] = Depends(expense_scope),
):
    """Get search suggestions based on partial query"""
    try:
        # For now, return basic suggestions based on search results
        # This could be enhanced with dedicated suggestion indices
        results = search_service.search(
            query=q,
            entity_types=None,
            limit=_fetch_limit(limit),
            db=db,
            expense_owner_id=resolved_scope(scope_user_id),
        )
        
        suggestions = []
        seen_titles = set()
        
        visible = filter_search_results_visibility(db, results['results'], current_user)
        if results.get('fallback'):
            visible = _interleave_by_type(visible)
        for result in filter_search_results_to_scope(db, visible, scope_user_id):
            entity_type = result['type']
            data = result['data']
            
            if entity_type == 'invoices':
                title = f"Invoice {data.get('number', '')}"
            elif entity_type == 'clients':
                title = data.get('name', '')
            elif entity_type == 'payments':
                title = f"Payment {data.get('invoice_number', '')}"
            elif entity_type == 'expenses':
                title = f"Expense {data.get('vendor', '')}"
            else:
                title = f"{entity_type.title()} {data.get('id', '')}"
            
            if title and title not in seen_titles:
                suggestions.append({
                    'title': title,
                    'type': entity_type,
                    'id': data.get('id')
                })
                seen_titles.add(title)
        
        return {
            'query': q,
            'suggestions': suggestions[:limit]
        }
        
    except Exception as e:
        logger.error(f"Error getting search suggestions: {str(e)}")
        return {
            'query': q,
            'suggestions': []
        }

@router.get("/status")
@require_feature("advanced_search")
async def search_status(
    current_user: MasterUser = Depends(get_current_user)
):
    """Get search service status"""
    try:
        logger.info(f"Getting search status for user {current_user.id}")
        
        status = {
            'opensearch_enabled': search_service.available(),
            'opensearch_connected': search_service.client is not None,
            'fallback_available': True
        }
        from core.models.database import get_tenant_context
        tenant_id = get_tenant_context()
        # True when this organization's index missed changes and needs a reindex
        status['index_stale'] = bool(tenant_id and search_service.configured and search_service.is_stale(tenant_id))
        is_admin = current_user.role == 'admin' or current_user.is_superuser
        if is_admin:
            status['host'] = search_service.host
            status['port'] = search_service.port
        
        if search_service.enabled and search_service.client:
            try:
                health = search_service.client.cluster.health()
                status['opensearch_health'] = health['status']
                status['opensearch_nodes'] = health['number_of_nodes']
            except Exception as e:
                logger.warning(f"OpenSearch health check failed: {str(e)}")
                # Raw client errors carry internal addresses; admins only
                status['opensearch_error'] = str(e) if is_admin else 'Health check failed'
        
        logger.info(f"Search status: {status}")
        return status
        
    except Exception:
        logger.exception("Error getting search status")
        return {
            'opensearch_enabled': False,
            'opensearch_connected': False,
            'fallback_available': True,
            'error': 'Could not read search status'
        }