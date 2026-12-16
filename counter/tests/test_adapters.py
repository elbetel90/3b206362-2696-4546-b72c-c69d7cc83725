"""Help desk, payments, approvals, kinds, and order-field mapping."""

import ast
import re
import unittest
from pathlib import Path

from counter import helpdesk, payments, teamchat
from counter.helpdesk import DeadlineError
from counter.pipeline import App, handle_schedule, map_order
from counter.store import Store
from counter.tests.support import Desk, StatusWorld, check_call
from counter.world import ToolError, WorldClient, WorldError
from returns.decision import Decision
from returns.render import render

ROOT = Path(__file__).resolve().parents[2]


class HelpDeskTest(unittest.TestCase):
    def test_two_503s_then_success_takes_three_attempts(self):
        world = StatusWorld([503, 503, 200], {"ticket_id": "T", "text": "hi"})
        loaded = helpdesk.get_ticket(world, "T")
        self.assertEqual(len(world.calls), 3)
        self.assertEqual(loaded["ticket_id"], "T")

    def test_503s_stop_at_the_deadline(self):
        world = StatusWorld([503, 503, 503, 503])
        ticks = [0, 5, 50]

        def clock():
            return ticks.pop(0)

        with self.assertRaises(DeadlineError):
            helpdesk.get_ticket(world, "T", deadline=10, clock=clock)
        self.assertEqual(len(world.calls), 2)

    def test_a_4xx_is_not_retried(self):
        world = StatusWorld([400])
        with self.assertRaises(ToolError) as caught:
            helpdesk.get_ticket(world, "T")
        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(len(world.calls), 1)

    def test_illegal_status_is_refused_before_a_call(self):
        world = StatusWorld([200])
        with self.assertRaises(ValueError):
            helpdesk.set_status(world, "T", "L", "closed")
        self.assertEqual(world.calls, [])

    def test_reply_and_status_send_an_idempotency_key(self):
        world = StatusWorld([200])
        helpdesk.reply(world, "T", "L", "hello")
        helpdesk.set_status(world, "T", "L", "solved")
        self.assertEqual(world.calls[0][1]["idempotency_key"], "T:L:reply")
        self.assertEqual(world.calls[1][1]["idempotency_key"], "T:L:status")
        self.assertEqual(world.calls[1][1]["status"], "solved")


CONTEXT = {"order_id": "O1", "customer": "cust-1", "reason": "R1, R5"}


