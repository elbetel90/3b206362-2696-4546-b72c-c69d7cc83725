"""Conversions between policy dollars and the world's integer cents."""

from decimal import Decimal

from returns.money import money


def to_cents(value):
    amount = money(value)
    return int(amount * 100)


def from_cents(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("world money amounts must be integer cents")
    return money(Decimal(value) / Decimal(100))
