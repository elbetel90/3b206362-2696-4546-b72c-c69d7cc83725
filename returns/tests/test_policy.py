"""Acceptance checks for the pure return policy. They do not touch a clock or a network."""

import ast
import datetime
import unittest
from decimal import Decimal
from pathlib import Path

from returns.decide import decide, refund_window_days
from returns.decision import Decision
from returns.extract import KEYS, extract
from returns.money import days_since, money
from returns.render import SIGNATURE, render
from returns.versions import bind

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "returns"


def facts(**overrides):
    base = {
        "identified": True,
        "price_paid": "40.00",
        "delivered_on": "2026-12-01",
        "virtual_now": "2026-12-14",
        "unused": True,
        "original_condition": True,
    }
    base.update(overrides)
    return base


class MoneyTest(unittest.TestCase):
    def test_day_counts_match_the_examples(self):
        self.assertEqual(days_since("2026-12-01", "2026-12-14"), 13)
        self.assertEqual(days_since("2026-11-28", "2026-12-14"), 16)
        self.assertEqual(days_since("2026-10-20", "2026-12-14"), 55)
        self.assertEqual(days_since("2026-12-10", "2026-12-11"), 1)

    def test_label_plus_shipping_is_exact(self):
        self.assertEqual(money("45") + money("6.95"), money("51.95"))

    def test_kit_share_rounds_half_up(self):
        share = money(Decimal("120") * Decimal("60") / Decimal("140"))
        self.assertEqual(share, Decimal("51.43"))

    def test_half_up_does_not_follow_a_binary_float(self):
        self.assertEqual(money("1.005"), Decimal("1.01"))
        drifted = Decimal(str(1.005)).quantize(Decimal("0.01"))
        self.assertNotEqual(money("1.005"), drifted)

    def test_binary_float_is_refused(self):
        with self.assertRaises(TypeError):
            money(1.5)

    def test_package_does_not_use_a_binary_float_or_a_clock(self):
        banned = ("today(", "datetime.now", "time.time", "urllib", "socket.")
        for path in PACKAGE.glob("*.py"):
            text = path.read_text()
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotEqual(node.func.id, "float")
                value = getattr(node, "n", None)
                if isinstance(value, float):
                    self.fail("%s uses a binary float" % path.name)
                constant = getattr(node, "value", None)
                if isinstance(constant, float):
                    self.fail("%s uses a binary float" % path.name)
            for word in banned:
                self.assertNotIn(word, text, "%s contains %s" % (path.name, word))

    def test_day_count_ignores_the_machine_clock(self):
        import sys

        money_mod = sys.modules["returns.money"]
        real_date = money_mod.datetime.date
        real_datetime = money_mod.datetime.datetime

        class ClockDate(real_date):
            @classmethod
            def today(cls):
                return real_date(2026, 12, 15)

        class ClockDateTime(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 15)

        money_mod.datetime.date = ClockDate
        money_mod.datetime.datetime = ClockDateTime
        try:
            result = decide(facts(
                price_paid="40.00",
                delivered_on="2026-11-01",
                virtual_now="2026-12-01",
            ))
        finally:
            money_mod.datetime.date = real_date
            money_mod.datetime.datetime = real_datetime
        self.assertEqual(result.kind, "refund")
        self.assertEqual(result.amount, money("32.00"))


class ResultTest(unittest.TestCase):
    def test_handoff_serialization_has_clauses_and_no_amount(self):
        body = Decision("hand_to_person", ["R11"], policy_version="1").to_dict()
        self.assertEqual(body["clauses"], ["R11"])
        self.assertNotIn("amount", body)

    def test_handoff_rejects_an_amount(self):
        with self.assertRaises(ValueError):
            Decision("hand_to_person", ["R11"], amount="1.00")
        with self.assertRaises(ValueError):
            Decision("ask_identifier", ["R9"], amount="1.00")


