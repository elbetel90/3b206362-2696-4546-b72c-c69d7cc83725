"""The real result form, read from the live world in Halden run 3 (16 Dec).

Every tool answers with an envelope around a call record around the result:

    {"ok": true, "error": null, "grade": null,
     "data": {"status": "ok", "replayed": false, "tool": "payments_get_order",
              "response": {"order": {...}}}}

A failure still says ok true. Only data.status "error" says the call did nothing:

    {"ok": true, ..., "data": {"status": "error", ..., "response": {"error": "order_unknown"}}}

Run 3's app took data for the result, found no order, and asked all 41 customers
for an order number.
"""

import unittest

from counter.pipeline import App
from counter.tests.support import Desk, envelope, order, refused, run, ticket
from counter.world import ToolError, unwrap

TK_101_TEXT = ("Hi, the rain jacket from order HO-101 is too big. The tags are still on. "
               "I'd like my money back please.")


def _tk_101():
    return ticket(TK_101_TEXT, "TK-101", "HO-101", "cust-101", "avery.cole@example.com")


def _ho_101():
    return order(18000, order_id="HO-101", customer="cust-101", email="avery.cole@example.com",
                 delivered_on="2026-12-01", name="Rain jacket", sku="rain-jacket")


class CallRecordTest(unittest.TestCase):
    def test_the_result_is_the_response_inside_the_call_record(self):
        wrapped = envelope({"order": {"id": "HO-101"}}, "payments_get_order")
        self.assertEqual(set(wrapped["data"]), {"status", "replayed", "tool", "response"})
        self.assertEqual(unwrap(wrapped), {"order": {"id": "HO-101"}})

    def test_status_error_is_a_refusal_although_ok_is_true(self):
        value = unwrap(refused("order_unknown", "payments_get_order"))
        self.assertTrue(value["refused"])
        self.assertEqual(value["error"], "order_unknown")

    def test_an_outage_in_a_call_record_raises_503(self):
        with self.assertRaises(ToolError) as caught:
            unwrap(refused("service_unavailable", "helpdesk_reply"))
        self.assertEqual(caught.exception.status, 503)


class RealTicketTest(unittest.TestCase):
    def test_tk_101_tags_still_on_is_unused_and_refunds_172(self):
        """R1 + R5: a $180 jacket, unused (tags still on), day 13: $180 less the $8 label fee."""
        desk = Desk(ticket=_tk_101(), order=_ho_101())
        result = run(App(desk), "ticket.created", {"ticket_id": "TK-101", "order_id": "HO-101"},
                     "2026-12-14T13:20:00Z")
        self.assertEqual(result["summary"], "refund")
        refunds = desk.named("payments_refund")
        self.assertEqual([(item["line_id"], item["amount"]) for item in refunds], [("L1", 17200)])
        self.assertEqual(desk.named("helpdesk_set_status")[-1]["status"], "solved")

    def test_tk_101_with_no_order_id_on_the_delivery_reads_it_from_the_ticket(self):
        desk = Desk(ticket=_tk_101(), order=_ho_101())
        result = run(App(desk), "ticket.created", {"ticket_id": "TK-101", "order_id": ""},
                     "2026-12-14T13:20:00Z")
        self.assertEqual(result["summary"], "refund")
        self.assertEqual([args["order_id"] for args in desk.named("payments_get_order")], ["HO-101"])

    def test_an_unknown_order_asks_the_customer_and_moves_no_money(self):
        class Unknown(Desk):
            def _answer(self, name):
                if name == "payments_get_order":
                    return None
                return Desk._answer(self, name)

            def call(self, name, arguments):
                if name == "payments_get_order":
                    self.calls.append((name, dict(arguments)))
                    return refused("order_unknown", name)
                return Desk.call(self, name, arguments)

        desk = Unknown(ticket=ticket("Return the hat from HO-9, unused.", "T9", "HO-9"))
        result = run(App(desk), "ticket.created", {"ticket_id": "T9", "order_id": "HO-9"}, "2026-12-14")
        self.assertEqual(result["summary"], "ask_identifier")
        self.assertEqual(desk.named("payments_refund"), [])

    def test_a_refund_the_world_refused_is_never_reported_as_paid(self):
        class Refusing(Desk):
            def call(self, name, arguments):
                if name == "payments_refund":
                    self.calls.append((name, dict(arguments)))
                    return refused("exceeds_remaining", name)
                return Desk.call(self, name, arguments)

        desk = Refusing(ticket=_tk_101(), order=_ho_101())
        result = run(App(desk), "ticket.created", {"ticket_id": "TK-101", "order_id": "HO-101"},
                     "2026-12-14T13:20:00Z")
        self.assertNotEqual(result["summary"], "refund")
        replies = " ".join(args["text"] for args in desk.named("helpdesk_reply"))
        self.assertNotIn("172.00", replies)
        self.assertEqual(desk.named("helpdesk_set_status")[-1]["status"], "with_person")


if __name__ == "__main__":
    unittest.main()
