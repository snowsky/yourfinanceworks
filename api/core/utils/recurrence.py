"""Next-due-date arithmetic shared by the reminders router and the scheduler."""
from datetime import datetime
from typing import Optional

from dateutil.relativedelta import relativedelta

from core.models.models_per_tenant import RecurrencePattern


def calculate_next_due_date(
    due_date: datetime, pattern: RecurrencePattern, interval: Optional[int]
) -> Optional[datetime]:
    """Return the due date one recurrence after ``due_date``.

    Months and years are calendar-aware: a month-end date moves to the last day
    of a shorter month (Jan 31 -> Feb 28/29), and Feb 29 -> Feb 28 on a
    non-leap year. ``interval`` below 1 is treated as 1.
    """
    if pattern == RecurrencePattern.NONE or pattern is None:
        return None
    step = max(int(interval or 1), 1)

    if pattern == RecurrencePattern.DAILY:
        return due_date + relativedelta(days=step)
    if pattern == RecurrencePattern.WEEKLY:
        return due_date + relativedelta(weeks=step)
    if pattern == RecurrencePattern.MONTHLY:
        return due_date + relativedelta(months=step)
    if pattern == RecurrencePattern.YEARLY:
        return due_date + relativedelta(years=step)
    return None
