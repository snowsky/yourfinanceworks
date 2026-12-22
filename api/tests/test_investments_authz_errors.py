"""Investments: who may change or export, the paths that used to fail every time,
and how errors reach the caller.

The route functions run for real against an in-memory database.
"""
import asyncio
import inspect
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import plugins.investments.router as inv
from core.exceptions.base import (
    BusinessRuleError, ForbiddenError, NotFoundError, ValidationError as CoreValidationError,
)
from core.models.models_per_tenant import Base
from plugins.investments.exceptions import (
    ConflictError, DuplicateTransactionError, InvestmentError, ResourceNotFoundError, TenantAccessError,
    ValidationError, FileValidationError,
)
from plugins.investments.models import (
    FileAttachment, InvestmentHolding, InvestmentPortfolio, InvestmentTransaction,
)
from plugins.investments.schemas import HoldingCreate, PortfolioCreate

ADMIN = SimpleNamespace(id=1, email="a", role="admin", is_superuser=False, tenant_id=1)
MEMBER = SimpleNamespace(id=2, email="m", role="user", is_superuser=False, tenant_id=1)
VIEWER = SimpleNamespace(id=3, email="v", role="viewer", is_superuser=False, tenant_id=1)
OTHER_ORG = SimpleNamespace(id=4, email="o", role="admin", is_superuser=False, tenant_id=2)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[
        InvestmentPortfolio.__table__, InvestmentHolding.__table__,
        InvestmentTransaction.__table__, FileAttachment.__table__,
    ])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def make_portfolio(db, user=MEMBER):
    out = run(inv.create_portfolio(PortfolioCreate(name="Main", portfolio_type="taxable"), user, db))
    return out.portfolio.id


def make_holding(db, portfolio_id, user=MEMBER):
    holding = run(inv.create_holding(
        portfolio_id=portfolio_id, current_user=user, db=db,
        holding=HoldingCreate(security_symbol="ACME", security_name="Acme", security_type="stock",
                              asset_class="stocks", quantity=Decimal("10"), cost_basis=Decimal("1000"),
                              purchase_date=date(2026, 1, 5)),
    )) if "holding" in inspect.signature(inv.create_holding).parameters else None
    return holding


def code(exc):
    return exc.value.status_code


# ---------------------------------------------------------------------------
# who may change or export
# ---------------------------------------------------------------------------

GATED = {
    "create_portfolio", "update_portfolio", "delete_portfolio", "restore_portfolio", "create_holding",
    "update_all_prices", "update_holding", "update_holding_price", "delete_holding", "create_transaction",
    "export_tax_data", "export_portfolio_data", "export_transactions_csv", "export_holdings_csv",
    "get_portfolio_backup_data", "get_portfolio_community_sentiment", "upload_portfolio_files",
    "reprocess_portfolio_file", "delete_portfolio_file",
}
ADMIN_ONLY = {"empty_recycle_bin", "permanent_delete_portfolio"}


def call_with_everything_mocked(name, user):
    fn = getattr(inv, name)
    kwargs = {p: MagicMock() for p in inspect.signature(fn).parameters}
    kwargs["current_user"] = user
    return run(fn(**kwargs))


@pytest.mark.parametrize("name", sorted(GATED | ADMIN_ONLY))
def test_a_viewer_cannot_change_or_export_anything(name):
    with pytest.raises(HTTPException) as exc:
        call_with_everything_mocked(name, VIEWER)
    assert code(exc) == 403


@pytest.mark.parametrize("name", sorted(ADMIN_ONLY))
def test_irreversible_actions_are_admin_only(name):
    with pytest.raises(HTTPException) as exc:
        call_with_everything_mocked(name, MEMBER)
    assert code(exc) == 403


def test_every_route_that_changes_or_exports_is_gated():
    """A new write or export route cannot be added without a role check."""
    import ast
    import pathlib
    tree = ast.parse(pathlib.Path(inv.__file__).read_text())
    ungated = []
    for node in tree.body:
        if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
            continue
        verbs = [d.func.attr for d in node.decorator_list
                 if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                 and getattr(d.func.value, "id", "") == "investment_router"]
        path = next((d.args[0].value for d in node.decorator_list if isinstance(d, ast.Call) and d.args), "")
        if not verbs:
            continue
        sensitive = any(v != "get" for v in verbs) or any(w in path for w in ("export", "backup", "sentiment", "tax-export"))
        if sensitive and node.name not in GATED | ADMIN_ONLY:
            ungated.append(node.name)
    assert ungated == []


