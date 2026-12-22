"""Keep exported CSV cells from being run as formulas by a spreadsheet."""
from typing import Any, List

_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe_row(row: List[Any]) -> List[Any]:
    """Prefix text a spreadsheet would evaluate with a quote; numbers stay as they are."""
    return [_safe_cell(value) for value in row]


def _safe_cell(value: Any) -> Any:
    if not isinstance(value, str) or not value.startswith(_FORMULA_STARTS):
        return value
    try:
        float(value)  # a negative figure is data, not a formula
        return value
    except ValueError:
        return "'" + value
