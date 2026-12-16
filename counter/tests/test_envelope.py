"""The real world wraps every result the app gets (Halden run 2, 16 Dec):
{"ok": true, "data": <result>, "error": null, "grade": null}.

Run 2's app read the envelope as if it were the result, found no order, and asked
all 40 customers for an order number. These pin reading "data".
"""

import unittest

from counter import helpdesk, payments
from counter.pipeline import App
from counter.store import Store
from counter.tests.support import Desk, envelope, order, outage, refused, run, ticket
from counter.world import ToolError, unwrap


class UnwrapTest(unittest.TestCase):
    def test_data_is_the_result(self):
        self.assertEqual(unwrap(envelope({"order": {"id": "HO-1"}})), {"order": {"id": "HO-1"}})

    def test_unwrapping_twice_is_harmless(self):
        self.assertEqual(unwrap(unwrap(envelope({"ok": True, "reply_no": 1}))), {"ok": True, "reply_no": 1})

    def test_ok_false_is_a_refusal_with_its_code(self):
        value = unwrap(refused("exceeds_remaining", "too much"))
        self.assertTrue(value["refused"])
        self.assertEqual(value["error"], "exceeds_remaining")

    def test_an_outage_raises_503(self):
        with self.assertRaises(ToolError) as caught:
            unwrap(outage())
        self.assertEqual(caught.exception.status, 503)
        with self.assertRaises(ToolError):
            unwrap({"error": "service_unavailable", "status": 503})


class _Flaky(Desk):
    """The first help-desk reply is an outage, wrapped like every other result."""

    def __init__(self, **kwargs):
        Desk.__init__(self, **kwargs)
        self.outages = 1

    def call(self, name, arguments):
        if name == "helpdesk_reply" and self.outages:
            self.outages -= 1
            self.calls.append((name, dict(arguments)))
            return outage()
        return Desk.call(self, name, arguments)


class WrappedTicketTest(unittest.TestCase):
    def _app(self, desk):
        return App(desk)

    def test_a_wrapped_order_is_read_and_refunded(self):
        desk = Desk(
            ticket=ticket("Return the hat from HO-7, unused, changed my mind.", "T7", "HO-7"),
            order=order(3000, order_id="HO-7", delivered_on="2026-12-10"),
        )
        result = run(self._app(desk), "ticket.created", {"ticket_id": "T7", "order_id": "HO-7"}, "2026-12-14")
        self.assertNotEqual(result["summary"], "ask_identifier")
        self.assertEqual(result["summary"], "refund")
        refunds = desk.named("payments_refund")
        self.assertEqual(len(refunds), 1)
        self.assertEqual(refunds[0]["line_id"], "L1")
        self.assertEqual(refunds[0]["order_id"], "HO-7")

    def test_a_refused_refund_goes_to_a_person(self):
        class Refusing(Desk):
            def call(self, name, arguments):
                if name == "payments_refund":
                    self.calls.append((name, dict(arguments)))
                    return refused("exceeds_remaining")
                return Desk.call(self, name, arguments)

        desk = Refusing(
            ticket=ticket("Return the hat from HO-7, unused, changed my mind.", "T7", "HO-7"),
            order=order(3000, order_id="HO-7", delivered_on="2026-12-10"),
        )
        run(self._app(desk), "ticket.created", {"ticket_id": "T7", "order_id": "HO-7"}, "2026-12-14")
        self.assertEqual([args["status"] for args in desk.named("helpdesk_set_status")], ["with_person"])

    def test_a_wrapped_out_of_stock_refusal_refunds_item_and_shipping(self):
        desk = Desk(
            ticket=ticket("The stove from HO-8 arrived damaged.", "T8", "HO-8"),
            order=order(4500, order_id="HO-8", delivered_on="2026-12-10", shipping=695),
            replacement=refused("out_of_stock"),
        )
        result = run(self._app(desk), "ticket.created", {"ticket_id": "T8", "order_id": "HO-8"}, "2026-12-11")
        self.assertEqual(result["summary"], "refund")
        self.assertEqual({item["line_id"]: item["amount"] for item in desk.named("payments_refund")},
                         {"L1": 4500, "SHIP": 695})

    def test_a_wrapped_outage_on_the_reply_is_retried_with_the_same_key(self):
        desk = _Flaky(
            ticket=ticket("Return the hat from HO-7, unused, changed my mind.", "T7", "HO-7"),
            order=order(3000, order_id="HO-7", delivered_on="2026-12-10"),
        )
        run(self._app(desk), "ticket.created", {"ticket_id": "T7", "order_id": "HO-7"}, "2026-12-14")
        keys = [args["idempotency_key"] for args in desk.named("helpdesk_reply")]
        self.assertEqual(len(keys), 2)
        self.assertEqual(len(set(keys)), 1)

    def test_adapters_read_data_too(self):
        desk = Desk(ticket=ticket("hello", "T9"))
        self.assertEqual(helpdesk.get_ticket(desk, "T9")["ticket"]["id"], "T9")
        stored = payments.refund(Store(), desk, "T9", "L1", "10.00", {"order_id": "HO-9"})
        self.assertFalse(payments.refused(stored))


if __name__ == "__main__":
    unittest.main()
