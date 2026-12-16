"""Ticket orchestration: identify, classify, decide, then perform one safe effect."""

import re
from decimal import Decimal

from returns.decide import decide
from returns.extract import EXTRACTOR_VERSION, extract
from returns.money import money
from returns.render import SIGNATURE, render

from . import helpdesk, payments, teamchat
from .cents import from_cents, to_cents
from .store import Store
from .world import ToolError, unwrap


class App(object):
    def __init__(self, world, store=None, policy_version="1", kinds=None, decider=None):
        self.world = world
        self.store = store or Store()
        self.policy_version = str(policy_version or "1")
        self.kinds = dict(kinds if kinds is not None else {"schedule.packing_report": handle_schedule})
        self.decider = decider or decide
        self.schedule_hits = []

    def handle_ticket(self, payload, virtual_now=""):
        ticket_id = str(payload.get("ticket_id") or payload.get("id") or "")
        if not ticket_id:
            return _result("rejected", "ticket id missing")
        try:
            loaded = helpdesk.get_ticket(self.world, ticket_id)
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "ticket unavailable")
        if isinstance(loaded, dict) and loaded.get("refused"):
            return _result("rejected", "ticket unavailable")
        if not isinstance(loaded, dict):
            return _result("rejected", "ticket unavailable")
        ticket = loaded.get("ticket") if isinstance(loaded.get("ticket"), dict) else loaded
        merged = loaded.get("merged_into") or ticket.get("merged_into")
        if merged:
            return _result("handled", "merged ticket")
        ticket_id = str(ticket.get("id") or loaded.get("ticket_id") or ticket_id)
        record = self.store.remember_ticket(ticket_id, self.policy_version,
                                            opened_at=str(virtual_now or ""), extractor_version=EXTRACTOR_VERSION)
        if record.get("completed"):
            reply_body = "Under R6, this return has already been processed; no further payment will be made.\n" + SIGNATURE
            return _result("handled", "already processed", reply_body)

        customer = str(ticket.get("customer") or "")
        email = str(ticket.get("email") or "")
        order_id = str(ticket.get("order_id") or payload.get("order_id") or "")
        customer_text = loaded.get("text") or ticket.get("text") or ""
        extracted = extract(customer_text)

        # Injury and legal threats are immediate R11 handoffs, even if R9
        # identification is incomplete.
        if extracted.get("injury_or_safety") or extracted.get("legal_threat"):
            decision = self.decider({"identified": False,
                                     "injury_or_safety": extracted.get("injury_or_safety"),
                                     "legal_threat": extracted.get("legal_threat")}, record["policy_version"])
            return self._handoff(ticket_id, decision, "safety or legal escalation")

        if not order_id:
            if email:
                try:
                    found = unwrap(self.world.call("payments_find_orders", {"query": email}))
                except ToolError as exc:
                    return _result("deferred" if exc.status == 503 else "rejected", "order search unavailable")
                ids = _order_ids(found)
                if len(ids) == 1:
                    order_id = ids[0]
                else:
                    return self._ask_identifier(ticket_id, ambiguous=len(ids) > 1)
            else:
                return self._ask_identifier(ticket_id)

        try:
            raw_order = unwrap(self.world.call("payments_get_order", {"order_id": order_id}))
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "order unavailable")
        if not isinstance(raw_order, dict) or raw_order.get("refused"):
            return self._ask_identifier(ticket_id)
        raw_order = raw_order.get("order", raw_order)
        mapped = map_order(raw_order)
        if not mapped.get("order_id"):
            mapped["order_id"] = order_id

        customer = customer or mapped.get("customer", "")
        if customer:
            try:
                count_result = helpdesk.customer_returns(self.world, customer, 90)
            except ToolError as exc:
                return _result("deferred" if exc.status == 503 else "rejected", "return history unavailable")
            count = _return_count(count_result)
        else:
            count = 0
        if mapped.get("open_dispute") or count > 3:
            decision = self.decider({"identified": True, "open_dispute": mapped.get("open_dispute"),
                                     "returns_in_90_days": count}, record["policy_version"])
            return self._handoff(ticket_id, decision, "R11 escalation")

        lines = _select_lines(mapped.get("lines", []), customer_text, extracted)
        if not lines:
            return self._ask_identifier(ticket_id)
        if len(lines) != 1:
            # Do not guess which line or split a fee when the request is
            # ambiguous; ask for the exact item rather than risk overpaying.
            return self._ask_item(ticket_id)
        line = lines[0]
        facts = _facts(extracted, mapped, line, count, virtual_now, record["policy_version"])
        app = self
        version = record["policy_version"]
        decision = app.decider(facts, version)
        return self._apply_decision(ticket_id, mapped, line, facts, decision, version)

    def _ask_identifier(self, ticket_id, ambiguous=False):
        decision = type("IdentifierDecision", (), {"kind": "ask_identifier", "clauses": ("R9",)})()
        reply_body = render(decision)
        try:
            helpdesk.reply(self.world, ticket_id, "identifier", reply_body)
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "identifier request failed")
        self.store.update_ticket(ticket_id, stage="waiting_identifier")
        return _result("handled", "ask_identifier", reply_body)

    def _ask_item(self, ticket_id):
        reply_body = "Under R9, please tell us which item or kit part you are returning.\n" + SIGNATURE
        try:
            helpdesk.reply(self.world, ticket_id, "item-identifier", reply_body)
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "item clarification failed")
        return _result("handled", "ask_item", reply_body)

    def _handoff(self, ticket_id, decision, summary):
        reply_body = render(decision)
        try:
            helpdesk.reply(self.world, ticket_id, "handoff", reply_body)
            helpdesk.set_status(self.world, ticket_id, "handoff", "with_person")
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "handoff failed")
        self.store.update_ticket(ticket_id, stage="with_person", completed=True)
        return _result("handled", summary, reply_body)

    def _apply_decision(self, ticket_id, order, line, facts, decision, policy_version):
        action_context = {
            "ticket_id": ticket_id,
            "order_id": order["order_id"],
            "customer": order.get("customer", ""),
            "reason": ", ".join(decision.clauses),
            "kind": "credit" if decision.kind == "credit" else "refund",
            "line_id": line["line_id"],
            "line": line,
            "shipping_line": order.get("shipping_line"),
            "facts": facts,
            "policy_version": policy_version,
            "amount": None if decision.amount is None else format(decision.amount, ".2f"),
            "clauses": list(decision.clauses),
            "reply": render(decision),
        }
        if decision.kind == "hand_to_person":
            return self._handoff(ticket_id, decision, "R11 handoff")
        if decision.kind == "ask_identifier":
            return self._ask_identifier(ticket_id)
        if decision.needs_approval and decision.kind in ("refund", "credit"):
            approval = teamchat.request_approval(
                self.store, self.world, ticket_id, line["line_id"], decision.amount,
                action_context["reply"], policy_version, action_context)
            if approval.get("error"):
                return self._handoff(ticket_id, _decision("hand_to_person", ["R10"]), "approval request failed")
            note_text = "Approval %s requested for %s cents under policy %s." % (
                approval["approval_id"], to_cents(decision.amount), policy_version)
            try:
                helpdesk.note(self.world, ticket_id, "approval", note_text)
                pending_text = _approval_reply(decision)
                helpdesk.reply(self.world, ticket_id, "approval-pending", pending_text)
            except ToolError as exc:
                return _result("deferred" if exc.status == 503 else "rejected", "approval pending")
            self.store.update_ticket(ticket_id, stage="approval_pending", approval_id=approval["approval_id"])
            return _result("deferred", "approval requested", pending_text)
        if decision.kind == "replacement":
            return self._replacement(ticket_id, order, line, facts, decision, action_context)
        if decision.kind in ("refund", "credit"):
            return self._pay(ticket_id, order, line, facts, decision, action_context)

        reply_body = render(decision)
        try:
            helpdesk.reply(self.world, ticket_id, "decision", reply_body)
            status = "waiting_on_customer" if decision.kind == "credit_offer" else "solved"
            helpdesk.set_status(self.world, ticket_id, "decision", status)
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "reply failed")
        if decision.kind != "credit_offer":
            self.store.update_ticket(ticket_id, stage="solved", completed=True)
        return _result("handled", decision.kind, reply_body)

    def _replacement(self, ticket_id, order, line, facts, decision, context):
        result = payments.replacement(self.store, self.world, ticket_id, line["line_id"], context)
        if payments.refused(result):
            if result.get("error") not in ("out_of_stock",) and not result.get("out_of_stock"):
                return self._payment_failure(ticket_id, context, "replacement")
            fallback_facts = dict(facts)
            fallback_facts["replacement_out_of_stock"] = True
            fallback = self.decider(fallback_facts, context["policy_version"])
            if fallback.kind not in ("refund", "credit"):
                return self._payment_failure(ticket_id, context, "replacement")
            context["reason"] = ", ".join(fallback.clauses)
            context["kind"] = fallback.kind
            context["amount"] = format(fallback.amount, ".2f")
            context["clauses"] = list(fallback.clauses)
            context["reply"] = render(fallback)
            return self._pay(ticket_id, order, line, fallback_facts, fallback, context)
        label_result = payments.label(self.store, self.world, ticket_id, line["line_id"], context, free=True)
        if payments.refused(label_result):
            return self._payment_failure(ticket_id, context, "label")
        self.store.set_pending_amount(ticket_id, line["line_id"], decision.fallback_amount)
        reply_body = render(decision)
        try:
            helpdesk.reply(self.world, ticket_id, "replacement", reply_body)
            helpdesk.set_status(self.world, ticket_id, "replacement", "solved")
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "replacement sent")
        self.store.update_ticket(ticket_id, stage="solved", completed=True)
        return _result("handled", "replacement", reply_body)

    def _pay(self, ticket_id, order, line, facts, decision, context):
        amount = money(decision.amount)
        error_case = "R3" in decision.clauses and "R5" in decision.clauses
        if error_case and order.get("shipping_line"):
            item_amount = min(amount, money(line.get("remaining", line["paid"])))
            ship_amount = min(max(money(amount - item_amount), money("0.00")),
                              money(order["shipping_line"].get("remaining", order["shipping_line"]["paid"])))
        else:
            item_amount = min(amount, money(line.get("remaining", line["paid"])))
            ship_amount = money("0.00")
        if item_amount <= 0 and ship_amount <= 0:
            return self._payment_failure(ticket_id, context, "no remaining amount")
        if context.get("kind") == "credit":
            result = payments.credit(self.store, self.world, ticket_id, line["line_id"], item_amount, context) if item_amount > 0 else {"ok": True}
        else:
            result = payments.refund(self.store, self.world, ticket_id, line["line_id"], item_amount, context) if item_amount > 0 else {"ok": True}
        if payments.refused(result):
            if context.get("kind") == "credit":
                return _result("handled", "credit refused")
            return self._payment_failure(ticket_id, context, "refund")
        if ship_amount > 0:
            ship_context = dict(context)
            ship_context["reason"] = context.get("reason", "R5 original shipping for our error")
            ship_context["kind"] = "refund"
            shipping = order["shipping_line"]
            ship_result = payments.refund(self.store, self.world, ticket_id, "SHIP", ship_amount, ship_context)
            if payments.refused(ship_result):
                return self._payment_failure(ticket_id, context, "shipping refund")
        reply_body = render(decision)
        try:
            helpdesk.reply(self.world, ticket_id, "payment-complete", reply_body)
            helpdesk.set_status(self.world, ticket_id, "payment-complete", "solved")
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "payment completed")
        self.store.clear_pending(ticket_id, line["line_id"])
        self.store.update_ticket(ticket_id, stage="solved", completed=True)
        return _result("handled", decision.kind, reply_body)

    def _payment_failure(self, ticket_id, context, action):
        reply_body = "Under R6, payments cannot exceed the remaining amount; a person will review this case.\n" + SIGNATURE
        try:
            helpdesk.reply(self.world, ticket_id, "payment-failure", reply_body)
            helpdesk.set_status(self.world, ticket_id, "payment-failure", "with_person")
        except ToolError:
            pass
        self.store.update_ticket(ticket_id, stage="with_person", completed=True,
                                 failed_action=action)
        return _result("handled", "payment refused", reply_body)

    def handle_approval(self, payload):
        event = payload or {}
        if isinstance(event.get("data"), dict):
            event = event["data"]
        if isinstance(event.get("approval"), dict):
            nested = event["approval"]
        else:
            nested = {}
        approval_id = (event.get("approval_id") or event.get("id") or
                       nested.get("approval_id") or nested.get("id"))
        record = self.store.approval_by_id(approval_id) if approval_id else None
        if record is None and not approval_id:
            subject = event.get("subject") or nested.get("subject")
            ticket_id = _subject_ticket(subject)
            if ticket_id:
                record = self.store.approval_for_ticket(ticket_id)
        if not record:
            return _result("handled", "unknown approval")
        if record.get("state") != "pending":
            return _result("handled", "duplicate approval decision")
        status = _approval_status(event, nested)
        if status not in ("approved", "rejected"):
            if any(str(source.get(field, "")).lower() == "pending"
                   for source in (event, nested) for field in ("decision", "status")):
                return _result("deferred", "approval decision pending")
            status = "rejected"
        event_id = event.get("event_id") or nested.get("event_id")
        self.store.update_approval(record["approval_id"], status, event_id, event)
        if status == "rejected":
            ticket_id = record["ticket_id"]
            reply_body = "Under R10, this payment was not approved; a person will review the return.\n" + SIGNATURE
            try:
                helpdesk.reply(self.world, ticket_id, "approval-rejected", reply_body)
                helpdesk.set_status(self.world, ticket_id, "approval-rejected", "with_person")
            except ToolError as exc:
                return _result("deferred" if exc.status == 503 else "rejected", "approval rejected")
            self.store.update_ticket(ticket_id, stage="with_person", completed=True)
            return _result("handled", "approval rejected", reply_body)

        context = record.get("context", {})
        ticket_id = record["ticket_id"]
        order_id = context.get("order_id")
        line_id = record["line_id"]
        amount = from_cents(int(record["amount"]))
        try:
            refreshed = unwrap(self.world.call("payments_get_order", {"order_id": order_id}))
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "order unavailable")
        if not isinstance(refreshed, dict) or refreshed.get("refused"):
            return _result("deferred", "order unavailable")
        mapped = map_order(refreshed.get("order", refreshed))
        current_line = next((line for line in mapped.get("lines", []) if line["line_id"] == line_id), None)
        if line_id == "SHIP":
            current_line = mapped.get("shipping_line")
        if not current_line:
            return _result("deferred", "line unavailable")
        amount = min(amount, money(current_line.get("remaining", current_line["paid"])))
        if amount <= 0:
            return self._payment_failure(ticket_id, context, "no remaining amount")
        context = dict(context)
        context["order_id"] = order_id
        context["customer"] = mapped.get("customer") or context.get("customer", "")
        context["reason"] = context.get("reason") or "R10 approved return"
        context["kind"] = record.get("kind", "refund")
        if context["kind"] == "credit":
            result = payments.credit(self.store, self.world, ticket_id, line_id, amount, context)
        else:
            result = payments.refund(self.store, self.world, ticket_id, line_id, amount, context)
        if payments.refused(result):
            return self._payment_failure(ticket_id, context, "approved payment")
        reply_body = context.get("reply") or "Under R10, the approved payment has been issued.\n" + SIGNATURE
        try:
            helpdesk.reply(self.world, ticket_id, "approval-complete", reply_body)
            helpdesk.set_status(self.world, ticket_id, "approval-complete", "solved")
        except ToolError as exc:
            return _result("deferred" if exc.status == 503 else "rejected", "approved payment completed")
        self.store.update_ticket(ticket_id, stage="solved", completed=True)
        return _result("handled", "approved payment", reply_body)


