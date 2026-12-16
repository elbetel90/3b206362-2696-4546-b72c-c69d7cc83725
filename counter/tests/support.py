"""Shared fakes for the ticket service. They do not open a socket."""

from counter.kinds import route
from counter.world import ToolError


# The Halden world's operations and the arguments each one requires, as the
# real tools/list (Halden run, 16 Dec) lists them. A call to any other name, or without one of these
# arguments, is a mistake the real world refuses.
OPERATIONS = {
    "helpdesk_get_ticket": ("ticket_id",),
    "helpdesk_reply": ("text", "ticket_id", "idempotency_key"),
    "helpdesk_note": ("text", "ticket_id", "idempotency_key"),
    "helpdesk_set_status": ("status", "ticket_id", "idempotency_key"),
    "helpdesk_customer_returns": ("days", "customer"),
    "payments_get_order": ("order_id",),
    "payments_find_orders": ("query",),
    "payments_refund": ("amount", "reason", "line_id", "order_id", "idempotency_key"),
    "payments_credit": ("amount", "reason", "line_id", "customer", "order_id", "idempotency_key"),
    "payments_exchange": ("sku", "line_id", "order_id", "idempotency_key"),
    "payments_replacement": ("line_id", "order_id", "idempotency_key"),
    "payments_label": ("free", "line_id", "order_id", "idempotency_key"),
    "teamchat_post": ("text", "channel", "idempotency_key"),
    "teamchat_get_approval": ("approval_id",),
    "teamchat_request_approval": ("amount", "reason", "channel", "subject", "idempotency_key"),
    "policy_list": (),
    "policy_read": ("page_id",),
}


def envelope(data, tool="", status="ok"):
    """Every result the real world returns to the app (Halden run 3, 16 Dec): an
    envelope around a call record around the result.

    {"ok": true, "error": null, "grade": null,
     "data": {"status": "ok", "replayed": false, "tool": <name>, "response": <result>}}
    """
    return {"ok": True, "error": None, "grade": None,
            "data": {"status": status, "replayed": False, "tool": tool, "response": data}}


def refused(code, tool=""):
    """A refusal as the real world sends it: the envelope still says ok true; only
    data.status "error" and response.error say the call did nothing."""
    return envelope({"error": code}, tool, status="error")


def outage(tool=""):
    """A help-desk 503, in the same form as every other failure."""
    return envelope({"error": "service_unavailable"}, tool, status="error")


def _wrapped(value, tool=""):
    if isinstance(value, dict) and "ok" in value and set(value) <= {"ok", "data", "error", "grade"} \
            and ("data" in value or "error" in value):
        return value
    return envelope(value, tool)


def check_call(name, arguments):
    """Fail the test on a call the Halden world would refuse."""
    if name not in OPERATIONS:
        raise AssertionError("the world has no operation named %s" % name)
    missing = [field for field in OPERATIONS[name] if arguments.get(field) in (None, "")]
    if missing:
        raise AssertionError("%s is missing %s" % (name, ", ".join(missing)))
    extra = [field for field in arguments if field not in OPERATIONS[name]]
    if extra:
        raise AssertionError("%s does not take %s" % (name, ", ".join(extra)))


class Desk(object):
    """Records every tool call and answers from the fixture it was given."""

    def __init__(self, ticket=None, order=None, returns=0, replacement=None):
        self.ticket = ticket or {"ticket_id": "T", "text": "", "ticket": {"text": ""}}
        self.order = order
        self.returns = returns
        self.replacement = replacement or {"ok": True}
        self.calls = []

    def call(self, name, arguments):
        """Answers in the real world's envelope, so the app must read "data"."""
        check_call(name, arguments)
        self.calls.append((name, dict(arguments)))
        return _wrapped(self._answer(name), name)

    def _answer(self, name):
        if name == "helpdesk_get_ticket":
            return self.ticket
        if name == "payments_get_order":
            return self.order
        if name == "payments_find_orders":
            return {"order_ids": []}
        if name == "helpdesk_customer_returns":
            return {"count": self.returns}
        if name == "payments_replacement":
            return self.replacement
        if name == "teamchat_request_approval":
            return {"approval_id": "ap-1"}
        return {"ok": True}

    def named(self, name):
        return [args for tool, args in self.calls if tool == name]


class StatusWorld(object):
    def __init__(self, statuses, body=None):
        self.statuses = list(statuses)
        self.body = body if body is not None else {"ok": True}
        self.calls = []

    def call(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        status = self.statuses.pop(0) if self.statuses else 200
        if status >= 400:
            raise ToolError(status, "unavailable" if status == 503 else "refused")
        return _wrapped(self.body)


def order(paid, **overrides):
    """One order as the real payments_get_order prints it (Halden run, 16 Dec):
    {"order": {"id", ..., "lines": {"L1": {...}, "SHIP": {...}}}}, money in cents."""
    line_id = overrides.get("line_id", "L1")
    line = {
        "line_id": line_id,
        "name": overrides.get("name", "Item"),
        "sku": overrides.get("sku", "item"),
        "qty": 1,
        "paid": paid,
        "list_price": overrides.get("list_price", paid),
        "parts": overrides.get("parts") or overrides.get("kit_parts") or [],
        "final_sale": overrides.get("final_sale", False),
        "refunded": overrides.get("refunded", 0),
        "credited": overrides.get("credited", 0),
        "remaining": overrides.get("remaining", paid),
    }
    if overrides.get("kit_price") is not None:
        line["kit_price"] = overrides["kit_price"]
    lines = {line_id: line}
    if overrides.get("shipping"):
        fee = overrides["shipping"]
        lines["SHIP"] = {
            "line_id": "SHIP", "name": "Shipping", "sku": "shipping", "qty": 1, "paid": fee,
            "list_price": fee, "parts": [], "final_sale": False, "refunded": 0, "credited": 0,
            "remaining": fee,
        }
    return {"order": {
        "id": overrides.get("order_id", "o1"),
        "customer": overrides.get("customer", "cust-1"),
        "email": overrides.get("email", "buyer@example.com"),
        "gift": overrides.get("gift", False),
        "delivered_on": overrides.get("delivered_on", "2026-12-01"),
        "dispute_open": overrides.get("dispute_open", False),
        "lines": lines,
    }}


def ticket(text, ticket_id="T1", order_id="", customer="", email=""):
    """One ticket as the real helpdesk_get_ticket prints it."""
    return {
        "merged_into": "",
        "notes": 0,
        "replies": 0,
        "text": text,
        "ticket_id": ticket_id,
        "ticket": {
            "id": ticket_id, "channel": "email", "created_at": "2026-12-14T08:00:00-05:00",
            "customer": customer, "email": email, "order_id": order_id, "status": "open", "text": text,
        },
    }


def run(app, kind, payload, virtual_now="2026-12-14", request_id="r1"):
    return route(app, {
        "kind": kind,
        "payload": payload,
        "virtual_now": virtual_now,
        "request_id": request_id,
    })


def money_names(desk):
    tools = (
        "payments_refund",
        "payments_credit",
        "payments_exchange",
        "payments_replacement",
        "payments_label",
    )
    return [name for name, _args in desk.calls if name in tools]
