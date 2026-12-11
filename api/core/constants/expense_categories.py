"""Expense categories offered in the UI (ui/src/constants/expenses.ts).

AI extraction prompts list exactly these, and AI-extracted categories are
normalised to one of them: a free-text value like "Restaurant" or "Office
supplies" otherwise shows up as an unknown option in the expense form.
"""
from typing import Any, Optional

EXPENSE_CATEGORIES = ("General", "Travel", "Meals", "Transportation", "Software", "Supplies")
DEFAULT_EXPENSE_CATEGORY = "General"

# Lower-case words/phrases that map to a category when the model answers
# with something close but not exact. Checked in order; first hit wins.
_SYNONYMS = (
    ("Meals", ("meal", "food", "restaurant", "dining", "coffee", "cafe", "café", "lunch", "dinner",
               "breakfast", "groceries", "grocery", "beverage")),
    ("Transportation", ("transport", "fuel", "gas station", "gasoline", "parking", "taxi", "rideshare",
                        "uber", "lyft", "transit", "toll", "car rental", "mileage")),
    ("Travel", ("travel", "hotel", "lodging", "accommodation", "airfare", "flight", "airline")),
    ("Software", ("software", "saas", "subscription", "cloud", "hosting", "license")),
    ("Supplies", ("supplies", "supply", "office", "stationery", "equipment", "hardware")),
)


def normalize_expense_category(value: Any) -> Optional[str]:
    """Map a model-supplied category to one of EXPENSE_CATEGORIES.

    Returns None for empty input so callers can keep an existing value.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    lowered = text.casefold()
    for category in EXPENSE_CATEGORIES:
        if lowered == category.casefold():
            return category
    for category, words in _SYNONYMS:
        if any(word in lowered for word in words):
            return category
    return DEFAULT_EXPENSE_CATEGORY