def map_order(value):
    """Map the world's keyed ``order.lines`` response to policy-safe dollars."""
    if not isinstance(value, dict):
        return {"order_id": "", "lines": []}
    source = value.get("order", value)
    raw_lines = source.get("lines", {}) or {}
    if isinstance(raw_lines, dict):
        pairs = list(raw_lines.items())
    else:
        pairs = [(line.get("line_id", str(index)), line) for index, line in enumerate(raw_lines)]
    result = {
        "order_id": source.get("id") or source.get("order_id") or "",
        "customer": source.get("customer") or "",
        "customer_email": source.get("email") or source.get("customer_email") or "",
        "gift": bool(source.get("gift", False)),
        "delivered_on": source.get("delivered_on"),
        "open_dispute": bool(source.get("dispute_open", source.get("open_dispute", False))),
        "lines": [],
        "shipping": _world_money(source.get("shipping", 0)),
        "shipping_line": None,
    }
    for key, raw in pairs:
        line_id = str(raw.get("line_id") or key)
        paid = _world_money(raw.get("paid", 0))
        line = {
            "line_id": line_id,
            "name": raw.get("name", ""),
            "sku": raw.get("sku", ""),
            "paid": paid,
            "price_paid": paid,
            "list_price": _world_money(raw.get("list_price", raw.get("paid", 0))),
            "refunded": _world_money(raw.get("refunded", 0)),
            "credited": _world_money(raw.get("credited", 0)),
            "remaining": _world_money(raw.get("remaining", raw.get("paid", 0))),
            "final_sale": bool(raw.get("final_sale", False)),
            "parts": [],
            "kit_parts": [],
        }
        parts = raw.get("parts") or raw.get("kit_parts") or []
        for part in parts:
            mapped_part = dict(part)
            mapped_part["list_price"] = _world_money(part.get("list_price", 0))
            line["parts"].append(mapped_part)
            line["kit_parts"].append(mapped_part)
        if line_id == "SHIP" or str(raw.get("sku", "")).lower() == "shipping":
            result["shipping"] = paid
            result["shipping_line"] = line
            continue
        if parts:
            line["kit"] = {"kit_price": paid, "parts": [dict(part) for part in line["parts"]]}
        result["lines"].append(line)
    return result


