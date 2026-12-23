"""Tools API writes: allowed statuses, positive amounts, payment rules, audit entries."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from core.services.external_api_auth_service import AuthContext, Permission

inv = pytest.importorskip("commercial.tools_api.invoices")
pay = pytest.importorskip("commercial.tools_api.payments")
exp = pytest.importorskip("commercial.tools_api.expenses")
stm = pytest.importorskip("commercial.tools_api.bank_statements")
deps = pytest.importorskip("commercial.tools_api.deps")


def run(coro):
    return asyncio.run(coro)


def _auth(sandbox=False, write=True):
    return AuthContext(
        user_id="7", email="svc@example.com", api_key_id="client_abc", is_authenticated=True,
        permissions={Permission.READ, Permission.WRITE} if write else {Permission.READ},
        is_sandbox=sandbox,
    )


class _Q:
    def __init__(self, db):
        self.db = db

    def filter(self, *a, **k):
        return self

    def first(self):
        return self.db.firsts.pop(0) if self.db.firsts else None

    def scalar(self):
        return self.db.scalar_value

    def all(self):
        return list(self.db.alls)

    def with_for_update(self):
        return self


class FakeDB:
    def __init__(self, *firsts, scalar_value=0, alls=()):
        self.firsts = list(firsts)
        self.alls = list(alls)
        self.scalar_value = scalar_value
        self.added = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, *a):
        return _Q(self)

    def add(self, obj):
        self.added.append(obj)
        obj.id = getattr(obj, "id", None) or 99

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, *_):
        pass

    def flush(self):
        pass


@pytest.fixture(autouse=True)
def _open_gates(monkeypatch):
    for mod in (inv, pay, exp, stm):
        monkeypatch.setattr(mod, "_check_domain_access", lambda *a, **k: None)


@pytest.fixture
def audits(monkeypatch):
    calls = []
    for mod in (inv, pay, exp, stm):
        monkeypatch.setattr(mod, "audit_tool_write", lambda *a, **k: calls.append(a[2:5]))
    return calls


# ------------------------------------------------------------------ shared

def test_sandbox_keys_cannot_write_through_the_tools_api():
    with pytest.raises(HTTPException) as exc:
        deps.require_write(_auth(sandbox=True), None, "invoices")
    assert exc.value.status_code == 403
    assert "Sandbox" in exc.value.detail


def test_read_only_keys_cannot_write():
    with pytest.raises(HTTPException) as exc:
        deps.require_write(_auth(write=False), None, "invoices")
    assert exc.value.status_code == 403


# ------------------------------------------------------------------ invoices

@pytest.mark.parametrize("amount", [0, -5])
def test_invoice_amount_must_be_positive(amount):
    with pytest.raises(ValidationError):
        inv.CreateInvoiceBody(client_id=1, amount=amount, due_date="2026-12-31")


def test_invoice_currency_must_be_three_letters():
    with pytest.raises(ValidationError):
        inv.CreateInvoiceBody(client_id=1, amount=10, due_date="2026-12-31", currency="US")


def _invoice(status="draft"):
    return SimpleNamespace(id=1, number="INV-1", status=status, amount=100.0, client_id=1, currency="USD",
                           due_date=None, notes=None, description=None, paid_amount=0,
                           created_at=None, updated_at=None)


def _set_status(monkeypatch, invoice, new_status, policy=None):
    monkeypatch.setattr(inv, "_get_or_404", lambda db, i: invoice)
    monkeypatch.setattr(inv, "client_status_change_error", policy or (lambda *a: None))
    return run(inv.update_invoice_status(
        1, inv.UpdateInvoiceStatusBody(status=new_status),
        tenant_db=FakeDB(), auth_context=_auth(), master_db=None))


@pytest.mark.parametrize("status", ["paid", "partially_paid"])
def test_status_cannot_be_set_to_a_payment_driven_value(monkeypatch, status):
    with pytest.raises(HTTPException) as exc:
        _set_status(monkeypatch, _invoice(), status)
    assert exc.value.status_code == 409


def test_unknown_invoice_status_is_a_422(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        _set_status(monkeypatch, _invoice(), "whatever")
    assert exc.value.status_code == 422


def test_approval_policy_is_enforced_on_status_writes(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        _set_status(monkeypatch, _invoice(), "sent", policy=lambda *a: "requires approval")
    assert exc.value.status_code == 409


def test_a_normal_status_change_works_and_is_audited(monkeypatch, audits):
    invoice = _invoice()
    _set_status(monkeypatch, invoice, "sent")
    assert invoice.status == "sent"
    assert audits and audits[0][:2] == ("UPDATE", "invoice")


def test_status_that_is_already_paid_can_be_left_unchanged(monkeypatch):
    invoice = _invoice("paid")
    _set_status(monkeypatch, invoice, "paid")
    assert invoice.status == "paid"


def test_duplicate_invoice_number_is_refused(monkeypatch):
    db = FakeDB(SimpleNamespace(id=1), SimpleNamespace(id=5))  # client found, number already used
    with pytest.raises(HTTPException) as exc:
        run(inv.create_invoice(
            inv.CreateInvoiceBody(client_id=1, amount=10, due_date="2026-12-31", number="INV-1"),
            tenant_db=db, auth_context=_auth(), master_db=None))
    assert exc.value.status_code == 409


def test_new_invoice_cannot_start_as_paid():
    db = FakeDB(SimpleNamespace(id=1))
    with pytest.raises(HTTPException) as exc:
        run(inv.create_invoice(
            inv.CreateInvoiceBody(client_id=1, amount=10, due_date="2026-12-31", status="paid"),
            tenant_db=db, auth_context=_auth(), master_db=None))
    assert exc.value.status_code == 409


# ------------------------------------------------------------------ payments

def _patch_payment_core(monkeypatch, invoice, locked=False, currency_ok=True):
    from core.routers import payments as core_payments

    monkeypatch.setattr(core_payments, "_lock_invoice", lambda db, i, **k: invoice)
    monkeypatch.setattr(core_payments, "_recompute_invoice_status", lambda db, i: i.status)
    monkeypatch.setattr(core_payments, "_after_status_commit", lambda *a: None)
    if locked:
        def _refuse(db, i):
            raise HTTPException(status_code=409, detail="locked")
        monkeypatch.setattr(core_payments, "_ensure_payments_allowed", _refuse)
    else:
        monkeypatch.setattr(core_payments, "_ensure_payments_allowed", lambda db, i: None)


def _pay(db, **body):
    body.setdefault("invoice_id", 1)
    body.setdefault("amount", 10)
    return run(pay.create_payment(pay.CreatePaymentBody(**body), tenant_db=db,
                                  auth_context=_auth(), master_db=None))


@pytest.mark.parametrize("amount", [0, -1])
def test_payment_amount_must_be_positive(amount):
    with pytest.raises(ValidationError):
        pay.CreatePaymentBody(invoice_id=1, amount=amount)


def test_payment_on_a_locked_invoice_is_refused(monkeypatch):
    _patch_payment_core(monkeypatch, _invoice("cancelled"), locked=True)
    with pytest.raises(HTTPException) as exc:
        _pay(FakeDB())
    assert exc.value.status_code == 409


def test_payment_in_another_currency_is_refused(monkeypatch):
    _patch_payment_core(monkeypatch, _invoice())
    with pytest.raises(HTTPException) as exc:
        _pay(FakeDB(), currency="EUR")
    assert exc.value.status_code == 400


def test_overpayment_is_refused(monkeypatch):
    _patch_payment_core(monkeypatch, _invoice())  # amount 100
    db = FakeDB(scalar_value=95.0)  # 5 left
    with pytest.raises(HTTPException) as exc:
        _pay(db, amount=10)
    assert exc.value.status_code == 409
    assert "remaining balance" in exc.value.detail
    assert db.commits == 0


def test_payment_up_to_the_balance_commits_once_and_is_audited(monkeypatch, audits):
    _patch_payment_core(monkeypatch, _invoice())
    db = FakeDB(scalar_value=90.0)
    result = _pay(db, amount=10, reference_number="R-1")
    assert result.success
    assert db.commits == 1
    assert len(db.added) == 1 and db.added[0].amount == 10
    assert audits and audits[0][:2] == ("CREATE", "payment")


def test_repeating_a_reference_number_returns_the_existing_payment(monkeypatch):
    _patch_payment_core(monkeypatch, _invoice())
    existing = SimpleNamespace(id=3, invoice_id=1, amount=10, currency="USD", payment_date=None,
                               payment_method="other", reference_number="R-1", notes=None, created_at=None)
    other = SimpleNamespace(id=2, reference_number="R-0")
    db = FakeDB(alls=[other, existing])
    result = _pay(db, amount=10, reference_number="R-1")
    assert result.data["id"] == 3
    assert not db.added and db.commits == 0 and db.rollbacks == 1


# ------------------------------------------------------------------ expenses

def _create_expense(db, **body):
    body.setdefault("amount", 5)
    body.setdefault("category", "travel")
    return run(exp.create_expense(exp.CreateExpenseBody(**body), tenant_db=db,
                                  auth_context=_auth(), master_db=None))


def _expense(status="recorded"):
    return SimpleNamespace(id=4, status=status, category="travel", amount=5, currency="USD", vendor=None,
                           expense_date=None, notes=None, invoice_id=None, payment_method=None,
                           reference_number=None, created_at=None, updated_at=None)


@pytest.mark.parametrize("amount", [0, -3])
def test_expense_amount_must_be_positive(amount):
    with pytest.raises(ValidationError):
        exp.CreateExpenseBody(amount=amount, category="x")


@pytest.mark.parametrize("status,code", [("approved", 409), ("pending_approval", 409), ("nonsense", 422)])
def test_expense_cannot_be_created_with_an_approval_or_unknown_status(status, code):
    with pytest.raises(HTTPException) as exc:
        _create_expense(FakeDB(), status=status)
    assert exc.value.status_code == code


def test_expense_must_point_at_a_real_invoice():
    with pytest.raises(HTTPException) as exc:
        _create_expense(FakeDB(), invoice_id=999)  # no invoice row found
    assert exc.value.status_code == 404


def test_recorded_expense_is_created_and_audited(audits):
    result = _create_expense(FakeDB(), status="recorded")
    assert result.success
    assert audits and audits[0][:2] == ("CREATE", "expense")


def _patch_expense(monkeypatch, expense, **body):
    monkeypatch.setattr(exp, "_get_or_404", lambda db, i: expense)
    return run(exp.update_expense(4, exp.UpdateExpenseBody(**body), tenant_db=FakeDB(),
                                  auth_context=_auth(), master_db=None))


def test_expense_in_approval_cannot_be_edited(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        _patch_expense(monkeypatch, _expense("pending_approval"), notes="x")
    assert exc.value.status_code == 400


def test_expense_status_cannot_jump_into_the_approval_workflow(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        _patch_expense(monkeypatch, _expense("recorded"), status="approved")
    assert exc.value.status_code == 409


def test_invalid_expense_status_transition_is_refused(monkeypatch):
    with pytest.raises(HTTPException) as exc:
        _patch_expense(monkeypatch, _expense("recorded"), status="draft")
    assert exc.value.status_code == 409


def test_allowed_expense_transition_and_edit_work(monkeypatch, audits):
    expense = _expense("recorded")
    _patch_expense(monkeypatch, expense, status="reimbursed", notes="paid back")
    assert expense.status == "reimbursed" and expense.notes == "paid back"
    assert audits and audits[0][:2] == ("UPDATE", "expense")


def test_expense_in_approval_cannot_be_deleted(monkeypatch):
    monkeypatch.setattr(exp, "_get_or_404", lambda db, i: _expense("approved"))
    with pytest.raises(HTTPException) as exc:
        run(exp.delete_expense(4, tenant_db=FakeDB(), auth_context=_auth(), master_db=None))
    assert exc.value.status_code == 400


# ------------------------------------------------------------------ statements

def test_statement_status_must_be_a_known_value():
    with pytest.raises(HTTPException) as exc:
        run(stm.update_statement_meta(
            1, stm.UpdateStatementMetaBody(status="whatever"),
            tenant_db=FakeDB(), auth_context=_auth(), master_db=None))
    assert exc.value.status_code == 422


def test_statement_meta_ignores_the_removed_account_name_field():
    assert "account_name" not in stm.UpdateStatementMetaBody.model_fields