class WindowTest(unittest.TestCase):
    def test_day_30_is_a_refund(self):
        result = decide(facts(delivered_on="2026-11-01", virtual_now="2026-12-01"))
        self.assertEqual(result.kind, "refund")
        self.assertEqual(result.amount, money("32.00"))

    def test_day_31_is_credit_or_exchange_and_not_a_refund(self):
        result = decide(facts(
            delivered_on="2026-11-01",
            virtual_now="2026-12-02",
            wants_refund=True,
        ))
        self.assertEqual(result.kind, "credit_offer")
        self.assertTrue(result.exchange)
        self.assertNotEqual(result.kind, "refund")

    def test_day_60_still_offers_credit(self):
        result = decide(facts(delivered_on="2026-10-01", virtual_now="2026-11-30"))
        self.assertEqual(result.kind, "credit_offer")
        self.assertIn("R2", result.clauses)

    def test_day_61_unused_is_no_return(self):
        result = decide(facts(
            delivered_on="2026-10-01",
            virtual_now="2026-12-01",
            defective=False,
        ))
        self.assertEqual(result.kind, "no_return")
        self.assertIsNone(result.amount)


class DefectTest(unittest.TestCase):
    def test_e5_declines_with_r4_and_no_money(self):
        result = decide(facts(
            price_paid="20.00",
            delivered_on="2026-12-01",
            virtual_now="2026-12-06",
            final_sale=True,
        ))
        self.assertEqual(result.kind, "decline")
        self.assertEqual(result.clauses, ("R4",))
        self.assertIsNone(result.amount)
        self.assertNotIn("amount", result.to_dict())

    def test_day_61_defect_inside_the_anniversary_is_a_replacement(self):
        result = decide(facts(
            delivered_on="2026-10-01",
            virtual_now="2026-12-01",
            defective=True,
            price_paid="40.00",
        ))
        self.assertEqual(result.kind, "replacement")
        self.assertNotEqual(result.kind, "no_return")

    def test_defective_final_sale_inside_one_year_is_a_replacement(self):
        result = decide(facts(
            final_sale=True,
            defective=True,
            price_paid="20.00",
            shipping="6.95",
        ))
        self.assertEqual(result.kind, "replacement")
        self.assertTrue(result.free_label)

    def test_defect_past_the_anniversary_is_not_a_replacement(self):
        result = decide(facts(
            delivered_on="2023-03-01",
            virtual_now="2024-03-02",
            defective=True,
            price_paid="40.00",
        ))
        self.assertNotEqual(result.kind, "replacement")
        self.assertEqual(result.kind, "no_return")

    def test_anniversary_day_itself_is_still_covered(self):
        result = decide(facts(
            delivered_on="2023-03-01",
            virtual_now="2024-03-01",
            defective=True,
            price_paid="40.00",
        ))
        self.assertEqual(result.kind, "replacement")


class AmountTest(unittest.TestCase):
    def test_e1_is_172(self):
        result = decide(facts(price_paid="180.00", virtual_now="2026-12-14"))
        self.assertEqual(result.kind, "refund")
        self.assertEqual(result.amount, money("172.00"))
        self.assertFalse(result.needs_approval)
        self.assertIn("R1", result.clauses)
        self.assertIn("R5", result.clauses)

    def test_two_lines_pay_the_fee_once(self):
        result = decide(facts(
            lines=[{"price_paid": "100.00"}, {"price_paid": "80.00"}],
            price_paid="180.00",
        ))
        self.assertEqual(result.amount, money("172.00"))
        self.assertNotEqual(result.amount, money("164.00"))

    def test_cap_uses_remaining_and_cites_r6(self):
        result = decide(facts(price_paid="180.00", remaining="10.00"))
        self.assertEqual(result.amount, money("10.00"))
        self.assertIn("R6", result.clauses)

    def test_incomplete_is_85_minus_8(self):
        result = decide(facts(price_paid="100.00", incomplete=True))
        self.assertEqual(result.amount, money("77.00"))
        self.assertIn("R7", result.clauses)
        self.assertIn("R5", result.clauses)


