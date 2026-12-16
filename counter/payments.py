"""Idempotent, integer-cent payment effects through the test world only."""

from .cents import to_cents
from .world import unwrap


def refund(store, world, ticket_id, line_id, amount, context):
    return _effect(store, world, ticket_id, line_id, "refund", amount, context,
                   "payments_refund")


def credit(store, world, ticket_id, line_id, amount, context):
    return _effect(store, world, ticket_id, line_id, "credit", amount, context,
                   "payments_credit")


def label(store, world, ticket_id, line_id, context, free=False):
    key = _key(ticket_id, line_id, "label")
    return _run_effect(store, world, key, None, "label", "payments_label", {
        "free": bool(free), "line_id": line_id, "order_id": context["order_id"],
        "idempotency_key": key,
    })


def replacement(store, world, ticket_id, line_id, context):
    key = _key(ticket_id, line_id, "replacement")
    return _run_effect(store, world, key, None, "replacement", "payments_replacement", {
        "line_id": line_id, "order_id": context["order_id"], "idempotency_key": key,
    })


def exchange(store, world, ticket_id, line_id, sku, context):
    key = _key(ticket_id, line_id, "exchange")
    return _run_effect(store, world, key, None, "exchange", "payments_exchange", {
        "sku": sku, "line_id": line_id, "order_id": context["order_id"],
        "idempotency_key": key,
    })


def refused(result):
    if not isinstance(result, dict):
        return False
    return bool(result.get("refused") or result.get("error") or result.get("out_of_stock"))


def _effect(store, world, ticket_id, line_id, action, amount, context, operation):
    amount_cents = to_cents(amount)
    if amount_cents <= 0:
        return {"refused": True, "error": "nonpositive_amount"}
    key = _key(ticket_id, line_id, action)
    arguments = {
        "amount": amount_cents,
        "reason": context.get("reason", "Return under " + action),
        "line_id": line_id,
        "order_id": context["order_id"],
        "idempotency_key": key,
    }
    if action == "credit":
        arguments["customer"] = context["customer"]
    return _run_effect(store, world, key, amount_cents, action, operation, arguments)


def _run_effect(store, world, key, amount, action, operation, arguments):
    saved = store.effect(key)
    if saved is not None:
        return saved["result"]
    try:
        result = unwrap(world.call(operation, dict(arguments)))
    except Exception:
        # A transport timeout may have happened after the world committed. Keep
        # the stable key; let the caller defer rather than invent success.
        raise
    store.add_effect(key, amount, action, result)
    return result


def _key(ticket_id, line_id, action):
    return "%s:%s:%s" % (ticket_id, line_id, action)
