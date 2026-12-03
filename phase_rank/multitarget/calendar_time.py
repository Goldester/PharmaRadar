"""Calendar horizons shared by registry and FDA feasibility checks."""
import calendar
from datetime import date


def horizon_end(d, months):
    year, month = divmod(d.year * 12 + d.month - 1 + months, 12)
    return date(year, month + 1, min(d.day, calendar.monthrange(year, month + 1)[1]))