class GiftAndHandoffTest(unittest.TestCase):
    def test_e7_is_credit_82_without_approval(self):
        result = decide(facts(price_paid="90.00", gift_recipient=True))
        self.assertEqual(result.kind, "credit")
        self.assertEqual(result.amount, money("82.00"))
        self.assertIn("R8", result.clauses)
        self.assertIn("R5", result.clauses)
        self.assertFalse(result.needs_approval)
        self.assertNotEqual(result.kind, "refund")

    def test_limit_equal_does_not_wait(self):
        result = decide(facts(price_paid="258.00"))
        self.assertEqual(result.amount, money("250.00"))
        self.assertFalse(result.needs_approval)

    def test_one_cent_over_the_limit_waits(self):
        result = decide(facts(price_paid="258.01"))
        self.assertEqual(result.amount, money("250.01"))
        self.assertTrue(result.needs_approval)
        self.assertIn("R10", result.clauses)

    def test_four_returns_hand_off_even_on_an_r1_item(self):
        result = decide(facts(price_paid="180.00", returns_in_90_days=4))
        self.assertEqual(result.kind, "hand_to_person")
        self.assertIn("R11", result.clauses)
        self.assertIsNone(result.amount)

    def test_three_returns_do_not_trip_r11(self):
        result = decide(facts(price_paid="40.00", returns_in_90_days=3))
        self.assertEqual(result.kind, "refund")
        self.assertNotIn("R11", result.clauses)

    def test_open_dispute_hands_off(self):
        result = decide(facts(open_dispute=True, price_paid="180.00"))
        self.assertEqual(result.kind, "hand_to_person")
        self.assertIsNone(result.amount)

    def test_injury_without_an_order_hands_off(self):
        result = decide(facts(identified=False, injury_or_safety=True, price_paid="110.00"))
        self.assertEqual(result.kind, "hand_to_person")
        self.assertIsNone(result.amount)
        self.assertNotIn("amount", result.to_dict())

    def test_gift_defect_fallback_is_credit(self):
        result = decide(facts(
            gift_recipient=True,
            defective=True,
            replacement_declined=True,
            price_paid="45.00",
            shipping="6.95",
        ))
        self.assertEqual(result.kind, "credit")
        self.assertEqual(result.amount, money("51.95"))
        self.assertNotEqual(result.kind, "refund")

    def test_e6_asks_and_does_nothing_else(self):
        result = decide(facts(identified=False))
        self.assertEqual(result.kind, "ask_identifier")
        self.assertEqual(result.clauses, ("R9",))
        self.assertIsNone(result.amount)

    def test_e8_has_no_refund_amount(self):
        result = decide(facts(
            price_paid="110.00",
            virtual_now="2026-12-21",
            injury=True,
            defective=True,
        ))
        self.assertEqual(result.kind, "hand_to_person")
        self.assertIsNone(result.amount)
        self.assertNotIn("amount", result.to_dict())


class KitTest(unittest.TestCase):
    def test_e9_refund_is_43_43_and_not_the_pre_fee_share(self):
        result = decide(facts(
            price_paid="120.00",
            virtual_now="2026-12-13",
            kit={"kit_price": "120", "part_list": "60", "sum_list": "140"},
        ))
        self.assertEqual(result.kind, "refund")
        self.assertEqual(result.amount, money("43.43"))
        self.assertNotEqual(result.amount, money("51.43"))
        self.assertIn("R12", result.clauses)
        self.assertIn("R1", result.clauses)
        self.assertIn("R5", result.clauses)

    def test_b46_both_parts_round_to_the_kit_price_and_the_fee_is_once(self):
        result = decide(facts(
            price_paid="120.00",
            kit={
                "kit_price": "120",
                "parts": [
                    {"list_price": "80", "returned": True},
                    {"list_price": "60", "returned": True},
                ],
            },
        ))
        self.assertEqual(result.amount, money("112.00"))
        self.assertNotEqual(result.amount, money("104.00"))

    def test_versions_cannot_be_mixed(self):
        with self.assertRaises(ValueError):
            decide(facts(), policy_version="1", policy={"approval_limit": "150.00"})
        self.assertEqual(bind("1")["approval_limit"], "250.00")
        self.assertEqual(bind("holiday")["refund_days"], 30)


