"""Time tracking: who may change what, how entries are billed, and releasing billed work."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import asyncio

from core.models.models_per_tenant import Base, Client, Expense, Invoice, InvoiceApproval, InvoiceAttachment, InvoiceItem, Payment
from plugins.time_tracking import router as tt
from plugins.time_tracking import invoice_release
from plugins.time_tracking.cost_models import ProjectInvoiceLink, ProjectInvoiceSource
from plugins.time_tracking.models import Project, ProjectTask, TimeEntry
from plugins.time_tracking.schemas import (
    ProjectInvoiceRequest,
    TimeEntryCreate,
    TimeEntryUpdate,
    TimerStartRequest,
    TimerStopRequest,
)

NOW = datetime.now(timezone.utc)
TABLES = [
    Client, Project, ProjectTask, TimeEntry, Invoice, InvoiceItem, Expense,
    ProjectInvoiceSource, ProjectInvoiceLink, Payment, InvoiceAttachment, InvoiceApproval,
]


def person(user_id, role):
    return SimpleNamespace(id=user_id, email=f"u{user_id}@example.invalid", role=role, is_superuser=False)


ADMIN, ALICE, BOB, VIEWER = person(1, "admin"), person(2, "user"), person(3, "user"), person(4, "viewer")


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(tt, "log_audit_event", lambda **kw: None)
    monkeypatch.setattr(tt, "snapshot_entry_cost", lambda db, entry: None)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[m.__table__ for m in TABLES])
    session = sessionmaker(bind=engine)()
    client = Client(name="Acme")
    session.add(client)
    session.flush()
    db_client_id[0] = client.id
    session.add(Project(client_id=client.id, name="Site", hourly_rate=100.0, currency="USD", status="active",
                        billing_method="hourly", created_at=NOW, updated_at=NOW))
    session.commit()
    yield session
    session.close()
    engine.dispose()


def project(db):
    return db.query(Project).order_by(Project.id).first()


def log_time(db, user=ALICE, at=None, **kw):
    started = at or NOW - timedelta(hours=3)
    payload = TimeEntryCreate(project_id=project(db).id, started_at=started, ended_at=started + timedelta(hours=1),
                              **kw)
    return tt.create_time_entry(payload, db, user)


def code(exc):
    return exc.value.status_code


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------

def test_a_viewer_cannot_change_anything(db):
    pid = project(db).id
    entry = log_time(db)
    started = NOW - timedelta(hours=2)
    calls = [
        lambda: tt.create_project(__import__("plugins.time_tracking.schemas", fromlist=["x"]).ProjectCreate(
            client_id=1, name="x"), db, VIEWER),
        lambda: tt.update_project(pid, __import__("plugins.time_tracking.schemas", fromlist=["x"]).ProjectUpdate(
            name="x"), db, VIEWER),
        lambda: tt.create_time_entry(TimeEntryCreate(project_id=pid, started_at=started), db, VIEWER),
        lambda: tt.update_time_entry(entry["id"], TimeEntryUpdate(notes="x"), db, VIEWER),
        lambda: tt.delete_time_entry(entry["id"], db, VIEWER),
        lambda: tt.timer_start(TimerStartRequest(project_id=pid), db, VIEWER),
        lambda: tt.timer_stop(TimerStopRequest(), db, VIEWER),
        lambda: tt.get_project_summary(pid, db, VIEWER),
        lambda: tt.get_unbilled_items(pid, db, VIEWER),
        lambda: tt.create_invoice_from_project(pid, ProjectInvoiceRequest(time_entry_ids=[entry["id"]]), db, VIEWER),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert code(exc) == 403
    assert db.query(TimeEntry).count() == 1 and db.query(Invoice).count() == 0


def test_a_viewer_can_read_projects_but_not_the_money(db):
    log_time(db)
    assert tt.list_projects(None, None, 0, 100, db, VIEWER)[0]["total_amount_logged"] == 0.0
    assert tt.get_project(project(db).id, db, VIEWER)["total_amount_logged"] == 0.0
    assert tt.get_project(project(db).id, db, ALICE)["total_amount_logged"] == 100.0


def test_only_an_admin_archives_a_project(db):
    with pytest.raises(HTTPException) as exc:
        tt.delete_project(project(db).id, db, ALICE)
    assert code(exc) == 403 and project(db).status == "active"
    tt.delete_project(project(db).id, db, ADMIN)
    assert project(db).status == "archived"


# ---------------------------------------------------------------------------
# Whose entries
# ---------------------------------------------------------------------------

def test_people_see_and_change_only_their_own_entries(db):
    mine, theirs = log_time(db, ALICE), log_time(db, BOB)
    listed = tt.list_time_entries(None, None, None, None, None, None, 0, 100, db, ALICE)
    assert [e["id"] for e in listed] == [mine["id"]]
    assert [e["id"] for e in tt.list_time_entries(None, None, BOB.id, None, None, None, 0, 100, db, ALICE)] == []
    with pytest.raises(HTTPException) as exc:
        tt.update_time_entry(theirs["id"], TimeEntryUpdate(notes="mine now"), db, ALICE)
    assert code(exc) == 404
    with pytest.raises(HTTPException) as exc:
        tt.delete_time_entry(theirs["id"], db, ALICE)
    assert code(exc) == 404
    assert db.get(TimeEntry, theirs["id"]).notes is None


def test_an_admin_sees_and_changes_everyones_entries(db):
    log_time(db, ALICE), log_time(db, BOB)
    assert len(tt.list_time_entries(None, None, None, None, None, None, 0, 100, db, ADMIN)) == 2
    entry = db.query(TimeEntry).filter_by(user_id=BOB.id).one()
    assert tt.update_time_entry(entry.id, TimeEntryUpdate(notes="checked"), db, ADMIN)["notes"] == "checked"
    tt.delete_time_entry(entry.id, db, ADMIN)
    assert db.query(TimeEntry).count() == 1


def test_the_export_only_includes_the_callers_entries_unless_admin(db):
    day = datetime(2026, 3, 10, 9, 0, tzinfo=timezone.utc)
    log_time(db, ALICE, at=day, description="alice work")
    log_time(db, BOB, at=day, description="bob work")

    def export(user):
        response = tt.export_monthly(2026, 3, None, None, None, False, db, user)

        async def collect():
            return b"".join([chunk.encode() if isinstance(chunk, str) else chunk
                             async for chunk in response.body_iterator]).decode()

        return asyncio.run(collect())

    mine = export(ALICE)
    assert "alice work" in mine and "bob work" not in mine
    everyone = export(ADMIN)
    assert "alice work" in everyone and "bob work" in everyone


# ---------------------------------------------------------------------------
# Billing rate
# ---------------------------------------------------------------------------

def test_the_server_picks_the_rate_so_a_member_cannot_choose_their_own(db):
    entry = log_time(db, ALICE, hourly_rate=900.0)
    assert entry["hourly_rate"] == 100.0 and entry["amount"] == 100.0


def test_a_task_rate_wins_over_the_project_rate(db):
    task = ProjectTask(project_id=project(db).id, name="Design", hourly_rate=150.0, created_at=NOW, updated_at=NOW)
    db.add(task)
    db.commit()
    entry = log_time(db, ALICE, task_id=task.id, hourly_rate=1.0)
    assert entry["hourly_rate"] == 150.0


def test_an_admin_can_override_the_rate_within_limits(db):
    assert log_time(db, ADMIN, hourly_rate=250.0)["hourly_rate"] == 250.0
    with pytest.raises(ValidationError):
        log_time(db, ADMIN, hourly_rate=10_000_000.0)
    with pytest.raises(ValidationError):
        log_time(db, ADMIN, hourly_rate=-5.0)


def test_the_timer_follows_the_same_rate_rule(db):
    pid = project(db).id
    assert tt.timer_start(TimerStartRequest(project_id=pid, hourly_rate=900.0), db, ALICE)["hourly_rate"] == 100.0
    tt.timer_stop(TimerStopRequest(), db, ALICE)
    assert tt.timer_start(TimerStartRequest(project_id=pid, hourly_rate=900.0), db, ADMIN)["hourly_rate"] == 900.0


def test_a_members_rate_field_is_ignored_when_editing_but_an_admins_counts(db):
    entry = log_time(db, ALICE)
    # the edit form sends the rate with every save; for a member it changes nothing and is not an error
    out = tt.update_time_entry(entry["id"], TimeEntryUpdate(hourly_rate=500.0, notes="ok"), db, ALICE)
    assert (out["hourly_rate"], out["amount"], out["notes"]) == (100.0, 100.0, "ok")
    assert tt.update_time_entry(entry["id"], TimeEntryUpdate(hourly_rate=120.0), db, ADMIN)["amount"] == 120.0


def test_moving_an_entry_to_another_task_bills_it_at_that_tasks_rate(db):
    pid = project(db).id
    cheap = ProjectTask(project_id=pid, name="Cheap", hourly_rate=50.0, created_at=NOW, updated_at=NOW)
    pricey = ProjectTask(project_id=pid, name="Pricey", hourly_rate=200.0, created_at=NOW, updated_at=NOW)
    db.add_all([cheap, pricey])
    db.commit()
    entry = log_time(db, ALICE, task_id=cheap.id)
    assert entry["hourly_rate"] == 50.0
    # a member whose form also posts the old rate: the new task's rate is used
    moved = tt.update_time_entry(entry["id"], TimeEntryUpdate(task_id=pricey.id, hourly_rate=50.0), db, ALICE)
    assert (moved["task_id"], moved["hourly_rate"], moved["amount"]) == (pricey.id, 200.0, 200.0)
    # no task at all falls back to the project's rate
    detached = tt.update_time_entry(entry["id"], TimeEntryUpdate(task_id=None), db, ALICE)
    assert detached["hourly_rate"] == 100.0
    # an admin's own rate wins
    assert tt.update_time_entry(entry["id"], TimeEntryUpdate(task_id=cheap.id, hourly_rate=300.0), db,
                                ADMIN)["hourly_rate"] == 300.0


def test_a_description_only_edit_keeps_the_stored_rate_after_the_project_rate_changes(db):
    from plugins.time_tracking.schemas import ProjectUpdate
    entry = log_time(db, ALICE)
    tt.update_project(project(db).id, ProjectUpdate(hourly_rate=400.0), db, ADMIN)
    out = tt.update_time_entry(entry["id"], TimeEntryUpdate(description="renamed", hourly_rate=400.0), db, ALICE)
    assert (out["description"], out["hourly_rate"]) == ("renamed", 100.0)


def test_rates_in_an_imported_file_are_bounded():
    assert tt._parse_rate("85") == 85.0
    for bad in ("-1", "99999999", "abc", None, ""):
        assert tt._parse_rate(bad) is None


def project_body(**kw):
    from plugins.time_tracking.schemas import ProjectCreate
    return ProjectCreate(client_id=db_client_id[0], name="New", **kw)


db_client_id = [1]


def test_a_member_cannot_set_a_project_rate_but_an_admin_can(db):
    from plugins.time_tracking.schemas import ProjectUpdate
    with pytest.raises(HTTPException) as exc:
        tt.create_project(project_body(hourly_rate=900.0), db, ALICE)
    assert code(exc) == 403
    with pytest.raises(HTTPException) as exc:
        tt.create_project(project_body(fixed_amount=5000.0), db, ALICE)
    assert code(exc) == 403
    assert db.query(Project).count() == 1
    tt.create_project(project_body(), db, ALICE)                          # a project without a rate is fine
    assert tt.create_project(project_body(hourly_rate=250.0), db, ADMIN)["hourly_rate"] == 250.0

    pid = project(db).id
    with pytest.raises(HTTPException) as exc:
        tt.update_project(pid, ProjectUpdate(hourly_rate=900.0), db, ALICE)
    assert code(exc) == 403 and project(db).hourly_rate == 100.0
    tt.update_project(pid, ProjectUpdate(hourly_rate=100.0, name="Renamed"), db, ALICE)  # unchanged value is no change
    assert tt.update_project(pid, ProjectUpdate(hourly_rate=120.0), db, ADMIN)["hourly_rate"] == 120.0


def test_a_member_cannot_clear_a_rate_or_change_the_terms_it_is_read_in(db):
    from plugins.time_tracking.schemas import ProjectUpdate
    pid = project(db).id
    for change in (dict(hourly_rate=None), dict(currency="JPY"), dict(billing_method="fixed_cost"),
                   dict(fixed_amount=10.0)):
        with pytest.raises(HTTPException) as exc:
            tt.update_project(pid, ProjectUpdate(**change), db, ALICE)
        assert code(exc) == 403
    row = project(db)
    assert (row.hourly_rate, row.currency, row.billing_method) == (100.0, "USD", "hourly")
    # the same values sent back, or fields that are not billing terms, are fine
    tt.update_project(pid, ProjectUpdate(currency="USD", billing_method="hourly", hourly_rate=100.0,
                                         description="notes"), db, ALICE)
    tt.update_project(pid, ProjectUpdate(currency="EUR", hourly_rate=None), db, ADMIN)
    row = project(db)
    assert (row.hourly_rate, row.currency) == (None, "EUR")


def test_a_member_chooses_the_currency_of_a_project_they_create_but_not_its_rate(db):
    created = tt.create_project(project_body(currency="EUR"), db, ALICE)
    assert created["currency"] == "EUR" and created["hourly_rate"] is None


def test_a_member_cannot_clear_a_task_rate(db):
    from plugins.time_tracking.schemas import ProjectTaskCreate, ProjectTaskUpdate
    pid = project(db).id
    task = tt.create_task(pid, ProjectTaskCreate(project_id=pid, name="T", hourly_rate=None), db, ALICE)
    tt.update_task(pid, task.id, ProjectTaskUpdate(hourly_rate=175.0), db, ADMIN)
    with pytest.raises(HTTPException) as exc:
        tt.update_task(pid, task.id, ProjectTaskUpdate(hourly_rate=None), db, ALICE)
    assert code(exc) == 403
    assert db.get(ProjectTask, task.id).hourly_rate == 175.0


def test_archiving_a_project_through_the_update_route_is_admin_only(db):
    from plugins.time_tracking.schemas import ProjectUpdate
    pid = project(db).id
    with pytest.raises(HTTPException) as exc:
        tt.update_project(pid, ProjectUpdate(status="archived"), db, ALICE)
    assert code(exc) in (401, 403) and project(db).status != "archived"
    tt.update_project(pid, ProjectUpdate(status="active", name="Renamed"), db, ALICE)   # other changes are fine
    assert tt.update_project(pid, ProjectUpdate(status="archived"), db, ADMIN)["status"] == "archived"


def test_a_member_cannot_set_a_task_rate_but_an_admin_can(db):
    from plugins.time_tracking.schemas import ProjectTaskCreate, ProjectTaskUpdate
    pid = project(db).id
    with pytest.raises(HTTPException) as exc:
        tt.create_task(pid, ProjectTaskCreate(project_id=pid, name="T", hourly_rate=900.0), db, ALICE)
    assert code(exc) == 403 and db.query(ProjectTask).count() == 0
    task = tt.create_task(pid, ProjectTaskCreate(project_id=pid, name="T"), db, ALICE)
    with pytest.raises(HTTPException) as exc:
        tt.update_task(pid, task.id, ProjectTaskUpdate(hourly_rate=900.0), db, ALICE)
    assert code(exc) == 403
    assert tt.update_task(pid, task.id, ProjectTaskUpdate(hourly_rate=175.0), db, ADMIN).hourly_rate == 175.0
    tt.update_task(pid, task.id, ProjectTaskUpdate(hourly_rate=175.0, name="Renamed"), db, ALICE)


def test_rates_in_an_imported_file_only_count_when_an_admin_imports_it():
    assert tt._import_rate("85", ADMIN) == 85.0
    assert tt._import_rate("85", ALICE) is None
    assert tt._import_rate("99999999", ADMIN) is None


# ---------------------------------------------------------------------------
# What may be saved on an entry
# ---------------------------------------------------------------------------

def test_an_entry_cannot_have_a_negative_or_backwards_duration():
    started = NOW
    for bad in (dict(duration_minutes=-1), dict(ended_at=started - timedelta(minutes=1)),
                dict(duration_minutes=60 * 24 * 40)):
        with pytest.raises(ValidationError):
            TimeEntryCreate(project_id=1, started_at=started, **bad)


def test_times_without_a_zone_are_read_as_utc(db):
    pid = project(db).id
    naive = datetime(2026, 1, 5, 9, 0)
    entry = tt.create_time_entry(
        TimeEntryCreate(project_id=pid, started_at=naive, ended_at=naive + timedelta(hours=2)), db, ALICE)
    assert entry["duration_minutes"] == 120
    updated = tt.update_time_entry(entry["id"], TimeEntryUpdate(ended_at=naive + timedelta(hours=3)), db, ALICE)
    assert updated["duration_minutes"] == 180


def test_moving_the_end_before_the_start_is_refused(db):
    entry = log_time(db)
    with pytest.raises(HTTPException) as exc:
        tt.update_time_entry(entry["id"], TimeEntryUpdate(ended_at=NOW - timedelta(days=2)), db, ALICE)
    assert code(exc) == 400
    assert db.get(TimeEntry, entry["id"]).duration_minutes == 60


def test_status_can_only_be_logged_or_approved():
    for bad in ("invoiced", "in_progress", "whatever"):
        with pytest.raises(ValidationError):
            TimeEntryUpdate(status=bad)
    assert TimeEntryUpdate(status="approved").status == "approved"


def test_a_running_timer_cannot_be_finished_by_editing_its_status(db):
    tt.timer_start(TimerStartRequest(project_id=project(db).id), db, ALICE)
    running = db.query(TimeEntry).one()
    with pytest.raises(HTTPException) as exc:
        tt.update_time_entry(running.id, TimeEntryUpdate(status="logged"), db, ALICE)
    assert code(exc) == 400 and db.get(TimeEntry, running.id).status == "in_progress"


def test_only_one_timer_runs_per_person(db):
    pid = project(db).id
    tt.timer_start(TimerStartRequest(project_id=pid), db, ALICE)
    with pytest.raises(HTTPException) as exc:
        tt.timer_start(TimerStartRequest(project_id=pid), db, ALICE)
    assert code(exc) == 409
    tt.timer_start(TimerStartRequest(project_id=pid), db, BOB)  # someone else can


def test_a_timer_cannot_be_stopped_before_it_started(db):
    tt.timer_start(TimerStartRequest(project_id=project(db).id), db, ALICE)
    with pytest.raises(HTTPException) as exc:
        tt.timer_stop(TimerStopRequest(ended_at=NOW - timedelta(days=1)), db, ALICE)
    assert code(exc) == 400
    assert db.query(TimeEntry).one().status == "in_progress"


# ---------------------------------------------------------------------------
# Invoicing
# ---------------------------------------------------------------------------

def invoice_for(db, *entries, expenses=(), user=ADMIN):
    return tt.create_invoice_from_project(
        project(db).id, ProjectInvoiceRequest(time_entry_ids=list(entries), expense_ids=list(expenses)), db, user)


def test_a_project_invoice_marks_its_entries_and_uses_the_organizations_numbering(db):
    a, b = log_time(db, ALICE), log_time(db, BOB)
    result = invoice_for(db, a["id"], b["id"])
    assert result.invoice_number.startswith("INV-") and result.invoice_number.endswith("-0001")
    assert result.amount == 200.0
    for entry in db.query(TimeEntry).all():
        assert (entry.invoiced, entry.status, entry.invoice_id) == (True, "invoiced", result.invoice_id)
    assert invoice_for(db, log_time(db)["id"]).invoice_number.endswith("-0002")


def test_picking_an_invoice_number_takes_the_shared_lock(db, monkeypatch):
    from core.utils import invoice as numbering
    taken = []
    monkeypatch.setattr(numbering, "lock_until_commit", lambda session, ns, name, **kw: taken.append((ns, name)))
    first = numbering.generate_invoice_number(db)
    assert taken == [(numbering._INVOICE_NUMBER_LOCK_NAMESPACE, "invoice-number")]
    assert first.endswith("-0001")


def test_a_busy_numbering_lock_answers_try_again_instead_of_failing(db, monkeypatch):
    from core.utils import invoice as numbering
    from core.utils.advisory_lock import LockTimeout

    def busy(*a, **kw):
        raise LockTimeout("invoice-number")

    monkeypatch.setattr(numbering, "lock_until_commit", busy)
    with pytest.raises(HTTPException) as exc:
        numbering.generate_invoice_number(db)
    assert code(exc) == 503


def test_an_invoiced_entry_cannot_be_billed_again(db):
    entry = log_time(db)
    invoice_for(db, entry["id"])
    with pytest.raises(HTTPException) as exc:
        invoice_for(db, entry["id"])
    assert code(exc) == 400 and db.query(Invoice).count() == 1


def test_only_finished_billable_entries_can_be_invoiced(db):
    free = log_time(db, ALICE, billable=False)
    with pytest.raises(HTTPException) as exc:
        invoice_for(db, free["id"])
    assert code(exc) == 400
    tt.timer_start(TimerStartRequest(project_id=project(db).id), db, BOB)
    running = db.query(TimeEntry).filter_by(user_id=BOB.id).one()
    with pytest.raises(HTTPException) as exc:
        invoice_for(db, running.id)
    assert code(exc) == 400
    assert db.query(Invoice).count() == 0


def test_the_unbilled_list_leaves_out_what_cannot_be_invoiced(db):
    good = log_time(db, ALICE)
    log_time(db, ALICE, billable=False)
    tt.timer_start(TimerStartRequest(project_id=project(db).id), db, BOB)
    db.add_all([
        Expense(category="Travel", project_id=project(db).id, amount=10, currency="USD", is_deleted=False,
                invoiced=False, status="recorded"),
        Expense(category="Gone", project_id=project(db).id, amount=99, currency="USD", is_deleted=True,
                invoiced=False, status="recorded"),
    ])
    db.commit()
    listing = tt.get_unbilled_items(project(db).id, db, ADMIN)
    assert [i.id for i in listing.time_entries] == [good["id"]]
    assert [e.category for e in listing.expenses] == ["Travel"]


def test_an_invoiced_entry_is_read_only(db):
    entry = log_time(db)
    invoice_for(db, entry["id"])
    for call in (
        lambda: tt.update_time_entry(entry["id"], TimeEntryUpdate(notes="x"), db, ADMIN),
        lambda: tt.update_time_entry(entry["id"], TimeEntryUpdate(hourly_rate=1.0), db, ADMIN),
        lambda: tt.delete_time_entry(entry["id"], db, ADMIN),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert code(exc) == 409
    assert db.get(TimeEntry, entry["id"]).hourly_rate == 100.0


# ---------------------------------------------------------------------------
# Giving work back when the invoice goes away
# ---------------------------------------------------------------------------

def billed(db):
    entry = log_time(db)
    result = invoice_for(db, entry["id"])
    return db.get(TimeEntry, entry["id"]), db.get(Invoice, result.invoice_id)


def assert_released(db, entry_id):
    db.expire_all()
    entry = db.get(TimeEntry, entry_id)
    assert (entry.invoiced, entry.invoice_id, entry.invoice_number, entry.status) == (False, None, None, "logged")
    assert db.query(ProjectInvoiceSource).count() == 0


def test_deleting_an_invoice_releases_its_time_entries(db):
    entry, invoice = billed(db)
    assert db.query(ProjectInvoiceSource).count() == 1
    invoice.is_deleted = True
    db.commit()
    assert_released(db, entry.id)


def test_cancelling_an_invoice_releases_its_time_entries(db):
    entry, invoice = billed(db)
    invoice.status = "cancelled"
    db.commit()
    assert_released(db, entry.id)


def test_other_status_changes_do_not_release_anything(db):
    entry, invoice = billed(db)
    for status in ("sent", "paid", "overdue"):
        invoice.status = status
        db.commit()
    db.expire_all()
    assert db.get(TimeEntry, entry.id).invoiced is True and db.query(ProjectInvoiceSource).count() == 1


def test_released_entries_can_be_invoiced_again(db):
    entry, invoice = billed(db)
    invoice.is_deleted = True
    db.commit()
    again = invoice_for(db, entry.id)
    assert again.invoice_id != invoice.id
    db.expire_all()
    assert db.get(TimeEntry, entry.id).invoice_id == again.invoice_id


def test_deleting_an_invoice_releases_its_expenses_too(db):
    expense = Expense(category="Travel", project_id=project(db).id, amount=40, currency="USD", is_deleted=False,
                      invoiced=False, status="recorded")
    db.add(expense)
    db.commit()
    result = invoice_for(db, expenses=[expense.id])
    db.expire_all()
    assert db.get(Expense, expense.id).invoiced is True
    db.get(Invoice, result.invoice_id).is_deleted = True
    db.commit()
    db.expire_all()
    released = db.get(Expense, expense.id)
    assert (released.invoiced, released.invoice_id) == (False, None)


def test_an_expense_whose_invoice_line_was_removed_is_still_released(db):
    expense = Expense(category="Travel", project_id=project(db).id, amount=40, currency="USD", is_deleted=False,
                      invoiced=False, status="recorded")
    other = Expense(category="Core", project_id=None, amount=5, currency="USD", is_deleted=False,
                    invoiced=False, status="recorded")
    db.add_all([expense, other])
    db.commit()
    result = invoice_for(db, expenses=[expense.id])
    # the invoice editor drops the line, which also drops its source row, but not the expense's link
    db.query(ProjectInvoiceSource).delete()
    db.query(InvoiceItem).filter_by(invoice_id=result.invoice_id).delete()
    other.invoice_id, other.invoiced = result.invoice_id, True   # not a project expense: left alone
    db.commit()
    db.get(Invoice, result.invoice_id).is_deleted = True
    db.commit()
    db.expire_all()
    released = db.get(Expense, expense.id)
    assert (released.invoiced, released.invoice_id) == (False, None)
    assert db.get(Expense, other.id).invoice_id == result.invoice_id


def test_only_the_deleted_invoices_work_is_released(db):
    first, second = log_time(db), log_time(db)
    one, two = invoice_for(db, first["id"]), invoice_for(db, second["id"])
    db.get(Invoice, one.invoice_id).is_deleted = True
    db.commit()
    db.expire_all()
    assert db.get(TimeEntry, first["id"]).invoiced is False
    assert db.get(TimeEntry, second["id"]).invoice_id == two.invoice_id


def test_a_hard_deleted_invoice_releases_its_entries(db):
    entry, invoice = billed(db)
    for item in db.query(InvoiceItem).filter_by(invoice_id=invoice.id).all():
        db.query(ProjectInvoiceSource).filter_by(invoice_item_id=item.id).delete()
        db.delete(item)
    db.query(ProjectInvoiceLink).delete()
    db.delete(invoice)
    db.commit()
    db.expire_all()
    assert db.get(TimeEntry, entry.id).invoiced is False


def test_an_organization_without_the_plugin_tables_is_unaffected():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[Client.__table__, Invoice.__table__, InvoiceItem.__table__])
    session = sessionmaker(bind=engine)()
    client = Client(name="Acme")
    session.add(client)
    session.flush()
    invoice = Invoice(number="INV-1", amount=1, subtotal=1, due_date=NOW, client_id=client.id, status="draft")
    session.add(invoice)
    session.commit()
    assert invoice_release._tables_exist(session) is False
    invoice.is_deleted = True
    session.commit()  # must not try to query tables that are not there
    assert session.get(Invoice, invoice.id).is_deleted is True


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["=SUM(A1:A9)", "+1+1", "-2+3", "@cmd", "\tx", "\rx"])
def test_spreadsheet_formulas_in_an_export_are_neutralised(text):
    assert tt._csv_cell(text) == "'" + text


@pytest.mark.parametrize("value", ["plain text", "", 1.5, "a=b", None])
def test_ordinary_cells_are_left_alone(value):
    assert tt._csv_cell(value) == value
