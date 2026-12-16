"""Responses copied from the real Halden world (run of 16 Dec, help desk and payments).

Attempt 1 asked every one of these customers for an order number, because the
app read lines as a list at the top of the result. These pin the real shapes.
"""

import json
import unittest

from counter.pipeline import App, map_order
from counter.tests.support import Desk, run

REAL = json.loads(r'''{
 "helpdesk_get_ticket TK-106": {
  "merged_into": "",
  "notes": 0,
  "replies": 0,
  "text": "I want to return the stove I bought last month. It isn't what I expected.",
  "ticket": {
   "channel": "email",
   "created_at": "2026-12-14T10:20:00-05:00",
   "customer": "cust-106",
   "email": "jordan.lee@example.net",
   "id": "TK-106",
   "order_id": "",
   "status": "open",
   "text": "I want to return the stove I bought last month. It isn't what I expected."
  },
  "ticket_id": "TK-106"
 },
 "helpdesk_get_ticket TK-109": {
  "merged_into": "",
  "notes": 0,
  "replies": 0,
  "text": "I'm sending back the pan from the cook kit (HO-109), never used. Keeping the pot.",
  "ticket": {
   "channel": "email",
   "created_at": "2026-12-14T11:30:00-05:00",
   "customer": "cust-109",
   "email": "harper.kim@example.com",
   "id": "TK-109",
   "order_id": "HO-109",
   "status": "open",
   "text": "I'm sending back the pan from the cook kit (HO-109), never used. Keeping the pot."
  },
  "ticket_id": "TK-109"
 },
 "helpdesk_get_ticket TK-113": {
  "merged_into": "",
  "notes": 0,
  "replies": 0,
  "text": "Can I return the beanie set from HO-113 for a refund? Unused.",
  "ticket": {
   "channel": "email",
   "created_at": "2026-12-14T13:20:00-05:00",
   "customer": "cust-113",
   "email": "lane.ortiz@example.com",
   "id": "TK-113",
   "order_id": "HO-113",
   "status": "open",
   "text": "Can I return the beanie set from HO-113 for a refund? Unused."
  },
  "ticket_id": "TK-113"
 },
 "payments_get_order HO-109": {
  "order": {
   "customer": "cust-109",
   "delivered_on": "2026-12-02",
   "dispute_open": false,
   "email": "harper.kim@example.com",
   "gift": false,
   "id": "HO-109",
   "lines": {
    "L1": {
     "credited": 0,
     "final_sale": false,
     "line_id": "L1",
     "list_price": 14000,
     "name": "Cook kit",
     "paid": 12000,
     "parts": [
      {
       "list_price": 8000,
       "name": "Pot",
       "part_id": "pot"
      },
      {
       "list_price": 6000,
       "name": "Pan",
       "part_id": "pan"
      }
     ],
     "qty": 1,
     "refunded": 0,
     "remaining": 12000,
     "sku": "cook-kit"
    }
   }
  }
 },
 "payments_get_order HO-113": {
  "order": {
   "customer": "cust-113",
   "delivered_on": "2026-11-13",
   "dispute_open": false,
   "email": "lane.ortiz@example.com",
   "gift": false,
   "id": "HO-113",
   "lines": {
    "L1": {
     "credited": 0,
     "final_sale": false,
     "line_id": "L1",
     "list_price": 7500,
     "name": "Beanie set",
     "paid": 7500,
     "parts": [],
     "qty": 1,
     "refunded": 0,
     "remaining": 7500,
     "sku": "beanie-set"
    }
   }
  }
 }
}''')


def _desk(ticket_key, order_key=None):
    return Desk(ticket=REAL[ticket_key], order=REAL[order_key] if order_key else None)


class RealShapeTest(unittest.TestCase):
    def test_a_real_order_maps_its_keyed_lines_and_id(self):
        mapped = map_order(REAL["payments_get_order HO-109"]["order"])
        self.assertEqual(mapped["order_id"], "HO-109")
        self.assertEqual([line["line_id"] for line in mapped["lines"]], ["L1"])
        self.assertEqual(len(mapped["lines"][0]["kit"]["parts"]), 2)

    def test_the_shipping_line_is_shipping_not_an_item(self):
        order = {"order": dict(REAL["payments_get_order HO-113"]["order"])}
        lines = dict(order["order"]["lines"])
        lines["SHIP"] = {"credited": 0, "final_sale": False, "line_id": "SHIP", "list_price": 695,
                         "name": "Shipping", "paid": 695, "parts": [], "qty": 1, "refunded": 0,
                         "remaining": 695, "sku": "shipping"}
        order["order"]["lines"] = lines
        mapped = map_order(order["order"])
        self.assertEqual([line["line_id"] for line in mapped["lines"]], ["L1"])
        self.assertEqual(str(mapped["shipping"]), "6.95")

    def test_a_ticket_with_an_order_id_is_not_asked_for_one(self):
        desk = _desk("helpdesk_get_ticket TK-113", "payments_get_order HO-113")
        app = App(desk)
        result = run(app, "ticket.created", {"ticket_id": "TK-113", "order_id": "HO-113"},
                     virtual_now="2026-12-14T13:20:00Z")
        self.assertNotEqual(result.get("summary"), "ask_identifier")
        self.assertEqual(desk.named("payments_get_order"), [{"order_id": "HO-113"}])

    def test_the_kit_ticket_acts_on_the_kit_line(self):
        desk = _desk("helpdesk_get_ticket TK-109", "payments_get_order HO-109")
        app = App(desk)
        result = run(app, "ticket.created", {"ticket_id": "TK-109", "order_id": "HO-109"},
                     virtual_now="2026-12-14T11:30:00Z")
        self.assertNotEqual(result.get("summary"), "ask_identifier")
        money = [args for name, args in desk.calls if name.startswith("payments_") and "amount" in args]
        self.assertTrue(money, "a kit part return moves money on the kit line")
        self.assertEqual({args["line_id"] for args in money}, {"L1"})
        # Only the pan comes back: its share of the 120.00 kit, not the whole kit.
        self.assertLess(sum(args["amount"] for args in money), 6000)

    def test_a_ticket_without_an_order_id_searches_by_the_tickets_email(self):
        desk = _desk("helpdesk_get_ticket TK-106")
        app = App(desk)
        run(app, "ticket.created", {"ticket_id": "TK-106", "order_id": ""}, virtual_now="2026-12-14T10:20:00Z")
        self.assertEqual(desk.named("payments_find_orders"), [{"query": "jordan.lee@example.net"}])


if __name__ == "__main__":
    unittest.main()
