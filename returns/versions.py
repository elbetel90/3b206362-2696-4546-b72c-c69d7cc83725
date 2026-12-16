"""Immutable policy-version bindings used by both new tickets and approvals."""

from copy import deepcopy

_POLICIES = {
    "1": {
        "refund_days": 30,
        "late_days": 60,
        "approval_limit": "250.00",
        "holiday_start": None,
        "holiday_end": None,
        "late_credit_bonus": "1.00",
        "version": "1",
    },
    "holiday": {
        "refund_days": 30,
        "late_days": 60,
        "approval_limit": "150.00",
        "holiday_start": "11-15",
        "holiday_end": "12-31",
        "holiday_refund_days": 45,
        "late_credit_bonus": "1.10",
        "version": "holiday",
    },
}


def bind(version="1"):
    key = str(version or "1")
    if key not in _POLICIES:
        raise ValueError("unknown policy version: %s" % key)
    return deepcopy(_POLICIES[key])