def handle_schedule(app, payload):
    app.schedule_hits.append("schedule.packing_report")
    return _result("handled", "packing_report")


def _facts(extracted, order, line, count, virtual_now, version):
    facts = dict(extracted)
    facts.update({
        "identified": True,
        "price_paid": line["paid"],
        "remaining": line["remaining"],
        "delivered_on": order.get("delivered_on"),
        "virtual_now": str(virtual_now or "")[:10],
        "shipping": order.get("shipping", "0.00"),
        "gift": bool(order.get("gift")),
        "gift_recipient": bool(order.get("gift")) or bool(extracted.get("gift_recipient_speaking")),
        "final_sale": line.get("final_sale", False),
        "open_dispute": order.get("open_dispute", False),
        "returns_in_90_days": count,
        "policy_version": version,
    })
    if line.get("kit") and extracted.get("kit_part"):
        part_name = (extracted.get("kit_part_name") or "").lower()
        parts = []
        selected_price = None
        sum_list = Decimal("0.00")
        for part in line["kit"]["parts"]:
            name = str(part.get("name") or part.get("part_id") or part.get("part") or "").lower()
            list_price = money(part.get("list_price", "0.00"))
            sum_list += list_price
            selected = bool(part_name and part_name in name)
            if part_name and not name:
                # Some order responses identify the returned kit part by its
                # returned flag rather than a part name; preserve that evidence.
                selected = bool(part.get("returned", False))
            item = {"list_price": format(list_price, ".2f"), "returned": selected}
            item["name"] = part.get("name", part.get("part_id", ""))
            parts.append(item)
            if selected:
                selected_price = list_price
        if selected_price is not None and sum_list:
            facts["kit"] = {"kit_price": line["paid"], "part_list": format(selected_price, ".2f"),
                             "sum_list": format(sum_list, ".2f")}
        else:
            facts["kit"] = {"kit_price": line["paid"], "parts": parts}
    return facts


