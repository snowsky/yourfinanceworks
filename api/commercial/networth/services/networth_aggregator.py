"""Net-worth aggregation service.

Collects current balances from three sources:
- Bank: latest non-null balance per ``BankStatement.bank_name`` and card type
  from ``BankStatementTransaction``. A credit card balance is money owed; a
  negative one (overpaid) is money the issuer owes back.
- Investment: sum of ``InvestmentHolding.current_value`` per
  ``InvestmentPortfolio`` (skipped silently if the investments plugin is
  not installed).
- Liability: the stored balance on each ``FinancialLiability``.

A snapshot run writes one row per account into ``net_worth_snapshots`` keyed
by today's date. Rows keep their own currency; totals are converted to the
organization's currency, and accounts with no exchange rate are left out of the
totals and reported. The summary endpoint reads the most recent snapshot date;
the history endpoint reads the last snapshot of each month.
"""

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional

from sqlalchemy import desc
from sqlalchemy.orm import Session

from commercial.networth.models import (
    AccountKind,
    FinancialLiability,
    NetWorthSnapshot,
)
from core.models.database import get_master_db, get_tenant_context
from core.models.models import Tenant
from core.models.models_per_tenant import BankStatement, BankStatementTransaction
from core.services.cashflow_patterns import BANK_STATEMENT_READY_STATUSES
from core.services.currency_service import CurrencyService

logger = logging.getLogger(__name__)


@dataclass
class AccountBalance:
    """One account's contribution to net worth at a point in time."""

    account_kind: str
    label: str
    balance: float
    currency: str
    account_ref: Optional[int] = None


@dataclass
class NetWorthSummary:
    """Net-worth rollup returned to the dashboard widget."""

    snapshot_date: Optional[date]
    total_assets: float = 0.0
    total_liabilities: float = 0.0
    net_worth: float = 0.0
    bank_total: float = 0.0
    investment_total: float = 0.0
    liability_total: float = 0.0
    accounts: List[AccountBalance] = field(default_factory=list)
    currency: str = "USD"
    unconverted_currencies: List[str] = field(default_factory=list)


@dataclass
class SnapshotResult:
    """Outcome of a capture_snapshot run."""

    snapshot_date: date
    rows_written: int
    summary: NetWorthSummary


@dataclass
class HistoryPoint:
    """One month-end data point for the history chart."""

    snapshot_date: date
    total_assets: float
    total_liabilities: float
    net_worth: float
    # An account was left out for lack of an exchange rate
    incomplete: bool = False


# ---------------------------------------------------------------------------
# Snapshot capture
# ---------------------------------------------------------------------------


def capture_snapshot(
    db: Session, *, user_id: Optional[int] = None
) -> SnapshotResult:
    """Compute current balances and persist them as a new snapshot run."""
    today = date.today()
    balances = _collect_current_balances(db)

    # Replace any rows already written today so the manual button is
    # idempotent within a single day.
    db.query(NetWorthSnapshot).filter(
        NetWorthSnapshot.snapshot_date == today
    ).delete(synchronize_session=False)

    for bal in balances:
        db.add(
            NetWorthSnapshot(
                snapshot_date=today,
                account_kind=bal.account_kind,
                account_ref=bal.account_ref,
                label=bal.label,
                balance=bal.balance,
                currency=bal.currency,
            )
        )

    db.commit()
    summary = _summarize(db, today, balances)
    return SnapshotResult(
        snapshot_date=today, rows_written=len(balances), summary=summary
    )


def capture_snapshot_after_statement_import(
    db: Session, *, user_id: Optional[int] = None
) -> Optional[SnapshotResult]:
    """Auto-trigger entry point for the bank-statement import flow.

    Swallows exceptions so detection failures never break ingestion.
    """
    try:
        return capture_snapshot(db, user_id=user_id)
    except Exception:  # noqa: BLE001
        logger.exception("Net-worth auto-snapshot failed after statement import")
        return None


# ---------------------------------------------------------------------------
# Read-side helpers
# ---------------------------------------------------------------------------


def build_summary(db: Session) -> NetWorthSummary:
    """Return the most recent snapshot as a summary. Returns an empty
    summary if no snapshot has been captured yet."""
    latest_date = (
        db.query(NetWorthSnapshot.snapshot_date)
        .order_by(desc(NetWorthSnapshot.snapshot_date))
        .limit(1)
        .scalar()
    )
    if latest_date is None:
        return NetWorthSummary(snapshot_date=None, currency=base_currency())

    rows = (
        db.query(NetWorthSnapshot)
        .filter(NetWorthSnapshot.snapshot_date == latest_date)
        .all()
    )
    balances = [
        AccountBalance(
            account_kind=r.account_kind,
            label=r.label,
            balance=float(r.balance or 0.0),
            currency=r.currency or "USD",
            account_ref=r.account_ref,
        )
        for r in rows
    ]
    return _summarize(db, latest_date, balances)


def history_by_month(db: Session, *, months: int = 12) -> List[HistoryPoint]:
    """Return the last snapshot of each month, newest last, for at most the
    ``months`` most recent months that have one."""
    rows = (
        db.query(NetWorthSnapshot)
        .order_by(NetWorthSnapshot.snapshot_date.asc())
        .all()
    )
    by_date: dict[date, list[NetWorthSnapshot]] = {}
    for r in rows:
        by_date.setdefault(r.snapshot_date, []).append(r)
    month_ends = {(d.year, d.month): d for d in sorted(by_date)}
    snap_dates = sorted(month_ends.values())
    if months > 0:
        snap_dates = snap_dates[-months:]

    base = base_currency()
    points: List[HistoryPoint] = []
    for snap_date in snap_dates:
        balances = [
            AccountBalance(
                account_kind=r.account_kind,
                label=r.label,
                balance=float(r.balance or 0.0),
                currency=r.currency or base,
            )
            for r in by_date[snap_date]
        ]
        summary = _summarize(db, snap_date, balances, base=base)
        points.append(
            HistoryPoint(
                snapshot_date=snap_date,
                total_assets=summary.total_assets,
                total_liabilities=summary.total_liabilities,
                net_worth=summary.net_worth,
                incomplete=bool(summary.unconverted_currencies),
            )
        )
    return points


