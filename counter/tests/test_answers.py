"""What a delivery answer may say, and what it may not claim.

Sim Hours accepts only handled, deferred, or rejected as a delivery status;
ticket statuses (solved, waiting_on_customer, with_person) belong on the
ticket, not in the answer. A call the world refused moved nothing, so the
answer and the customer reply must not say it did.
"""

import unittest

from counter.pipeline import App
from counter.tests.support import Desk, money_names, order, run, ticket

DELIVERY_STATUSES = ("handled", "deferred", "rejected")

CASES = (
    ("refund", "Unused jacket, tags on, money back please.", order(18000, delivered_on="2026-12-01")),
    ("decline", "I changed my mind about these gloves.", order(2000, delivered_on="2026-12-09", final_sale=True)),
    ("offer", "These boots are unworn but I want a refund please.", order(16000, delivered_on="2026-10-20")),
    ("approval", "The tent is unused, still sealed. Please refund it.", order(42000, delivered_on="2026-11-28")),
    ("handoff", "It leaked fuel and flared up, I burned my hand.", order(11000, delivered_on="2026-11-24")),
    ("ask", "I want to return the stove I bought last month.", None),
)


class Refusing(Desk):
    """A world that refuses every money call, as the real one does above a line's remaining."""

    def call(self, name, arguments):
        result = Desk.call(self, name, arguments)
        if name in ("payments_refund", "payments_credit"):
            return {"refused": True, "error": "exceeds_remaining", "message": "more than remaining"}
        return result


class DeliveryStatusTest(unittest.TestCase):
    def test_every_answer_uses_a_delivery_status(self):
        for label, text, line_order in CASES:
            desk = Desk(ticket=ticket(text), order=line_order)
            payload = {"ticket_id": "T1", "order_id": "o1" if line_order else ""}
            result = run(App(desk), "ticket.created", payload, virtual_now="2026-12-14")
            self.assertIn(result["status"], DELIVERY_STATUSES, label)


class RefusedMoneyTest(unittest.TestCase):
    def test_a_refused_refund_is_not_reported_as_a_refund(self):
        desk = Refusing(ticket=ticket("Unused jacket, tags on, money back please."),
                        order=order(18000, delivered_on="2026-12-01"))
        result = run(App(desk), "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, virtual_now="2026-12-14")
        self.assertIn(result["status"], DELIVERY_STATUSES)
        self.assertNotEqual(result["summary"], "refund")
        replies = " ".join(args["text"] for args in desk.named("helpdesk_reply"))
        self.assertNotIn("refund", replies.lower())
        self.assertNotIn("solved", [args["status"] for args in desk.named("helpdesk_set_status")])
        self.assertEqual(money_names(desk), ["payments_refund"])

    def test_a_refused_credit_is_not_reported_as_a_credit(self):
        desk = Refusing(ticket=ticket("I got this fleece as a gift and I'd like cash back please. It's unused."),
                        order=order(9000, delivered_on="2026-12-04", gift=True))
        result = run(App(desk), "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, virtual_now="2026-12-14")
        self.assertNotEqual(result["summary"], "credit")
        self.assertEqual(desk.named("helpdesk_reply"), [])


if __name__ == "__main__":
    unittest.main()