def test_a_member_can_still_use_the_portfolio_pages_and_a_viewer_can_read(db):
    pid = make_portfolio(db)                                                                    # a member creates
    assert run(inv.get_portfolio(portfolio_id=pid, current_user=VIEWER, db=db)).id == pid       # a viewer reads
    assert run(inv.get_price_status(current_user=VIEWER, db=db)) is not None


# ---------------------------------------------------------------------------
# paths that used to fail every time
# ---------------------------------------------------------------------------

def record_buy(db, pid, hid, user=MEMBER, amount="500"):
    return run(inv.create_transaction(
        transaction={"transaction_type": "buy", "holding_id": hid, "quantity": "5", "price_per_share": "100",
                     "total_amount": amount, "fees": "0", "transaction_date": date(2026, 2, 1)},
        portfolio_id=pid, current_user=user, db=db))


def test_a_buy_can_be_recorded_read_back_and_exported(db):
    pid = make_portfolio(db)
    holding = make_holding(db, pid)
    tx = record_buy(db, pid, holding.id)
    assert tx.transaction_type == "buy" or str(tx.transaction_type).endswith("BUY")
    fetched = run(inv.get_transaction(transaction_id=tx.id, current_user=MEMBER, db=db))
    assert fetched.id == tx.id
    export = run(inv.export_tax_data(portfolio_id=pid, tax_year=2026, current_user=MEMBER, db=db))
    assert export.tax_year == 2026 and [t.id for t in export.transactions] == [tx.id]


def test_an_identical_transaction_right_after_is_refused_as_a_duplicate(db):
    pid = make_portfolio(db)
    holding = make_holding(db, pid)
    record_buy(db, pid, holding.id)
    with pytest.raises(DuplicateTransactionError):          # a 409, not a server error
        record_buy(db, pid, holding.id)
    assert db.query(InvestmentTransaction).count() == 1


def test_another_organizations_transaction_is_not_found(db):
    pid = make_portfolio(db)
    holding = make_holding(db, pid)
    tx = record_buy(db, pid, holding.id)
    with pytest.raises(ResourceNotFoundError):
        run(inv.get_transaction(transaction_id=tx.id, current_user=OTHER_ORG, db=db))


def test_price_status_returns_counts_and_not_an_error_body(db):
    pid = make_portfolio(db)
    make_holding(db, pid)
    status = run(inv.get_price_status(current_user=MEMBER, db=db))
    assert "error" not in status


# ---------------------------------------------------------------------------
# how errors reach the caller
# ---------------------------------------------------------------------------

def test_a_missing_portfolio_is_not_found_and_not_a_server_error(db):
    with pytest.raises(ResourceNotFoundError):
        run(inv.get_portfolio(portfolio_id=999, current_user=MEMBER, db=db))


@pytest.mark.parametrize("raised, expected", [
    (NotFoundError("Portfolio 5 not found"), ResourceNotFoundError),
    (ForbiddenError("not yours"), TenantAccessError),
    (CoreValidationError("bad quantity"), ValidationError),
    (BusinessRuleError("not allowed"), ValidationError),
])
def test_application_errors_keep_their_meaning(raised, expected):
    out = inv._translate(raised, "Failed to do it")
    assert type(out) is expected and str(out) == str(raised)


def test_an_unexpected_error_never_shows_its_text_to_the_caller():
    out = inv._translate(RuntimeError("password=hunter2 at /srv/secret/path"), "Failed to do it")
    assert type(out) is InvestmentError
    assert out.message == "Failed to do it" and "hunter2" not in str(out)


def test_http_errors_and_specific_investment_errors_pass_through_untouched():
    http = HTTPException(status_code=403, detail="no")
    assert inv._translate(http, "x") is http
    bad_file = FileValidationError("only PDF or CSV")
    assert inv._translate(bad_file, "x") is bad_file


def test_the_role_check_is_not_swallowed_into_a_server_error(db):
    """The gate sits outside the handler's try, so it answers 403 and not 500."""
    with pytest.raises(HTTPException) as exc:
        run(inv.delete_portfolio(portfolio_id=1, current_user=VIEWER, db=db))
    assert code(exc) == 403