# ---------------------------------------------------------------------------
# Internal balance collection
# ---------------------------------------------------------------------------


def _collect_current_balances(db: Session) -> List[AccountBalance]:
    out: List[AccountBalance] = []
    out.extend(_bank_balances(db))
    out.extend(_investment_balances(db))
    out.extend(_liability_balances(db))
    return out


def base_currency() -> str:
    """The current organization's currency."""
    tenant_id = get_tenant_context()
    if not tenant_id:
        return "USD"
    master = next(get_master_db())
    try:
        tenant = master.query(Tenant).filter(Tenant.id == tenant_id).first()
        return (tenant.default_currency if tenant else None) or "USD"
    finally:
        master.close()


def _bank_balances(db: Session) -> List[AccountBalance]:
    """Latest non-null balance per bank and card type.

    Why bank_name and not statement_id: BankStatement is one upload, but a
    user has many statements from the same physical account over time. The
    bank_name string is the closest stable handle we have for "an account".
    Statements carry no currency, so balances are in the organization's.
    """
    rows = (
        db.query(
            BankStatement.bank_name,
            BankStatement.card_type,
            BankStatementTransaction.balance,
        )
        .join(
            BankStatementTransaction,
            BankStatementTransaction.statement_id == BankStatement.id,
        )
        .filter(
            BankStatement.is_deleted.is_(False),
            # Excludes merged originals, which the merged statement repeats
            BankStatement.status.in_(BANK_STATEMENT_READY_STATUSES),
            BankStatementTransaction.balance.isnot(None),
        )
        .order_by(
            BankStatementTransaction.date.desc(),
            BankStatement.id.desc(),
            BankStatementTransaction.id.desc(),
        )
        .all()
    )

    latest: dict[tuple[str, bool], float] = {}
    for bank_name, card_type, balance in rows:
        name = (bank_name or "Unknown Bank").strip() or "Unknown Bank"
        latest.setdefault((name, card_type == "credit"), float(balance or 0.0))

    currency = base_currency()
    return [
        AccountBalance(
            account_kind=(
                AccountKind.LIABILITY if is_card else AccountKind.BANK
            ).value,
            label=f"{name} (credit card)" if is_card else name,
            balance=round(bal, 2),
            currency=currency,
        )
        for (name, is_card), bal in latest.items()
    ]


def _investment_balances(db: Session) -> List[AccountBalance]:
    """Sum InvestmentHolding.current_value per non-archived portfolio.

    Returns empty list if the investments plugin is not installed.
    """
    try:
        from plugins.investments.models import InvestmentPortfolio
    except ImportError:
        return []

    portfolios = (
        db.query(InvestmentPortfolio)
        .filter(InvestmentPortfolio.is_archived.is_(False))
        .all()
    )
    out: List[AccountBalance] = []
    for portfolio in portfolios:
        total = 0.0
        for holding in portfolio.holdings:
            try:
                total += float(holding.current_value)
            except (TypeError, ValueError):
                continue
        out.append(
            AccountBalance(
                account_kind=AccountKind.INVESTMENT.value,
                label=str(portfolio.name) if portfolio.name else f"Portfolio {portfolio.id}",
                balance=round(total, 2),
                currency=portfolio.currency or "USD",
                account_ref=portfolio.id,
            )
        )
    return out


def _liability_balances(db: Session) -> List[AccountBalance]:
    rows = db.query(FinancialLiability).all()
    return [
        AccountBalance(
            account_kind=AccountKind.LIABILITY.value,
            label=row.name,
            balance=round(float(row.balance or 0.0), 2),
            currency=row.currency or "USD",
            account_ref=row.id,
        )
        for row in rows
    ]


def _summarize(
    db: Session,
    snap_date: date,
    balances: List[AccountBalance],
    *,
    base: Optional[str] = None,
) -> NetWorthSummary:
    base = base or base_currency()
    currencies = CurrencyService(db)
    rates: dict[str, Optional[float]] = {}
    totals = {kind.value: 0.0 for kind in AccountKind}
    for b in balances:
        if b.currency not in rates:
            rates[b.currency] = currencies.get_exchange_rate(b.currency, base, snap_date)
        rate = rates[b.currency]
        if rate is not None:
            totals[b.account_kind] += b.balance * rate

    bank_total = totals[AccountKind.BANK.value]
    investment_total = totals[AccountKind.INVESTMENT.value]
    liability_total = totals[AccountKind.LIABILITY.value]
    total_assets = bank_total + investment_total
    return NetWorthSummary(
        snapshot_date=snap_date,
        total_assets=round(total_assets, 2),
        total_liabilities=round(liability_total, 2),
        net_worth=round(total_assets - liability_total, 2),
        bank_total=round(bank_total, 2),
        investment_total=round(investment_total, 2),
        liability_total=round(liability_total, 2),
        accounts=balances,
        currency=base,
        unconverted_currencies=sorted(c for c, r in rates.items() if r is None),
    )


__all__ = [
    "AccountBalance",
    "HistoryPoint",
    "NetWorthSummary",
    "SnapshotResult",
    "build_summary",
    "capture_snapshot",
    "capture_snapshot_after_statement_import",
    "history_by_month",
]
