"""Editing an expense keeps its totals right and only needs stock for what it adds."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.routers.expenses._integrity import require_stock_for_consumption, settle_expense_totals


def _saved(amount, tax=None, total=None, rate=None):
    return SimpleNamespace(amount=amount, tax_amount=tax, total_amount=total, tax_rate=rate)


@pytest.mark.parametrize("saved, sent, tax, total", [
    # the reported case: old tax and total resent with a new amount
    (_saved(100, 10, 110, 10), {"amount": 250, "tax_amount": 10, "total_amount": 110, "tax_rate": 10}, 25, 275),
    (_saved(100, None, 100), {"amount": 250}, None, 250),
    (_saved(100, 13, 113), {"amount": 200}, 13, 213),
    (_saved(100, 10, 110, 10), {"tax_rate": 20}, 20, 120),
    # scanned receipt: the amount already includes the tax
    (_saved(113, 13, 113), {"amount": 120}, 13, 120),
    (_saved(110, 10, 110, 10), {"amount": 220}, 20, 220),
    # values the caller really changed win
    (_saved(100, 10, 110, 10), {"amount": 200, "tax_amount": 5}, 5, 205),
    (_saved(100, 10, 110, 10), {"amount": 200, "total_amount": 230}, 20, 230),
    # nothing about money changed: a tip in the total survives
    (_saved(100, 10, 125, 10), {"vendor": "x"}, 10, 125),
    (_saved(100, 10, 125, 10), {"amount": 100, "tax_amount": 10, "total_amount": 125}, 10, 125),
    # clearing the total asks for a fresh one
    (_saved(250, 10, 110, 10), {"tax_amount": None, "total_amount": None}, 25, 275),
])
def test_totals_follow_the_amount(saved, sent, tax, total):
    settle_expense_totals(saved, sent)
    assert (sent["tax_amount"], sent["total_amount"]) == (tax, total)


def _check(stock, recorded, wanted):
    service = SimpleNamespace(get_item=lambda i: SimpleNamespace(name="Paper", track_stock=True, current_stock=stock))
    require_stock_for_consumption(
        [{"item_id": 1, "quantity": q} for q in wanted], service,
        [SimpleNamespace(item_id=1, quantity=q) for q in recorded],
    )


@pytest.mark.parametrize("stock, recorded, wanted", [
    (2, [-8], [8]), (2, [-8], [10]), (0, [-8], [3]), (10, [], [10]), (-3, [-8], [6]),
])
def test_own_stock_counts_as_available(stock, recorded, wanted):
    _check(stock, recorded, wanted)


@pytest.mark.parametrize("stock, recorded, wanted", [
    (2, [-8], [11]), (10, [], [6, 6]), (10, [10], [1]),
])
def test_consuming_more_than_available_is_refused(stock, recorded, wanted):
    with pytest.raises(HTTPException) as exc:
        _check(stock, recorded, wanted)
    assert exc.value.status_code == 400
