"""Approval requests and reads for the configured team-chat operation."""

from .cents import to_cents
from .world import unwrap

CHANNEL = "refund-approvals"


def request_approval(store, world, ticket_id, line_id, amount, reason, policy_version, context):
    key = "%s:%s:approval" % (ticket_id, line_id)
    existing = store.approval_by_key(key)
    if existing:
        return existing
    amount_cents = to_cents(amount)
    subject = "ticket %s" % ticket_id
    response = unwrap(world.call("teamchat_request_approval", {
        "amount": amount_cents,
        "channel": CHANNEL,
        "idempotency_key": key,
        "reason": str(reason),
        "subject": subject,
    }))
    approval_id = _approval_id(response)
    if not approval_id:
        return {"error": "approval_id_missing", "response": response}
    return store.add_approval(
        approval_id, key, ticket_id, line_id, amount_cents,
        context.get("kind", "refund"), policy_version, context,
    )


def get_approval(world, approval_id):
    return unwrap(world.call("teamchat_get_approval", {"approval_id": approval_id}))


def _approval_id(value):
    if not isinstance(value, dict):
        return None
    for key in ("approval_id", "id"):
        found = value.get(key)
        if found:
            return str(found)
    nested = value.get("approval")
    if isinstance(nested, dict):
        return _approval_id(nested)
    return None
