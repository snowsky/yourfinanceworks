"""Drop search hits the caller must not see.

The search index can lag behind the database (a record deleted after it was indexed),
and it does not know per-user visibility rules. Every hit for a type below is checked
against the database before it is returned.
"""
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from core.models.models_per_tenant import BankStatement, Expense, Invoice, Reminder


def _ids(results: List[Dict[str, Any]], entity_type: str) -> set:
    ids = set()
    for r in results:
        if r.get('type') != entity_type:
            continue
        try:
            ids.add(int((r.get('data') or {}).get('id', r.get('id'))))
        except (TypeError, ValueError):
            continue
    return ids


def filter_search_results_visibility(db: Session, results: List[Dict[str, Any]], current_user) -> List[Dict[str, Any]]:
    """Keep only hits whose record still exists, isn't in the recycle bin and is visible."""
    from core.routers.reminders import apply_reminder_visibility

    checks = {
        'invoices': lambda ids: db.query(Invoice.id).filter(Invoice.id.in_(ids), Invoice.is_deleted == False),
        'expenses': lambda ids: db.query(Expense.id).filter(Expense.id.in_(ids), Expense.is_deleted == False),
        'statements': lambda ids: db.query(BankStatement.id).filter(
            BankStatement.id.in_(ids), BankStatement.is_deleted == False
        ),
        'reminders': lambda ids: apply_reminder_visibility(
            db.query(Reminder.id).filter(Reminder.id.in_(ids), Reminder.is_deleted == False), current_user
        ),
    }
    allowed: Dict[str, set] = {}
    for entity_type, query_for in checks.items():
        ids = _ids(results, entity_type)
        allowed[entity_type] = {row[0] for row in query_for(ids).all()} if ids else set()

    kept = []
    for r in results:
        entity_type = r.get('type')
        if entity_type in allowed:
            try:
                rid = int((r.get('data') or {}).get('id', r.get('id')))
            except (TypeError, ValueError):
                continue
            if rid not in allowed[entity_type]:
                continue
        kept.append(r)
    return kept
