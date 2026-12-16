"""Results no run has shown yet, in the forms the world might use.

The brief promises only that teamchat_request_approval "returns an approval id",
that approval.decided says approved or rejected and carries an event_id, and that
payments_find_orders gives "the ids of the orders". Run 2 read one fixed shape of
the world and failed every ticket, so these accept each common form.
"""

import unittest

from counter.pipeline import App
from counter.tests.support import Desk, order, run, ticket


class _Desk(Desk):
    def __init__(self, approval=None, found=None, **kwargs):
        Desk.__init__(self, **kwargs)
        self.approval = approval if approval is not None else {"approval_id": "ap-1"}
        self.found = found

    def _answer(self, name):
        if name == "teamchat_request_approval":
            return self.approval
        if name == "payments_find_orders" and self.found is not None:
            return self.found
        return Desk._answer(self, name)


def _coat(approval):
    """A $420 coat, unused, day 16: a $412 refund above the $250 limit."""
    desk = _Desk(
        approval=approval,
        ticket=ticket("Unused coat from HO-2, money back please.", "T1", "HO-2"),
        order=order(42000, order_id="HO-2", delivered_on="2026-11-28"),
    )
    app = App(desk)
    first = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "HO-2"}, "2026-12-14", "r1")
    return app, desk, first


class ApprovalShapesTest(unittest.TestCase):
    def _paid(self, desk):
        return [item["amount"] for item in desk.named("payments_refund")]

    def test_the_approval_id_may_be_named_id(self):
        app, desk, first = _coat({"id": "ap-9"})
        self.assertEqual(first["status"], "deferred")
        run(app, "approval.decided", {"approval_id": "ap-9", "status": "approved", "event_id": "e1"},
            "2026-12-14", "r2")
        self.assertEqual(self._paid(desk), [41200])

    def test_the_approval_may_be_nested(self):
        app, desk, _first = _coat({"approval": {"approval_id": "ap-7", "status": "pending"}})
        run(app, "approval.decided", {"approval": {"id": "ap-7", "decision": "approved"}, "event_id": "e1"},
            "2026-12-14", "r2")
        self.assertEqual(self._paid(desk), [41200])

    def test_a_decision_without_an_id_is_matched_by_the_ticket(self):
        app, desk, _first = _coat({"approval_id": "ap-1"})
        run(app, "approval.decided", {"subject": "ticket T1", "approved": True, "event_id": "e1"},
            "2026-12-14", "r2")
        self.assertEqual(self._paid(desk), [41200])

    def test_a_rejection_in_any_field_pays_nothing(self):
        for decision in ({"approval_id": "ap-1", "status": "rejected"},
                         {"approval_id": "ap-1", "decision": "denied"},
                         {"approval_id": "ap-1", "approved": False}):
            app, desk, _first = _coat({"approval_id": "ap-1"})
            run(app, "approval.decided", dict(decision, event_id="e1"), "2026-12-14", "r2")
            self.assertEqual(self._paid(desk), [], decision)

    def test_a_webhook_decision_is_read_from_data(self):
        app, desk, _first = _coat({"id": "ap-3"})
        run(app, "webhook", {"type": "approval.decided", "timestamp": "2026-12-14T10:00:00Z",
                             "data": {"approval_id": "ap-3", "status": "approved", "event_id": "e1"}},
            "2026-12-14", "r2")
        self.assertEqual(self._paid(desk), [41200])

    def test_the_same_decision_twice_pays_once(self):
        app, desk, _first = _coat({"id": "ap-9"})
        decided = {"approval_id": "ap-9", "status": "approved", "event_id": "e1"}
        run(app, "approval.decided", decided, "2026-12-14", "r2")
        run(app, "approval.decided", decided, "2026-12-14", "r3")
        self.assertEqual(self._paid(desk), [41200])


class FindOrdersShapesTest(unittest.TestCase):
    """TK-106 names no order: the app searches by the email on the ticket."""

    def _by_email(self, found):
        desk = _Desk(
            found=found,
            ticket=ticket("Returning the hat I bought, unused, changed my mind.", "T6", "",
                          "cust-6", "pat@example.com"),
            order=order(3000, order_id="HO-6", delivered_on="2026-12-10"),
        )
        result = run(App(desk), "ticket.created", {"ticket_id": "T6", "order_id": ""}, "2026-12-14")
        return result, desk

    def test_each_form_of_order_ids_finds_the_order(self):
        for found in ({"order_ids": ["HO-6"]}, {"orders": [{"id": "HO-6"}]},
                      {"orders": [{"order_id": "HO-6"}]}, ["HO-6"], {"ids": ["HO-6"]}):
            result, desk = self._by_email(found)
            self.assertEqual(desk.named("payments_find_orders")[0]["query"], "pat@example.com", found)
            self.assertEqual([args["order_id"] for args in desk.named("payments_get_order")], ["HO-6"], found)
            self.assertEqual(result["summary"], "refund", found)

    def test_no_order_found_asks_the_customer(self):
        result, desk = self._by_email({"order_ids": []})
        self.assertEqual(result["summary"], "ask_identifier")
        self.assertEqual(desk.named("payments_refund"), [])


if __name__ == "__main__":
    unittest.main()
