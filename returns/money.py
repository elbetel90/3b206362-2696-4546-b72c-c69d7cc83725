"""Exact decimal money and virtual-calendar helpers for the return policy."""

import datetime
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def money(value):
    """Convert an exact value to cents precision; floats are deliberately rejected."""
    if isinstance(value, float):
        raise TypeError("binary floats are not valid money values")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, str):
        amount = Decimal(value.strip())
    else:
        raise TypeError("money must be a Decimal, integer, or string")
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def days_since(delivered_on, virtual_now):
    """Calendar-day difference; the caller supplies the virtual date."""
    start = _date(delivered_on)
    end = _date(virtual_now)
    return (end - start).days


def _date(value):
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if not isinstance(value, str):
        raise TypeError("date must be an ISO date or date object")
    return datetime.date.fromisoformat(value[:10])


def anniversary(delivered_on):
    """Return the inclusive one-year anniversary (Feb 29 defaults to Feb 28)."""
    day = _date(delivered_on)
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return day.replace(year=day.year + 1, day=28)


def format_money(value):
    return format(money(value), ".2f")