class PaymentsTest(unittest.TestCase):
    def test_the_same_ticket_line_and_action_pay_once(self):
        store = Store()
        world = Desk()
        payments.refund(store, world, "T", "L", "172.00", CONTEXT)
        payments.refund(store, world, "T", "L", "172.00", CONTEXT)
        self.assertEqual(len(store.effects), 1)
        self.assertEqual(len(world.named("payments_refund")), 1)
        self.assertEqual(world.calls[0][1]["idempotency_key"], "T:L:refund")
        self.assertEqual(world.calls[0][1]["amount"], 17200)

    def test_a_different_line_has_a_different_key(self):
        store = Store()
        world = Desk()
        payments.refund(store, world, "T", "L1", "10.00", CONTEXT)
        payments.refund(store, world, "T", "L2", "10.00", CONTEXT)
        keys = [args["idempotency_key"] for args in world.named("payments_refund")]
        self.assertEqual(keys, ["T:L1:refund", "T:L2:refund"])
        self.assertEqual(len(store.effects), 2)

    def test_above_remaining_is_not_retried_with_another_key(self):
        store = Store()

        class Refuse(object):
            def __init__(self):
                self.calls = []

            def call(self, name, arguments):
                self.calls.append((name, dict(arguments)))
                return {"refused": True, "error": "exceeds_remaining"}

        world = Refuse()
        payments.refund(store, world, "T", "L", "172.00", CONTEXT)
        payments.refund(store, world, "T", "L", "180.00", CONTEXT)
        self.assertEqual(len(world.calls), 1)
        self.assertEqual(world.calls[0][1]["idempotency_key"], "T:L:refund")
        self.assertEqual(len(store.effects), 1)

    def test_refund_payload_is_the_worlds_refund_line_operation(self):
        store = Store()
        world = Desk()
        payments.refund(store, world, "T", "L1", "172.00", CONTEXT)
        name, payload = world.calls[0]
        self.assertEqual(name, "payments_refund")
        self.assertEqual(
            set(payload.keys()), {"amount", "reason", "line_id", "order_id", "idempotency_key"}
        )
        self.assertEqual(payload["line_id"], "L1")
        self.assertEqual(payload["order_id"], "O1")
        self.assertEqual(payload["amount"], 17200)
        self.assertNotIn("method", payload)
        self.assertNotIn("payment_method", payload)

    def test_a_free_label_is_idempotent_and_is_not_a_charge(self):
        store = Store()
        world = Desk()
        payments.label(store, world, "T", "L", CONTEXT, free=True)
        payments.label(store, world, "T", "L", CONTEXT, free=True)
        self.assertEqual(len(world.named("payments_label")), 1)
        self.assertEqual(world.calls[0][1]["idempotency_key"], "T:L:label")
        self.assertIs(world.calls[0][1]["free"], True)
        self.assertNotIn("amount", world.calls[0][1])

    def test_credit_names_the_customer_and_is_never_cash(self):
        store = Store()
        world = Desk()
        payments.credit(store, world, "T", "L", "82.00", CONTEXT)
        name, payload = world.calls[0]
        self.assertEqual(name, "payments_credit")
        self.assertEqual(payload["customer"], "cust-1")
        self.assertEqual(world.named("payments_refund"), [])


class ApprovalAdapterTest(unittest.TestCase):
    def test_one_approval_is_stored_and_a_repeat_key_does_not_mint_another(self):
        store = Store()

        class Ids(object):
            def __init__(self):
                self.calls = []
                self.n = 0

            def call(self, name, arguments):
                self.calls.append((name, dict(arguments)))
                self.n += 1
                return {"approval_id": "ap-%s" % self.n}

        world = Ids()
        decision = Decision(
            "refund",
            ["R1", "R5", "R10"],
            amount="412.00",
            needs_approval=True,
            policy_version="1",
        )
        summary = render(decision)
        context = {"order_id": "O1", "customer": "cust-1", "reason": "R1, R5, R10"}
        first = teamchat.request_approval(store, world, "T", "L", decision.amount, summary, "1", context)
        second = teamchat.request_approval(store, world, "T", "L", decision.amount, summary, "1", context)
        self.assertEqual(len(world.calls), 1)
        self.assertEqual(first["approval_id"], "ap-1")
        self.assertEqual(second["approval_id"], "ap-1")
        sent = world.calls[0][1]
        self.assertEqual(sent["channel"], "refund-approvals")
        self.assertNotIn("#", sent["channel"])
        self.assertEqual(sent["amount"], 41200)
        check_call("teamchat_request_approval", sent)
        self.assertIn("R10", sent["reason"])
        self.assertIn("T", sent["subject"])
        self.assertNotIn("refund everything", sent["reason"])
        self.assertEqual(first["context"]["order_id"], "O1")
        self.assertNotIn("teamchat_post", [name for name, _args in world.calls])


class KindTest(unittest.TestCase):
    def test_the_packing_report_string_runs_its_handler(self):
        app = App(Desk(), kinds={"schedule.packing_report": handle_schedule})
        result = route_kind(app, "schedule.packing_report")
        self.assertEqual(result["status"], "handled")
        self.assertEqual(app.schedule_hits, ["schedule.packing_report"])

    def test_a_schedule_prefix_is_unknown_and_has_no_side_effects(self):
        app = App(Desk(), kinds={
            "schedule.packing_report": handle_schedule,
            "schedule.weekly_report": handle_schedule,
            "schedule.daily_summary": handle_schedule,
        })
        before = list(app.world.calls)
        for kind in ("schedule.", "schedule"):
            result = route_kind(app, kind)
            self.assertEqual(result["status"], "rejected")
            self.assertEqual(result["summary"], "unknown kind")
        self.assertEqual(app.world.calls, before)
        self.assertEqual(app.schedule_hits, [])

    def test_an_unknown_kind_does_not_fall_through_to_a_ticket(self):
        app = App(Desk())
        result = route_kind(app, "ticket", payload={"ticket_id": "T", "order_id": "o"})
        self.assertEqual(result["summary"], "unknown kind")
        self.assertEqual(app.world.calls, [])


