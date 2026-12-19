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
    svc.configured = client is not None
    svc.client = client
    svc._last_attempt = 0.0
    svc._ready_tenants = {5}
    svc._failed_batches = 0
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


# ── index freshness ──────────────────────────────────────────────────────────


def test_search_reconnects_after_interval(monkeypatch):
    svc = _service()
    svc.configured, svc._last_attempt = True, 0.0
    attempts = []

    def fake_connect():
        attempts.append(1)
        svc.enabled, svc.client = True, _CapturingClient()
        return True

    monkeypatch.setattr(svc, "_connect", fake_connect)
    monkeypatch.setattr(search_module.time, "monotonic", lambda: 10.0)
    assert not svc.available() and attempts == []  # too soon after the last attempt
    monkeypatch.setattr(search_module.time, "monotonic", lambda: 10.0 + svc.RECONNECT_INTERVAL)
    assert svc.available() and attempts == [1]


def test_search_falls_back_to_database_when_opensearch_fails(monkeypatch):
    svc = _service(_CapturingClient())
    svc.configured = True
    monkeypatch.setattr(search_module, "get_tenant_context", lambda: 5)
    monkeypatch.setattr(svc, "_opensearch_search", lambda *a, **k: {"results": [], "total": 0, "error": "down"})
    monkeypatch.setattr(svc, "_database_fallback_search", lambda *a, **k: {"results": [1], "total": 1, "fallback": True})

    assert svc.search("acme", db=object())["fallback"] is True


@pytest.fixture
def _indexed_factory(db_session, monkeypatch):
    """A session factory with the indexing listeners, recording what would be sent."""
    from sqlalchemy.orm import sessionmaker

    from core.services import search_indexer

    sent = []
    monkeypatch.setattr(search_module.search_service, "configured", True)
    monkeypatch.setattr(search_module.search_service, "apply_changes", lambda changes: sent.append(dict(changes)))
    monkeypatch.setattr(search_indexer, "_tenant_of", lambda session: 7)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    search_indexer.register_search_indexing(factory)
    return factory, sent


def test_committed_changes_reach_the_index_and_rollbacks_do_not(db_session, _clean, _indexed_factory):
    factory, sent = _indexed_factory
    owner = _user(db_session, "search-index@example.com")
    s = factory()
    try:
        from core.models.models_per_tenant import Expense

        now = datetime.now(timezone.utc)
        e = Expense(amount=5.0, currency="EUR", expense_date=now, category="Travel", vendor="Rail Co",
                    status="recorded", user_id=owner.id, created_by_user_id=owner.id,
                    created_at=now, updated_at=now)
        s.add(e)
        s.commit()
        key = (7, "expenses", str(e.id))
        version, doc = sent[-1][key]
        assert doc["vendor"] == "Rail Co" and doc["owner_id"] == owner.id

        e.vendor = "Changed"
        s.flush()
        s.rollback()
        assert len(sent) == 1  # nothing sent for the rolled-back change

        e = s.get(Expense, e.id)
        e.is_deleted = True
        s.commit()
        later, doc = sent[-1][key]
        assert doc is None and later > version  # recycle bin → removed, newer version
    finally:
        s.close()


def test_connection_failure_stops_the_batch_and_marks_organizations_stale(monkeypatch):
    from opensearchpy.exceptions import ConnectionError as OSConnectionError

    class _DownClient:
        calls = 0

        def index(self, **kw):
            _DownClient.calls += 1
            raise OSConnectionError("N/A", "down", None)

    svc = _service(_DownClient())
    svc._ready_tenants = {7, 8}
    stale = []
    monkeypatch.setattr(svc, "mark_stale", stale.append)

    svc.apply_changes({(7, "expenses", "1"): (1, {"id": "1"}), (8, "expenses", "2"): (2, {"id": "2"})})

    assert _DownClient.calls == 1          # batch stopped at the first failure
    assert sorted(stale) == [7, 8]         # both organizations missed changes
    assert not svc.enabled and svc.client is None


def test_stale_organization_is_searched_from_the_database(monkeypatch):
    svc = _service(_CapturingClient())
    monkeypatch.setattr(search_module, "get_tenant_context", lambda: 5)
    monkeypatch.setattr(svc, "is_stale", lambda tenant_id: tenant_id == 5)
    monkeypatch.setattr(svc, "_database_fallback_search", lambda *a, **k: {"results": [], "total": 0, "fallback": True})

    assert svc.search("acme", db=object())["fallback"] is True
    assert svc.client.bodies == []


def test_index_requests_carry_external_versions_and_ignore_conflicts():
    from opensearchpy.exceptions import ConflictError

    calls = []

    class _Client:
        def index(self, **kw):
            calls.append(kw)
            if kw["id"] == "old":
                raise ConflictError(409, "version_conflict_engine_exception", {})

    svc = _service(_Client())
    svc._ready_tenants = {7}
    stale = []
    svc.mark_stale = stale.append

    svc.apply_changes({(7, "expenses", "old"): (5, {"id": "old"}), (7, "expenses", "new"): (9, {"id": "new"})})

    assert [(c["id"], c["version"], c["version_type"]) for c in calls] == [("old", 5, "external"), ("new", 9, "external")]
    assert stale == []  # a conflict means a newer version is already there, not a failure
