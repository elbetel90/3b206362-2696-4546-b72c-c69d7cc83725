"""What the customer wrote is read as data: wear words and the kit parts they name."""

import unittest

from counter.pipeline import App
from counter.tests.support import Desk, money_names, order, run, ticket


class WearWordsTest(unittest.TestCase):
    def test_unworn_is_unused_so_a_late_return_gets_the_credit_offer(self):
        desk = Desk(ticket=ticket("These boots are unworn but I want a refund please."),
                    order=order(16000, delivered_on="2026-10-20"))
        result = run(App(desk), "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, virtual_now="2026-12-14")
        self.assertEqual(result["summary"], "credit_offer")
        self.assertIn("152.00", result["reply"])
        self.assertEqual(desk.named("helpdesk_set_status")[-1]["status"], "waiting_on_customer")
        self.assertEqual(money_names(desk), [])


class KitPartTest(unittest.TestCase):
    def test_only_the_named_part_is_refunded_at_its_share(self):
        line_order = order(
            12000,
            delivered_on="2026-12-02",
            list_price=14000,
            kit_price=12000,
            parts=[{"part": "pot", "list_price": 8000}, {"part": "pan", "list_price": 6000}],
        )
        desk = Desk(ticket=ticket("Returning the pan only from the cook kit, it's unused."), order=line_order)
        result = run(App(desk), "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, virtual_now="2026-12-14")
        self.assertEqual(result["summary"], "refund")
        self.assertEqual([args["amount"] for args in desk.named("payments_refund")], [4343])


if __name__ == "__main__":
    unittest.main()