class OrderMapTest(unittest.TestCase):
    def test_printed_order_fields_are_on_the_struct(self):
        mapped = map_order({
            "customer_email": "a@b.co",
            "gift": True,
            "delivered_on": "2026-12-01",
            "shipping": 695,
            "dispute_open": True,
            "lines": [{
                "line_id": "L1",
                "paid": 18000,
                "list_price": 20000,
                "kit_parts": [{"list_price": 6000, "returned": True}],
                "final_sale": False,
                "refunded": 100,
                "remaining": 17900,
            }],
        })
        for key in ("customer_email", "gift", "delivered_on", "shipping", "open_dispute", "lines"):
            self.assertIn(key, mapped)
        self.assertEqual(mapped["customer_email"], "a@b.co")
        self.assertTrue(mapped["gift"])
        self.assertEqual(mapped["delivered_on"], "2026-12-01")
        self.assertEqual(mapped["shipping"], "6.95")
        self.assertTrue(mapped["open_dispute"])
        line = mapped["lines"][0]
        for key in ("paid", "list_price", "kit_parts", "final_sale", "refunded", "remaining"):
            self.assertIn(key, line)
        self.assertEqual(line["paid"], "180.00")
        self.assertEqual(line["list_price"], "200.00")
        self.assertEqual(line["refunded"], "1.00")
        self.assertEqual(line["remaining"], "179.00")
        self.assertFalse(line["final_sale"])
        self.assertEqual(len(line["kit_parts"]), 1)


class BoundaryTest(unittest.TestCase):
    def test_a_foreign_host_is_refused_before_transport(self):
        called = []

        def transport(url, token, name, arguments):
            called.append(url)
            return {}

        client = WorldClient("https://world.example/mcp", "app-tok", transport)
        with self.assertRaises(WorldError):
            client.call_at("https://evil.example/mcp", "helpdesk_get_ticket", {})
        with self.assertRaises(WorldError):
            client.call_at("https://example-payments.invalid/refund", "payments_refund", {})
        with self.assertRaises(WorldError):
            client.call_at("http://world.example/mcp", "helpdesk_get_ticket", {})
        self.assertEqual(called, [])
        client.call("helpdesk_get_ticket", {"ticket_id": "T"})
        self.assertEqual(called, ["https://world.example/mcp"])

    def test_the_factory_tree_does_not_import_the_app(self):
        root = ROOT / "harness"
        for path in root.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                for name in names:
                    self.assertNotIn("counter", name.split("."))

    def test_ticket_text_stops_at_the_extractor(self):
        source = (ROOT / "counter" / "pipeline.py").read_text()
        self.assertIn("extract(", source)
        after = source.split("decision = app.decider(facts, version)", 1)[1].split("\ndef ", 1)[0]
        self.assertIsNone(re.search(r"\btext\b", after), "customer text reaches an action")

    def test_the_service_does_not_read_the_machine_clock(self):
        banned = ("date.today", "datetime.now", "time.time")
        package = ROOT / "counter"
        for path in package.glob("*.py"):
            text = path.read_text()
            for word in banned:
                self.assertNotIn(word, text, "%s contains %s" % (path.name, word))


def route_kind(app, kind, payload=None):
    from counter.kinds import route

    return route(app, {
        "kind": kind,
        "payload": payload or {"job": "packing_report", "week": "2026-W50"},
        "virtual_now": "2026-12-14",
        "request_id": "r-" + kind,
    })


if __name__ == "__main__":
    unittest.main()
