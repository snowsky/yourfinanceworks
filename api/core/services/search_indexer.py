"""Keep the search index in step with committed database changes.

Every organization session factory gets these listeners (see
``tenant_database_manager``), so API requests and background workers index the
same way:

- after each flush, the touched searchable records are turned into search
  documents while the session can still read them (decrypted values, related
  client names);
- after commit, the documents are sent to OpenSearch;
- after rollback, they are dropped.
"""
import logging
import time
from typing import Optional

from sqlalchemy import event

from core.services.search_service import search_service

logger = logging.getLogger(__name__)

_TOUCHED = "search_index_touched"
_PENDING = "search_index_pending"


def _tenant_of(session) -> Optional[int]:
    from core.models.database import get_tenant_context
    from core.utils.column_encryptor import TENANT_DIALECT_ATTR

    try:
        tenant_id = getattr(session.get_bind().dialect, TENANT_DIALECT_ATTR, None)
    except Exception:
        tenant_id = None
    if isinstance(tenant_id, int):
        return tenant_id
    tenant_id = get_tenant_context()
    return tenant_id if isinstance(tenant_id, int) else None


def _after_flush(session, flush_context) -> None:
    touched = session.info.setdefault(_TOUCHED, [])
    for obj in session.new:
        if search_service.entity_type_for(obj):
            touched.append((False, obj))
    for obj in session.dirty:
        if search_service.entity_type_for(obj) and session.is_modified(obj, include_collections=False):
            touched.append((False, obj))
    for obj in session.deleted:
        if search_service.entity_type_for(obj):
            touched.append((True, obj))


def _after_flush_postexec(session, flush_context) -> None:
    touched = session.info.pop(_TOUCHED, None)
    if not touched or not search_service.configured:
        return
    tenant_id = _tenant_of(session)
    if tenant_id is None:
        return
    pending = session.info.setdefault(_PENDING, {})
    for removed, obj in touched:
        key = (tenant_id, search_service.entity_type_for(obj), str(obj.id))
        try:
            # Versioned at flush time, while this transaction holds the row lock, so a
            # later transaction on the same record always gets a higher version.
            pending[key] = (time.time_ns(), None if removed else search_service.build_document(obj, tenant_id))
        except Exception:
            logger.exception(f"Could not build search document for {key}")


def _after_commit(session) -> None:
    pending = session.info.pop(_PENDING, None)
    if pending:
        search_service.apply_changes(pending)


def _after_rollback(session) -> None:
    session.info.pop(_PENDING, None)
    session.info.pop(_TOUCHED, None)


def queue_removal(session, entity_type: str, ids) -> None:
    """Remove records from the index on commit.

    For bulk ``query.update()``/``delete()`` calls, which don't fire flush events.
    """
    tenant_id = _tenant_of(session)
    if tenant_id is None or not search_service.configured:
        return
    pending = session.info.setdefault(_PENDING, {})
    version = time.time_ns()
    for entity_id in ids:
        pending[(tenant_id, entity_type, str(entity_id))] = (version, None)


def register_search_indexing(session_factory) -> None:
    """Attach the indexing listeners to an organization's session factory."""
    event.listen(session_factory, "after_flush", _after_flush)
    event.listen(session_factory, "after_flush_postexec", _after_flush_postexec)
    event.listen(session_factory, "after_commit", _after_commit)
    # A real database rollback (not a savepoint) discards everything queued.
    event.listen(session_factory, "after_rollback", _after_rollback)
