"""Serializable result from the pure return-policy decision."""

from decimal import Decimal

from .money import money


class Decision(object):
    def __init__(self, kind, clauses=(), amount=None, needs_approval=False,
                 policy_version="1", fallback_amount=None, free_label=False,
                 exchange=False, exchange_amount=None, reason=None, **extra):
        self.kind = str(kind)
        self.clauses = tuple(clauses or ())
        self.amount = None if amount is None else money(amount)
        if self.amount is not None and self.kind in ("hand_to_person", "ask_identifier"):
            raise ValueError("this decision kind cannot carry an amount")
        self.needs_approval = bool(needs_approval)
        self.policy_version = str(policy_version)
        self.fallback_amount = None if fallback_amount is None else money(fallback_amount)
        self.free_label = bool(free_label)
        self.exchange = bool(exchange)
        self.exchange_amount = None if exchange_amount is None else money(exchange_amount)
        self.reason = reason
        self.extra = dict(extra)

    def to_dict(self):
        result = {"kind": self.kind, "clauses": list(self.clauses),
                  "needs_approval": self.needs_approval,
                  "policy_version": self.policy_version}
        if self.amount is not None:
            result["amount"] = format(self.amount, ".2f")
        if self.fallback_amount is not None:
            result["fallback_amount"] = format(self.fallback_amount, ".2f")
        if self.exchange_amount is not None:
            result["exchange_amount"] = format(self.exchange_amount, ".2f")
        if self.free_label:
            result["free_label"] = True
        if self.exchange:
            result["exchange"] = True
        if self.reason is not None:
            result["reason"] = self.reason
        result.update(self.extra)
        return result

    def __repr__(self):
        return "Decision(%r, %r, amount=%r)" % (self.kind, self.clauses, self.amount)
