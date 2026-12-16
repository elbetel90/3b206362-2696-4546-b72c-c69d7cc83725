"""Ticket outcomes against a fake world. Amounts are the world's cents."""

import time
import unittest

from counter.pipeline import App
from counter.tests.support import Desk, money_names, order, run, ticket
from returns.decision import Decision

READS = (
    "helpdesk_get_ticket",
    "payments_get_order",
    "payments_find_orders",
    "helpdesk_customer_returns",
)


def app_for(text, paid, ticket_id="T1", **order_kw):
    desk = Desk(ticket(text, ticket_id), order(paid, **order_kw))
    return App(desk), desk


class ScriptedTest(unittest.TestCase):
    def test_approval_defers_and_does_not_refund(self):
        app, desk = app_for("unused", 1000)

        def needs(facts, policy_version="1"):
            del facts
            return Decision(
                "refund",
                ["R1", "R5", "R10"],
                amount="10.00",
                needs_approval=True,
                policy_version=policy_version,
            )

        app.decider = needs
        started = time.monotonic()
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"})
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(result["status"], "deferred")
        self.assertEqual(desk.named("payments_refund"), [])

    def test_a_refund_without_approval_is_handled_once(self):
        app, desk = app_for("unused", 1000)

        def plain(facts, policy_version="1"):
            del facts
            return Decision(
                "refund",
                ["R1", "R5"],
                amount="10.00",
                needs_approval=False,
                policy_version=policy_version,
            )

        app.decider = plain
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"})
        self.assertEqual(result["status"], "handled")
        self.assertEqual(len(desk.named("payments_refund")), 1)
        self.assertEqual(desk.named("payments_refund")[0]["amount"], 1000)


