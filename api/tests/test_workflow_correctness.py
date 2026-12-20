"""Workflow runner correctness: templates per trigger, bounded retries, run-selected-only,
drafts, and not acting on invoices that were already overdue before a workflow existed."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.models.database import set_tenant_context
from core.models.models_per_tenant import (
    Client,
    Invoice,
    Reminder,
    WorkflowDefinition,
    WorkflowExecutionLog,
)
from core.services import workflow_service as ws
from core.services.workflow_service import SUPPORTED_TRIGGERS, WorkflowService


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    # encrypted columns need a per-tenant key the test database does not have
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")
    monkeypatch.setattr(ws.FeatureConfigService, "is_enabled", lambda *a, **k: True)
    set_tenant_context(1)


@pytest.fixture(autouse=True)
def _clean(db_session):
    # conftest deletes users before db_session tears down; our rows reference them
    yield
    db_session.rollback()
    for model in (WorkflowExecutionLog, Reminder, Invoice, Client, WorkflowDefinition):
        db_session.query(model).delete()
    db_session.commit()


@pytest.fixture
def admin(create_test_user):
    return create_test_user(email="wf-admin@example.com", role="admin")


def _client(db, name="Acme Co"):
    client = Client(name=name)
    db.add(client)
    db.commit()
    return client


def _invoice(db, client, admin, number, *, due, status="sent"):
    inv = Invoice(
        number=number, amount=100, subtotal=100, currency="USD", due_date=due,
        status=status, client_id=client.id, created_by_user_id=admin.id,
    )
    db.add(inv)
    db.commit()
    return inv


def _workflow(db, trigger, key, *, created_at=None, actions=None):
    wf = WorkflowDefinition(
        name=key, key=key, trigger_type=trigger, conditions={},
        actions=actions or {"send_internal_notification": False, "create_internal_task": True},
        is_enabled=True, is_system=False, is_default=False,
        created_at=created_at or datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db.add(wf)
    db.commit()
    return wf


def _tasks(db):
    return db.query(Reminder).order_by(Reminder.id).all()


# ── W1: task title template per trigger ──────────────────────────────────────


@pytest.mark.parametrize("trigger", sorted(SUPPORTED_TRIGGERS))
def test_new_workflows_get_their_own_triggers_default_title(db_session, trigger):
    wf = WorkflowService(db_session).create_workflow(
        name=f"wf {trigger}", description=None, trigger_type=trigger,
        action_ids=["create_internal_task"],
    )
    assert wf.actions["task_title_template"] == SUPPORTED_TRIGGERS[trigger]["default_task_title_template"]


def test_client_workflow_with_an_overdue_invoice_title_template_still_creates_its_task(db_session, admin):
    # existing rows were saved with the overdue-invoice title for every trigger
    _workflow(
        db_session, "client_created", "legacy-client",
        actions={
            "send_internal_notification": False, "create_internal_task": True,
            "task_title_template": "Follow up on overdue invoice #{invoice_number}",
        },
    )
    _client(db_session, "Globex")

    stats = WorkflowService(db_session).process_client_created_workflows()

    assert stats["errors"] == []
    titles = [t.title for t in _tasks(db_session)]
    assert titles == ["Onboard new client Globex"]


def test_render_template_only_fills_plain_placeholders():
    render = WorkflowService._render_template
    assert render("Hi {name}", {"name": "Ann"}) == "Hi Ann"
    assert render("Hi {nope}", {"name": "Ann"}, fallback="Default {name}") == "Default Ann"
    assert render("Hi {nope}", {"name": "Ann"}) == "Hi {nope}"  # no fallback: left as written, no crash
    # attribute access / format specs are not interpreted
    assert render("{name.__class__}", {"name": "Ann"}) == "{name.__class__}"
    assert render("{name:>20}", {"name": "Ann"}) == "{name:>20}"


# ── W2: bounded retries of failed events ─────────────────────────────────────


def _overdue_setup(db, admin):
    client = _client(db)
    wf = _workflow(db, "invoice_became_overdue", "retry-wf", created_at=datetime.now(timezone.utc) - timedelta(days=10))
    inv = _invoice(db, client, admin, "RETRY-1", due=datetime.now(timezone.utc) - timedelta(days=2))
    return wf, inv


def _log(db, wf, inv):
    return db.query(WorkflowExecutionLog).filter_by(workflow_id=wf.id, event_key=f"invoice:{inv.id}:overdue").all()


def test_failed_event_is_retried_after_the_backoff_and_then_succeeds(db_session, admin, monkeypatch):
    wf, inv = _overdue_setup(db_session, admin)
    svc = WorkflowService(db_session)
    monkeypatch.setattr(svc, "_resolve_assigned_user", lambda invoice: None)

    first = svc.process_due_invoice_workflows()
    rows = _log(db_session, wf, inv)
    assert len(first["errors"]) == 1 and [r.status for r in rows] == ["failed"]
    assert rows[0].details["attempts"] == 1

    # right away: still inside the backoff window, so not retried
    again = WorkflowService(db_session).process_due_invoice_workflows()
    assert again["errors"] == [] and _log(db_session, wf, inv)[0].details["attempts"] == 1

    # after the backoff the runner tries again; the owner can be resolved now
    rows[0].created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.commit()
    WorkflowService(db_session).process_due_invoice_workflows()
    rows = _log(db_session, wf, inv)
    assert len(rows) == 1 and rows[0].status == "success"  # same row, updated
    assert [t.extra_metadata["invoice_id"] for t in _tasks(db_session)] == [inv.id]


def test_failed_event_stops_after_the_attempt_cap_but_a_manual_run_still_retries(db_session, admin, monkeypatch):
    wf, inv = _overdue_setup(db_session, admin)
    svc = WorkflowService(db_session)
    monkeypatch.setattr(svc, "_resolve_assigned_user", lambda invoice: None)
    svc.process_due_invoice_workflows()
    row = _log(db_session, wf, inv)[0]
    row.details = {**row.details, "attempts": WorkflowService.MAX_FAILED_ATTEMPTS}
    row.created_at = datetime.now(timezone.utc) - timedelta(days=1)
    db_session.commit()

    capped = WorkflowService(db_session).process_due_invoice_workflows()
    assert capped["errors"] == [] and capped["skipped_count"] >= 1
    assert _tasks(db_session) == []

    manual = WorkflowService(db_session).run_workflow_now(wf.id)  # "Run now" / Rerun in the UI
    assert manual["errors"] == []
    assert _log(db_session, wf, inv)[0].status == "success"
    assert len(_tasks(db_session)) == 1


def test_a_succeeded_event_is_never_rerun(db_session, admin):
    wf, inv = _overdue_setup(db_session, admin)
    WorkflowService(db_session).process_due_invoice_workflows()
    assert len(_tasks(db_session)) == 1
    WorkflowService(db_session).run_workflow_now(wf.id)
    assert len(_tasks(db_session)) == 1


# ── run only the selected workflow ───────────────────────────────────────────


def test_run_now_runs_only_the_selected_workflow(db_session, admin):
    a = _workflow(db_session, "invoice_created", "wf-a")
    b = _workflow(db_session, "invoice_created", "wf-b")
    client = _client(db_session)
    inv = _invoice(db_session, client, admin, "RUN-1", due=datetime.now(timezone.utc) + timedelta(days=5))

    WorkflowService(db_session).run_workflow_now(a.id)

    logged = {l.workflow_id for l in db_session.query(WorkflowExecutionLog).filter_by(entity_id=str(inv.id))}
    assert logged == {a.id}
    assert b.id not in logged


# ── drafts ───────────────────────────────────────────────────────────────────


def test_invoice_created_workflow_ignores_drafts_until_they_are_sent(db_session, admin):
    wf = _workflow(db_session, "invoice_created", "wf-drafts")
    client = _client(db_session)
    inv = _invoice(db_session, client, admin, "DRAFT-1", due=datetime.now(timezone.utc) + timedelta(days=5), status="draft")

    stats = WorkflowService(db_session).process_invoice_created_workflows()
    assert stats["processed_count"] == 0 and _tasks(db_session) == []

    inv.status = "sent"
    db_session.commit()
    stats = WorkflowService(db_session).process_invoice_created_workflows()
    assert stats["created_task_count"] == 1


# ── W4: only invoices that fell due after the workflow existed ───────────────


def test_overdue_workflow_ignores_invoices_that_were_already_overdue(db_session, admin):
    client = _client(db_session)
    wf = _workflow(db_session, "invoice_became_overdue", "wf-guard", created_at=datetime.now(timezone.utc) - timedelta(days=10))
    old = _invoice(db_session, client, admin, "OLD-1", due=datetime.now(timezone.utc) - timedelta(days=60))
    fresh = _invoice(db_session, client, admin, "NEW-1", due=datetime.now(timezone.utc) - timedelta(days=3))

    WorkflowService(db_session).run_workflow_now(wf.id)

    handled = {int(l.entity_id) for l in db_session.query(WorkflowExecutionLog).filter_by(workflow_id=wf.id)}
    assert handled == {fresh.id}
    assert old.id not in handled


# ── two runners must not both retry the same failed event ────────────────────


def test_only_one_runner_can_claim_a_failed_event(db_session, admin, monkeypatch):
    from types import SimpleNamespace

    wf, inv = _overdue_setup(db_session, admin)
    svc = WorkflowService(db_session)
    monkeypatch.setattr(svc, "_resolve_assigned_user", lambda invoice: None)
    svc.process_due_invoice_workflows()
    row = _log(db_session, wf, inv)[0]
    # both runners read the row as it is now (what a second replica would have loaded)
    seen_by_a = SimpleNamespace(id=row.id, status=row.status, created_at=row.created_at)
    seen_by_b = SimpleNamespace(id=row.id, status=row.status, created_at=row.created_at)

    assert WorkflowService(db_session)._claim_failed_log(seen_by_a) is True
    assert WorkflowService(db_session)._claim_failed_log(seen_by_b) is False  # lost the race


def test_a_claimed_event_is_not_retried_again_inside_the_backoff(db_session, admin, monkeypatch):
    wf, inv = _overdue_setup(db_session, admin)
    svc = WorkflowService(db_session)
    monkeypatch.setattr(svc, "_resolve_assigned_user", lambda invoice: None)
    svc.process_due_invoice_workflows()
    row = _log(db_session, wf, inv)[0]
    row.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.commit()

    # runner A claims it (and is still working: nothing recorded yet)
    claimer = WorkflowService(db_session)
    assert claimer._has_execution_log(wf.id, f"invoice:{inv.id}:overdue") is False
    # runner B, a moment later, sees a fresh attempt time and leaves it alone
    assert WorkflowService(db_session)._has_execution_log(wf.id, f"invoice:{inv.id}:overdue") is True


def test_a_manual_run_cannot_take_an_event_another_runner_is_working_on(db_session, admin, monkeypatch):
    wf, inv = _overdue_setup(db_session, admin)
    svc = WorkflowService(db_session)
    monkeypatch.setattr(svc, "_resolve_assigned_user", lambda invoice: None)
    svc.process_due_invoice_workflows()
    row = _log(db_session, wf, inv)[0]
    row.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.commit()
    key = f"invoice:{inv.id}:overdue"

    assert WorkflowService(db_session)._has_execution_log(wf.id, key) is False  # runner A claims
    assert _log(db_session, wf, inv)[0].status == "retrying"

    manual = WorkflowService(db_session)
    manual._manual_run = True  # "Run now" ignores backoff and attempt cap, not a live claim
    assert manual._has_execution_log(wf.id, key) is True


def test_an_abandoned_claim_can_be_taken_over_after_the_lease(db_session, admin, monkeypatch):
    wf, inv = _overdue_setup(db_session, admin)
    svc = WorkflowService(db_session)
    monkeypatch.setattr(svc, "_resolve_assigned_user", lambda invoice: None)
    svc.process_due_invoice_workflows()
    row = _log(db_session, wf, inv)[0]
    row.status = "retrying"  # the runner that claimed it crashed
    row.created_at = datetime.now(timezone.utc) - WorkflowService.CLAIM_LEASE - timedelta(minutes=1)
    db_session.commit()

    manual = WorkflowService(db_session)
    manual._manual_run = True
    assert manual._has_execution_log(wf.id, f"invoice:{inv.id}:overdue") is False


def test_a_failure_after_a_failed_outcome_commit_is_recorded_on_the_claimed_row(db_session, admin, monkeypatch):
    wf, inv = _overdue_setup(db_session, admin)
    svc = WorkflowService(db_session)
    monkeypatch.setattr(svc, "_resolve_assigned_user", lambda invoice: None)
    svc.process_due_invoice_workflows()
    row = _log(db_session, wf, inv)[0]
    row.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.commit()
    key = f"invoice:{inv.id}:overdue"

    retry = WorkflowService(db_session)
    assert retry._has_execution_log(wf.id, key) is False  # claimed -> "retrying"
    # the success outcome is staged, then the commit fails and the runner rolls back
    retry._save_log(WorkflowExecutionLog(workflow_id=wf.id, event_key=key, entity_type="invoice",
                                         entity_id=str(inv.id), status="success", details={}))
    db_session.rollback()
    # recording the failure must update the claimed row, not insert a second one
    retry._save_log(WorkflowExecutionLog(workflow_id=wf.id, event_key=key, entity_type="invoice",
                                         entity_id=str(inv.id), status="failed", details={"error": "boom"}))
    db_session.commit()

    rows = _log(db_session, wf, inv)
    assert len(rows) == 1 and rows[0].status == "failed"
    assert rows[0].details["attempts"] == 2 and rows[0].details["error"] == "boom"


# ── retired actions (send_client_email / send_slack_notification) ────────────

RETIRED = {"send_client_email", "send_slack_notification"}


def test_catalog_no_longer_offers_the_retired_actions(db_session):
    ids = {a["id"] for a in WorkflowService(db_session).get_catalog()["actions"]}
    assert ids == {"send_internal_notification", "create_internal_task", "add_client_note", "assign_to_specific_user"}
    assert not (RETIRED & set(ws.SUPPORTED_ACTIONS))


def test_saving_a_workflow_that_still_lists_a_retired_action_ignores_it(db_session):
    svc = WorkflowService(db_session)
    wf = svc.create_workflow(
        name="old style", description=None, trigger_type="client_created",
        action_ids=["create_internal_task", "send_client_email", "send_slack_notification"],
    )
    assert wf.actions["create_internal_task"] is True
    assert not (RETIRED & set(wf.actions))

    updated = svc.update_workflow(
        wf.id, name="old style 2", description=None,
        action_ids=["add_client_note", "send_client_email"],
    )
    assert updated.actions["add_client_note"] is True and not (RETIRED & set(updated.actions))

    # a workflow with only retired actions is the same as one with none selected
    with pytest.raises(ValueError, match="Select at least one"):
        svc.create_workflow(name="only retired", description=None, trigger_type="client_created",
                            action_ids=["send_slack_notification"])


def test_stored_retired_flags_do_nothing_when_the_workflow_runs(db_session, admin):
    _workflow(
        db_session, "client_created", "legacy-flags",
        actions={
            "send_internal_notification": False, "create_internal_task": True,
            "send_client_email": True, "send_slack_notification": True,
        },
    )
    _client(db_session, "Initech")

    stats = WorkflowService(db_session).process_client_created_workflows()

    assert stats["errors"] == [] and stats["created_task_count"] == 1
    assert "client_email_count" not in stats and "slack_notification_count" not in stats
    log = db_session.query(WorkflowExecutionLog).one()
    assert log.status == "success" and not ({"client_email_sent", "slack_notification_sent"} & set(log.details))


# ── licence gate on every entry point ────────────────────────────────────────


def test_process_all_workflows_runs_nothing_when_the_feature_is_off(db_session, monkeypatch):
    monkeypatch.setattr(ws.FeatureConfigService, "is_enabled", lambda *a, **k: False)
    svc = WorkflowService(db_session)
    # any processor running would be a licence bypass
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("processor ran without the licence"))
    for attr in (
        "process_due_invoice_workflows", "process_invoice_created_workflows", "process_payment_received_workflows",
        "process_client_created_workflows", "process_expense_created_workflows",
        "process_expense_submitted_for_approval_workflows",
    ):
        monkeypatch.setattr(svc, attr, boom)

    stats = svc.process_all_workflows()

    assert stats["processed_count"] == 0 and stats["errors"] == []


def test_run_now_is_refused_when_the_feature_is_off(db_session, admin, monkeypatch):
    wf = _workflow(db_session, "client_created", "gated")
    monkeypatch.setattr(ws.FeatureConfigService, "is_enabled", lambda *a, **k: False)
    with pytest.raises(ValueError, match="not enabled"):
        WorkflowService(db_session).run_workflow_now(wf.id)
