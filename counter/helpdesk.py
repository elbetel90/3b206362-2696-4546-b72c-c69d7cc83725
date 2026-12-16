"""Help-desk adapters with bounded, same-key retries on service outages."""

import time

from .world import ToolError, unwrap

STATUSES = {"open", "waiting_on_customer", "with_person", "solved"}
MAX_ATTEMPTS = 3


class DeadlineError(Exception):
    pass


def get_ticket(world, ticket_id, deadline=None, clock=None):
    return _call(world, "helpdesk_get_ticket", {"ticket_id": ticket_id}, deadline, clock)


def reply(world, ticket_id, line_id, text, deadline=None, clock=None):
    args = {"text": text, "ticket_id": ticket_id,
            "idempotency_key": _key(ticket_id, line_id, "reply")}
    return _call(world, "helpdesk_reply", args, deadline, clock)


def note(world, ticket_id, line_id, text, deadline=None, clock=None):
    args = {"text": text, "ticket_id": ticket_id,
            "idempotency_key": _key(ticket_id, line_id, "note")}
    return _call(world, "helpdesk_note", args, deadline, clock)


def set_status(world, ticket_id, line_id, status, deadline=None, clock=None):
    if status not in STATUSES:
        raise ValueError("invalid help-desk status: %s" % status)
    args = {"status": status, "ticket_id": ticket_id,
            "idempotency_key": _key(ticket_id, line_id, "status")}
    return _call(world, "helpdesk_set_status", args, deadline, clock)


def customer_returns(world, customer, days=90, deadline=None, clock=None):
    return _call(world, "helpdesk_customer_returns", {"customer": customer, "days": int(days)}, deadline, clock)


def _call(world, name, arguments, deadline=None, clock=None):
    clock = clock or time.monotonic
    started = clock() if deadline is not None else None
    last_error = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            return unwrap(world.call(name, dict(arguments)))
        except ToolError as exc:
            if exc.status != 503:
                raise
            last_error = exc
            if attempt + 1 >= MAX_ATTEMPTS:
                raise
            if deadline is not None:
                now = clock()
                if now - started >= deadline:
                    raise DeadlineError("help-desk deadline exhausted")
            # A small pause avoids a hot retry loop; tests and deadlines inject a clock.
            time.sleep(0.01)
    raise last_error


def _key(ticket_id, line_id, action):
    return "%s:%s:%s" % (ticket_id, line_id, action)