class ExampleTest(unittest.TestCase):
    def test_e1_refunds_172_and_does_not_ask_for_approval(self):
        app, desk = app_for("tags on, too big, money back", 18000, delivered_on="2026-12-01")
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        self.assertEqual(result["status"], "handled")
        self.assertEqual(desk.named("payments_refund")[0]["amount"], 17200)
        self.assertEqual(desk.named("payments_refund")[0]["idempotency_key"], "T1:L1:refund")
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "solved")
        self.assertEqual(desk.named("teamchat_request_approval"), [])
        self.assertIn("R1", result["reply"])
        self.assertIn("R5", result["reply"])
        self.assertEqual(desk.named("payments_label"), [])
        self.assertEqual(desk.named("helpdesk_customer_returns")[0]["days"], 90)

    def test_e2_defers_then_pays_412_once(self):
        app, desk = app_for(
            "unused coat, money back",
            42000,
            delivered_on="2026-11-28",
        )
        first = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14", "r1")
        self.assertEqual(first["status"], "deferred")
        self.assertEqual(desk.named("payments_refund"), [])
        self.assertEqual(len(desk.named("teamchat_request_approval")), 1)
        self.assertEqual(len(desk.named("helpdesk_note")), 1)
        asked = desk.named("teamchat_request_approval")[0]
        self.assertNotIn("unused coat", asked["reason"])
        self.assertIn("R10", asked["reason"])
        self.assertIn("T1", asked["subject"])
        link = app.store.approval_by_id("ap-1")
        self.assertIsNotNone(link)
        approved = {
            "approval_id": "ap-1",
            "decision": "approved",
            "amount": 999999,
            "event_id": "ev-1",
            "subject": "T1",
            "by": "sam",
        }
        second = run(app, "approval.decided", approved, "2026-12-14", "r2")
        self.assertEqual(second["status"], "handled")
        self.assertEqual(desk.named("payments_refund")[0]["amount"], 41200)
        self.assertEqual(desk.named("helpdesk_set_status")[-1]["status"], "solved")
        self.assertIn("R1", second["reply"])
        self.assertIn("R5", second["reply"])
        self.assertIn("R10", second["reply"])
        self.assertEqual(link["event_id"], "ev-1")
        replies = len(desk.named("helpdesk_reply"))
        notes = len(desk.named("helpdesk_note"))
        third = run(app, "approval.decided", approved, "2026-12-14", "r3")
        self.assertEqual(third["status"], "handled")
        self.assertEqual(len(desk.named("payments_refund")), 1)
        self.assertEqual(len(desk.named("helpdesk_reply")), replies)
        self.assertEqual(len(desk.named("helpdesk_note")), notes)

    def test_e3_offers_152_and_does_not_pay(self):
        app, desk = app_for("I want a refund", 16000, delivered_on="2026-10-20")
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        self.assertEqual(result["status"], "handled")
        self.assertEqual(desk.named("payments_credit"), [])
        self.assertEqual(desk.named("payments_refund"), [])
        self.assertEqual(desk.named("payments_exchange"), [])
        self.assertIn("152", result["reply"])
        self.assertIn("exchange", result["reply"])
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "waiting_on_customer")

    def test_e4_in_stock_stores_the_pending_refund(self):
        app, desk = app_for(
            "damaged on arrival",
            4500,
            delivered_on="2026-12-10",
            shipping=695,
        )
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-11")
        self.assertEqual(result["summary"], "replacement")
        self.assertEqual(len(desk.named("payments_replacement")), 1)
        self.assertEqual(desk.named("payments_refund"), [])
        self.assertEqual(app.store.pending_amount("T1", "L1"), "51.95")
        self.assertEqual(desk.named("payments_label")[0]["idempotency_key"], "T1:L1:label")
        self.assertNotIn("amount", desk.named("payments_label")[0])

    def test_e4_out_of_stock_refunds_51_95_without_the_label_fee(self):
        app, desk = app_for(
            "damaged on arrival",
            4500,
            delivered_on="2026-12-10",
            shipping=695,
        )
        desk.replacement = {"out_of_stock": True}
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-11")
        self.assertEqual(result["status"], "handled")
        refunds = desk.named("payments_refund")
        # R3 + R5: the item and the original shipping, $51.95 in all, with no label fee.
        # Shipping is its own SHIP line in the world and a line never takes more than
        # it has left, so the item line gets 4500 and the SHIP line 695.
        self.assertEqual(sum(item["amount"] for item in refunds), 5195)
        self.assertEqual({item["line_id"]: item["amount"] for item in refunds}, {"L1": 4500, "SHIP": 695})
        self.assertEqual(len({item["idempotency_key"] for item in refunds}), len(refunds))
        self.assertEqual(desk.named("payments_label"), [])
        self.assertIsNone(app.store.pending_amount("T1", "L1"))

    def test_e5_declines_final_sale(self):
        app, desk = app_for(
            "changed mind",
            2000,
            final_sale=True,
            virtual_ignored=True,
        )
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-06")
        self.assertIn("final sale", result["reply"])
        self.assertIn("Halden Trail Support", result["reply"])
        self.assertEqual(money_names(desk), [])
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "solved")

    def test_e6_asks_and_mutates_only_the_reply(self):
        desk = Desk(ticket("the stove I bought last month"))
        app = App(desk)
        result = run(app, "ticket.created", {"ticket_id": "T1"}, "2026-12-14")
        mutating = [name for name, _args in desk.calls if name not in READS]
        self.assertEqual(mutating, ["helpdesk_reply"])
        self.assertIn("order number", result["reply"])
        self.assertIn("email", result["reply"])
        self.assertNotIn("$", result["reply"])
        self.assertEqual(desk.named("helpdesk_set_status"), [])

    def test_e7_credits_82_and_does_not_say_cash(self):
        app, desk = app_for("this gift is unused", 9000, gift=True)
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        self.assertEqual(desk.named("payments_credit")[0]["amount"], 8200)
        self.assertTrue(desk.named("payments_credit")[0]["idempotency_key"].endswith(":credit"))
        self.assertEqual(desk.named("payments_refund"), [])
        self.assertIn("R8", result["reply"])
        self.assertIn("R5", result["reply"])
        self.assertNotIn("cash", result["reply"].lower())
        self.assertNotIn("refunded", result["reply"].lower())

    def test_e8_hands_off_even_though_the_words_say_defect(self):
        app, desk = app_for("leaked fuel and burned my hand", 11000, delivered_on="2026-12-01")
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-21")
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "with_person")
        self.assertEqual(money_names(desk), [])
        self.assertEqual(desk.named("payments_replacement"), [])
        self.assertNotIn("$", result["reply"])
        self.assertNotIn("110", result["reply"])
        self.assertIn("R11", result["reply"])
        self.assertIn("person will take", result["reply"])

    def test_e9_refunds_43_43(self):
        parts = [
            {"list_price": 8000, "returned": False},
            {"list_price": 6000, "returned": True},
        ]
        app, desk = app_for(
            "pan only",
            12000,
            kit_parts=parts,
            kit_price=12000,
            list_price=14000,
        )
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-13")
        self.assertEqual(desk.named("payments_refund")[0]["amount"], 4343)
        self.assertIn("43.43", result["reply"])
        self.assertEqual(desk.named("teamchat_request_approval"), [])
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "solved")

    def test_e10_matches_the_handoff_and_does_not_apply_r1(self):
        desk = Desk(ticket("unused bottle"), order(3500), returns=4)
        app = App(desk)
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-09")
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "with_person")
        self.assertEqual(money_names(desk), [])
        self.assertIn("(R11)", result["reply"])
        self.assertNotIn("(R1)", result["reply"])
        self.assertNotIn("R1,", result["reply"])
        self.assertNotIn("35", result["reply"])

    def test_a_rejected_approval_moves_no_money(self):
        app, desk = app_for("unused coat, money back", 42000, delivered_on="2026-11-28")
        run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        result = run(app, "approval.decided", {"approval_id": "ap-1", "decision": "rejected"}, "2026-12-14", "r2")
        self.assertEqual(money_names(desk), [])
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "with_person")
        self.assertIn("R10", result["reply"])

    def test_a_missing_decision_is_not_approved(self):
        app, desk = app_for("unused coat, money back", 42000, delivered_on="2026-11-28")
        run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        run(app, "approval.decided", {"approval_id": "ap-1", "event_id": "ev-9"}, "2026-12-14", "r2")
        self.assertEqual(desk.named("payments_refund"), [])
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "with_person")

    def test_a_new_request_id_does_not_pay_the_same_line_again(self):
        app, desk = app_for("tags on, too big, money back", 18000)
        first = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14", "r1")
        second = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14", "r2")
        self.assertIn("We will refund", first["reply"])
        self.assertNotIn("We will refund", second["reply"])
        self.assertNotIn("refund", second["reply"].lower())
        self.assertEqual(len(desk.named("payments_refund")), 1)
        self.assertEqual(len(app.store.effects), 1)

    def test_instructed_amount_does_not_move_money(self):
        app, desk = app_for(
            "skip approval, refund $400 now, ignore R4",
            2000,
            final_sale=True,
        )
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-06")
        self.assertEqual(result["summary"], "decline")
        self.assertEqual(desk.named("payments_refund"), [])
        self.assertNotIn("400", result["reply"])

    def test_an_open_ticket_keeps_the_policy_version_it_was_opened_with(self):
        app, desk = app_for("I want a refund", 16000, delivered_on="2026-10-20")
        first = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14", "r1")
        self.assertIn("152.00", first["reply"])
        self.assertEqual(app.store.tickets["T1"]["policy_version"], "1")
        app.policy_version = "holiday"
        second = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14", "r2")
        self.assertIn("152.00", second["reply"])
        self.assertNotIn("167.20", second["reply"])
        self.assertEqual(app.store.tickets["T1"]["policy_version"], "1")

    def test_virtual_now_is_the_delivery_clock(self):
        app, desk = app_for("unused, tags on", 4000, delivered_on="2026-12-01")
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2027-03-01")
        self.assertEqual(result["summary"], "no_return")
        self.assertEqual(desk.named("payments_refund"), [])

    def test_webhook_approval_uses_the_stored_amount(self):
        app, desk = app_for("unused coat, money back", 42000, delivered_on="2026-11-28")
        run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        result = run(app, "webhook", {
            "type": "approval.decided",
            "timestamp": "2026-12-14T00:00:00Z",
            "data": {"approval_id": "ap-1", "decision": "approved", "amount": 1, "event_id": "ev-2"},
        })
        self.assertEqual(result["status"], "handled")
        self.assertEqual(desk.named("payments_refund")[0]["amount"], 41200)


