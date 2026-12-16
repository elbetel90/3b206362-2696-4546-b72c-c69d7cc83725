"""Exact inbound event routing; unknown prefixes never trigger side effects."""


def route(app, delivery):
    if not isinstance(delivery, dict):
        return {"status": "rejected", "summary": "invalid delivery"}
    kind = delivery.get("kind")
    payload = delivery.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    if kind == "webhook":
        event_type = payload.get("type")
        event_data = payload.get("data")
        if event_type == "approval.decided":
            return app.handle_approval(event_data if isinstance(event_data, dict) else {})
        if event_type == "refund.settled":
            event_id = (event_data or {}).get("event_id") if isinstance(event_data, dict) else None
            app.store.mark_event(event_id)
            return {"status": "handled", "summary": "refund settlement recorded"}
        return {"status": "rejected", "summary": "unknown webhook"}
    if kind == "approval.decided":
        return app.handle_approval(payload)
    if kind == "ticket.created" or kind == "ticket.updated":
        return app.handle_ticket(payload, delivery.get("virtual_now", ""))
    handler = getattr(app, "kinds", {}).get(kind) if isinstance(kind, str) else None
    if handler is not None:
        return handler(app, payload)
    return {"status": "rejected", "summary": "unknown kind"}