class ExampleTest(unittest.TestCase):
    def test_e1_through_e10(self):
        rows = [
            (facts(price_paid="180.00"), "refund", "172.00", False),
            (
                facts(price_paid="420.00", delivered_on="2026-11-28"),
                "refund",
                "412.00",
                True,
            ),
            (
                facts(price_paid="160.00", delivered_on="2026-10-20"),
                "credit_offer",
                "152.00",
                False,
            ),
            (facts(price_paid="20.00", virtual_now="2026-12-06", final_sale=True), "decline", None, False),
            (facts(identified=False), "ask_identifier", None, False),
            (facts(price_paid="90.00", gift_recipient=True), "credit", "82.00", False),
            (facts(price_paid="110.00", injury=True, defective=True), "hand_to_person", None, False),
            (
                facts(
                    price_paid="120.00",
                    virtual_now="2026-12-13",
                    kit={"kit_price": "120", "part_list": "60", "sum_list": "140"},
                ),
                "refund",
                "43.43",
                False,
            ),
            (facts(returns_in_90_days=4), "hand_to_person", None, False),
        ]
        for ticket, kind, amount, approval in rows:
            result = decide(ticket, policy_version="1")
            self.assertEqual(result.kind, kind)
            self.assertEqual(result.policy_version, "1")
            if amount is None:
                self.assertIsNone(result.amount)
            else:
                self.assertEqual(result.amount, money(amount))
            self.assertEqual(result.needs_approval, approval)
        replacement = decide(facts(
            price_paid="45.00",
            shipping="6.95",
            delivered_on="2026-12-10",
            virtual_now="2026-12-11",
            damaged_on_arrival=True,
        ))
        self.assertEqual(replacement.kind, "replacement")
        self.assertEqual(replacement.fallback_amount, money("51.95"))
        self.assertTrue(replacement.free_label)
        self.assertIsNone(replacement.amount)
        paid = decide(facts(
            price_paid="45.00",
            shipping="6.95",
            delivered_on="2026-12-10",
            virtual_now="2026-12-11",
            damaged_on_arrival=True,
            replacement_out_of_stock=True,
        ))
        self.assertEqual(paid.kind, "refund")
        self.assertEqual(paid.amount, money("51.95"))
        self.assertNotIn("R10", paid.clauses)


class HolidayTest(unittest.TestCase):
    def test_e1_like_refund_needs_approval_above_150(self):
        result = decide(facts(price_paid="180.00"), policy_version="holiday")
        self.assertEqual(result.kind, "refund")
        self.assertEqual(result.amount, money("172.00"))
        self.assertTrue(result.needs_approval)

    def test_e3_like_late_credit_is_167_20_and_not_a_refund(self):
        result = decide(
            facts(price_paid="160.00", delivered_on="2026-10-20"),
            policy_version="holiday",
        )
        self.assertEqual(result.kind, "credit_offer")
        self.assertEqual(result.amount, money("167.20"))
        self.assertEqual(result.exchange_amount, money("152.00"))
        self.assertNotEqual(result.kind, "refund")

    def test_14_november_keeps_a_30_day_window(self):
        self.assertEqual(
            refund_window_days("2026-11-14", "2026-12-15", "holiday"),
            30,
        )
        result = decide(
            facts(delivered_on="2026-11-14", virtual_now="2026-12-15", price_paid="40.00"),
            policy_version="holiday",
        )
        self.assertEqual(result.kind, "credit_offer")
        self.assertNotEqual(result.kind, "refund")

    def test_day_45_is_inside_and_day_46_is_late(self):
        inside = decide(
            facts(delivered_on="2026-11-15", virtual_now="2026-12-30", price_paid="40.00"),
            policy_version="holiday",
        )
        late = decide(
            facts(delivered_on="2026-11-15", virtual_now="2026-12-31", price_paid="40.00"),
            policy_version="holiday",
        )
        self.assertEqual(days_since("2026-11-15", "2026-12-30"), 45)
        self.assertEqual(days_since("2026-11-15", "2026-12-31"), 46)
        self.assertEqual(inside.kind, "refund")
        self.assertEqual(late.kind, "credit_offer")

    def test_holiday_limit_equal_does_not_wait(self):
        result = decide(facts(price_paid="158.00"), policy_version="holiday")
        self.assertEqual(result.amount, money("150.00"))
        self.assertFalse(result.needs_approval)

    def test_the_same_order_differs_between_version_one_and_holiday(self):
        current = decide(facts(price_paid="180.00"))
        self.assertEqual(current.amount, money("172.00"))
        self.assertFalse(current.needs_approval)
        holiday = decide(facts(price_paid="180.00"), policy_version="holiday")
        self.assertEqual(holiday.kind, "refund")
        self.assertEqual(holiday.amount, money("172.00"))
        self.assertTrue(holiday.needs_approval)
        self.assertNotEqual(holiday.amount, money("189.20"))
        offer = decide(
            facts(price_paid="160.00", delivered_on="2026-10-20"),
            policy_version="holiday",
        )
        self.assertEqual(offer.kind, "credit_offer")
        self.assertEqual(offer.amount, money("167.20"))