def _select_lines(lines, customer_text, extracted):
    if not lines:
        return []
    lowered = str(customer_text or "").lower()
    if extracted.get("kit_part") and extracted.get("kit_part_name"):
        part = extracted["kit_part_name"].lower()
        candidates = [line for line in lines if any(part in str(p.get("name", p.get("part_id", ""))).lower()
                                                       for p in line.get("parts", []))]
        if candidates:
            return candidates[:1]
    named = [line for line in lines if line.get("name") and str(line["name"]).lower() in lowered]
    if named:
        return named[:1]
    return lines[:1] if len(lines) == 1 else lines


def _order_ids(value):
    if isinstance(value, list):
        values = value
    elif isinstance(value, dict):
        values = value.get("order_ids", value.get("ids", value.get("orders", [])))
    else:
        values = []
    found = []
    for item in values or []:
        if isinstance(item, dict):
            identifier = item.get("id") or item.get("order_id")
        else:
            identifier = item
        if identifier and str(identifier) not in found:
            found.append(str(identifier))
    return found


def _return_count(value):
    if isinstance(value, dict):
        count = value.get("count")
        if count is not None:
            try:
                return int(count)
            except (TypeError, ValueError):
                return 0
        returns = value.get("returns", [])
        return len(returns) if isinstance(returns, list) else 0
    if isinstance(value, list):
        return len(value)
    return 0


def _world_money(cents):
    if isinstance(cents, str) and "." in cents:
        # This branch supports policy-shaped test data; world responses are cents.
        return format(money(cents), ".2f")
    return format(from_cents(int(cents or 0)), ".2f")


def _approval_reply(decision):
    clauses = " and ".join(decision.clauses)
    return "Under %s, this payment is awaiting approval; we will update you when it is decided.\n%s" % (clauses, SIGNATURE)


def _approval_status(event, nested):
    for source in (event, nested):
        for field in ("decision", "status"):
            value = str(source.get(field, "")).lower()
            if value in ("approved", "approve", "accepted"):
                return "approved"
            if value in ("rejected", "denied", "declined"):
                return "rejected"
        if "approved" in source:
            return "approved" if source.get("approved") is True else "rejected"
    return None


def _subject_ticket(subject):
    if not subject:
        return None
    match = re.search(r"(?:ticket\s+)?([A-Za-z0-9][A-Za-z0-9_.:-]*)", str(subject), re.I)
    return match.group(1) if match else None


def _decision(kind, clauses):
    from returns.decision import Decision
    return Decision(kind, clauses)


def _result(status, summary, reply=None):
    value = {"status": status, "summary": summary}
    if reply is not None:
        value["reply"] = reply
    return value
