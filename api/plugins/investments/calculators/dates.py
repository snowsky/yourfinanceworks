"""Calendar arithmetic used by the investment reports."""
import calendar
from datetime import date


def months_before(day: date, months: int) -> date:
    """The same day of the month ``months`` earlier.

    When that month is shorter, its last day is used (31 March minus one month is
    28 or 29 February; 29 February minus twelve months is 28 February).
    """
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))
