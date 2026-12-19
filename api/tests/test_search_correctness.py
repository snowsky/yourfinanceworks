"""Global search returns only matching, live records the caller may see."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from core.services import search_service as search_module
from core.services.search_service import SearchService, _like_pattern, _matches, _wildcard_term


def _service(client=None) -> SearchService:
    svc = SearchService.__new__(SearchService)
    svc.host, svc.port = "opensearch", 9200
    svc.enabled = client is not None
    svc.client = client
    return svc


class _CapturingClient:
    def __init__(self):
        self.bodies = []

    def search(self, index, body):
        self.bodies.append((index, body))
        return {"hits": {"total": {"value": 0}, "hits": []}}


# ── pure (no database) ───────────────────────────────────────────────────────


def test_short_query_must_match_something(monkeypatch):
    client = _CapturingClient()
    monkeypatch.setattr(search_module, "get_tenant_context", lambda: 5)

    _service(client)._opensearch_search("AB*", ["expenses"], 10)

    index, body = client.bodies[0]
    assert index == "tenant_5_expenses"
    bool_q = body["query"]["bool"]
    # With a filter clause and no "must", should-clauses are optional unless required.
    assert bool_q["minimum_should_match"] == 1
    assert bool_q["filter"] == [{"term": {"tenant_id": 5}}]
    wildcard = bool_q["should"][1]["wildcard"]["searchable_text"]
    assert wildcard == {"value": "*ab\\**", "case_insensitive": True}


def test_no_organization_context_searches_nothing(monkeypatch):
    client = _CapturingClient()
    monkeypatch.setattr(search_module, "get_tenant_context", lambda: None)

    result = _service(client)._opensearch_search("invoice", None, 10)

    assert result["results"] == [] and result["total"] == 0
    assert client.bodies == []


def test_like_pattern_and_matching_treat_user_input_literally():
    assert _like_pattern("50%_off") == "%50\\%\\_off%"
    assert _wildcard_term("a?b") == "*a\\?b*"
    assert _matches("acme", None, "", "ACME Corp")
    assert not _matches("acme", None, "Globex")


# ── database-backed (Postgres fixtures) ──────────────────────────────────────


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")


@pytest.fixture
def _clean(db_session):
    from core.models.models_per_tenant import Expense, Reminder

    yield
    db_session.rollback()
    db_session.query(Reminder).delete()
    db_session.query(Expense).delete()
    db_session.commit()


def _user(db, email, role="user"):
    from core.models.models_per_tenant import User

    u = User(email=email, hashed_password="x", is_active=True, role=role)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _expense(db, user, vendor, deleted=False):
    from core.models.models_per_tenant import Expense

    now = datetime.now(timezone.utc)
    e = Expense(amount=10.0, currency="USD", expense_date=now, category="Meals", vendor=vendor,
                status="recorded", user_id=user.id, created_by_user_id=user.id,
                created_at=now, updated_at=now, is_deleted=deleted)
    db.add(e)
    db.commit()
    db.refresh(e)
    return e


def _reminder(db, creator, assignee, title, tags=None, deleted=False):
    from core.models.models_per_tenant import Reminder

    r = Reminder(title=title, due_date=datetime.now(timezone.utc), created_by_id=creator.id,
                 assigned_to_id=assignee.id, tags=tags, is_deleted=deleted)
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def _ids(result, entity_type):
    return {int(r["id"]) for r in result["results"] if r["type"] == entity_type}


def test_fallback_skips_deleted_expenses(db_session, _clean):
    owner = _user(db_session, "search-owner@example.com")
    live = _expense(db_session, owner, "Zebra Supplies")
    gone = _expense(db_session, owner, "Zebra Supplies", deleted=True)

    result = _service()._database_fallback_search("zebra", ["expenses"], 20, db_session)

    assert live.id in _ids(result, "expenses")
    assert gone.id not in _ids(result, "expenses")


def test_fallback_inventory_hit_does_not_empty_results(db_session, sample_inventory_item):
    result = _service()._database_fallback_search("Test Item", ["inventory"], 20, db_session)

    assert "error" not in result
    hit = next(r for r in result["results"] if r["type"] == "inventory")
    assert hit["data"]["quantity"] == sample_inventory_item.current_stock


def test_visibility_filter_hides_deleted_and_other_peoples_reminders(db_session, _clean):
    from core.services.search_visibility import filter_search_results_visibility

    admin = _user(db_session, "search-admin@example.com", role="admin")
    member = _user(db_session, "search-member@example.com")
    mine = _reminder(db_session, member, member, "Call bank")
    theirs = _reminder(db_session, admin, admin, "Call bank")
    admin_only = _reminder(db_session, member, member, "Call bank", tags=["admin"])
    deleted = _reminder(db_session, member, member, "Call bank", deleted=True)
    gone_expense = _expense(db_session, member, "Old vendor", deleted=True)

    hits = [{"id": str(r.id), "type": "reminders", "data": {"id": str(r.id)}}
            for r in (mine, theirs, admin_only, deleted)]
    hits.append({"id": str(gone_expense.id), "type": "expenses", "data": {"id": str(gone_expense.id)}})
    hits.append({"id": "1", "type": "clients", "data": {"id": "1"}})

    as_member = SimpleNamespace(id=member.id, role="user", is_superuser=False)
    kept = filter_search_results_visibility(db_session, hits, as_member)
    assert {(h["type"], int(h["id"])) for h in kept} == {("reminders", mine.id), ("clients", 1)}

    as_admin = SimpleNamespace(id=admin.id, role="admin", is_superuser=False)
    kept = filter_search_results_visibility(db_session, hits, as_admin)
    assert {int(h["id"]) for h in kept if h["type"] == "reminders"} == {mine.id, theirs.id, admin_only.id}


def test_fallback_matches_plain_columns_beyond_the_scan_window(db_session, _clean, monkeypatch):
    owner = _user(db_session, "search-window@example.com")
    old = _expense(db_session, owner, "Someone")
    old.category = "Quarterly Rent"
    db_session.commit()
    for _ in range(3):
        _expense(db_session, owner, "Newer vendor")
    # Only the newest rows are decrypted and scanned; plain columns are still matched in SQL.
    monkeypatch.setattr(search_module, "FALLBACK_SCAN_LIMIT", 2)

    result = _service()._database_fallback_search("quarterly", ["expenses"], 20, db_session)

    assert old.id in _ids(result, "expenses")


def test_fallback_hits_are_interleaved_before_trimming():
    from commercial.advanced_search.router import _interleave_by_type

    hits = [{"type": "invoices", "id": i} for i in range(3)] + [{"type": "expenses", "id": i} for i in range(2)]
    assert [(h["type"], h["id"]) for h in _interleave_by_type(hits)][:4] == [
        ("invoices", 0), ("expenses", 0), ("invoices", 1), ("expenses", 1)
    ]


def test_limited_member_expense_filter_is_part_of_the_query(monkeypatch):
    client = _CapturingClient()
    monkeypatch.setattr(search_module, "get_tenant_context", lambda: 5)

    _service(client)._opensearch_search("supplies", ["invoices", "expenses"], 10, expense_owner_id=42)

    owner_clause = client.bodies[0][1]["query"]["bool"]["filter"][1]["bool"]
    assert owner_clause["minimum_should_match"] == 1
    assert {"term": {"owner_id": 42}} in owner_clause["should"]
    assert {"bool": {"must_not": {"term": {"_index": "tenant_5_expenses"}}}} in owner_clause["should"]


def test_fallback_limits_expenses_to_owner(db_session, _clean):
    me = _user(db_session, "search-me@example.com")
    other = _user(db_session, "search-other@example.com")
    mine = _expense(db_session, me, "Kiwi Market")
    theirs = _expense(db_session, other, "Kiwi Market")

    result = _service()._database_fallback_search("kiwi", ["expenses"], 20, db_session, expense_owner_id=me.id)

    assert _ids(result, "expenses") == {mine.id}
    assert theirs.id not in _ids(result, "expenses")


def test_result_amounts_use_their_own_currency():
    from commercial.advanced_search.router import _money

    assert _money({"amount": 1234.5, "currency": "EUR"}) == "1,234.50 EUR"
    assert _money({"amount": None}) == "0.00"