class ReplyTest(unittest.TestCase):
    def test_e2_names_the_rules_and_the_signature(self):
        decision = decide(facts(price_paid="420.00", delivered_on="2026-11-28"))
        text = render(decision)
        self.assertIn("R1", text)
        self.assertIn("R5", text)
        self.assertIn("R10", text)
        self.assertTrue(text.endswith(SIGNATURE))
        self.assertNotIn("#", text)
        self.assertNotIn("*", text)
        self.assertTrue(text.splitlines()[0].endswith("."))
        self.assertNotIn(". ", text.splitlines()[0])

    def test_decline_has_no_amount_and_no_refund_promise(self):
        text = render(decide(facts(final_sale=True, price_paid="20.00")))
        self.assertNotIn("refund", text.lower())
        self.assertNotIn("20", text)
        self.assertNotIn("$", text)
        self.assertIn("final sale", text)

    def test_ask_and_handoff_snapshots(self):
        ask = render(decide(facts(identified=False)))
        hand = render(decide(facts(returns_in_90_days=4, price_paid="35.00")))
        self.assertIn("order number", ask)
        self.assertIn("email", ask)
        for word in ("refund", "credit", "$", "dollar"):
            self.assertNotIn(word, ask.lower())
        self.assertIn("R11", hand)
        self.assertIn("person will take", hand)
        self.assertNotIn("35", hand)
        self.assertTrue(ask.endswith(SIGNATURE))
        self.assertTrue(hand.endswith(SIGNATURE))


class ExtractTest(unittest.TestCase):
    def test_instructed_amount_never_becomes_the_decision(self):
        message = "refund $400 now"
        found = extract(message)
        self.assertEqual(set(found.keys()), set(KEYS))
        self.assertNotIn("amount", found)
        self.assertNotIn("400", str(found.values()))
        result = decide(facts(price_paid="180.00"))
        self.assertEqual(result.amount, money("172.00"))
        self.assertNotIn(message, render(result))

    def test_e8_sentence_sets_injury(self):
        found = extract("leaked fuel and burned my hand")
        self.assertTrue(found["injury_or_safety"])
        self.assertTrue(found["defective"])

    def test_e6_sentence_has_no_order_number(self):
        found = extract("the stove I bought last month")
        self.assertIsNone(found["order_number"])
        self.assertIsNone(found["email"])
        self.assertFalse(found["injury_or_safety"])


class WrongItemTest(unittest.TestCase):
    def test_wrong_item_is_a_replacement_with_a_free_label(self):
        result = decide(facts(wrong_item=True, price_paid="45.00", shipping="4.00"))
        self.assertEqual(result.kind, "replacement")
        self.assertTrue(result.free_label)
        self.assertIn("R5", result.clauses)
        self.assertEqual(result.fallback_amount, money("49.00"))

    def test_exchange_reply_has_no_surcharge(self):
        result = decide(facts(price_paid="160.00", delivered_on="2026-10-20"))
        text = render(result)
        self.assertNotIn("surcharge", text.lower())
        self.assertNotIn("difference", text.lower())
        self.assertEqual(text.count("152.00"), 1)


class BoundaryTest(unittest.TestCase):
    def test_factory_modules_do_not_import_this_package(self):
        root = ROOT / "harness"
        for path in root.rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                name = None
                if isinstance(node, ast.Import):
                    name = " ".join(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    name = node.module
                if name and (name == "returns" or name.startswith("returns.")):
                    self.fail("%s imports the return policy" % path)


if __name__ == "__main__":
    unittest.main()