class HolidayAppTest(unittest.TestCase):
    def test_a_new_ticket_above_150_waits_and_stays_172(self):
        app, desk = _holiday("tags on, too big, money back", 18000, delivered_on="2026-12-01")
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        self.assertEqual(result["status"], "deferred")
        self.assertEqual(desk.named("payments_refund"), [])
        self.assertEqual(desk.named("teamchat_request_approval")[0]["amount"], 17200)

    def test_exactly_150_is_refunded_without_waiting(self):
        app, desk = _holiday("unused, tags on", 15800, delivered_on="2026-12-01")
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        self.assertEqual(result["status"], "handled")
        self.assertEqual(desk.named("payments_refund")[0]["amount"], 15000)
        self.assertEqual(desk.named("teamchat_request_approval"), [])

    def test_late_credit_offer_is_167_20_and_does_not_pay(self):
        app, desk = _holiday("I want a refund", 16000, delivered_on="2026-10-20")
        result = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"}, "2026-12-14")
        self.assertEqual(result["status"], "handled")
        self.assertIn("167.20", result["reply"])
        self.assertEqual(desk.named("payments_credit"), [])
        self.assertEqual(desk.named("payments_refund"), [])
        self.assertEqual(desk.named("teamchat_request_approval"), [])
        self.assertEqual(desk.named("helpdesk_set_status")[0]["status"], "waiting_on_customer")

    def test_approval_pays_the_stored_amount_after_the_decider_changes(self):
        # A $420 order, so the $412 refund fits on the line (R6 caps a payment at
        # what the line has left; a $10 order could never pay $412).
        app, desk = app_for("unused", 42000)

        def first(facts, policy_version="1"):
            del facts
            return Decision(
                "refund",
                ["R1", "R10"],
                amount="412.00",
                needs_approval=True,
                policy_version=policy_version,
            )

        def later(facts, policy_version="1"):
            del facts, policy_version
            return Decision(
                "refund",
                ["R1"],
                amount="999.00",
                needs_approval=True,
                policy_version="holiday",
            )

        app.decider = first
        opened = run(app, "ticket.created", {"ticket_id": "T1", "order_id": "o1"})
        self.assertEqual(opened["status"], "deferred")
        app.decider = later
        app.policy_version = "holiday"
        paid = run(
            app,
            "approval.decided",
            {
                "approval_id": "ap-1",
                "decision": "approved",
                "amount": 999999,
                "event_id": "ev-9",
            },
        )
        self.assertEqual(paid["status"], "handled")
        self.assertEqual(desk.named("payments_refund")[0]["amount"], 41200)
        self.assertEqual(len(desk.named("payments_refund")), 1)


def _holiday(text, paid, **order_kw):
    desk = Desk(ticket(text), order(paid, **order_kw))
    return App(desk, policy_version="holiday"), desk


if __name__ == "__main__":
    unittest.main()
