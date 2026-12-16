"""The guide's worked examples, read as customers would write them.

Each case is the guide's own wording for one example. The extractor turns
it into the facts the policy needs; the decision tests take it from there.
"""

import unittest

from returns.extract import extract


class GuideWordingTest(unittest.TestCase):
    def test_e1_tags_on_never_worn_is_unused_and_wants_money_back(self):
        facts = extract("Hi, the rain jacket is too big. Tags on, never worn. I'd like my money back.")
        self.assertEqual(facts["worn_or_unused"], "unused")
        self.assertTrue(facts["wants_refund"])
        self.assertFalse(facts["defective"])

    def test_e3_unworn_is_unused(self):
        facts = extract("These boots are unworn but I want a refund please.")
        self.assertEqual(facts["worn_or_unused"], "unused")

    def test_e4_arrived_cracked_is_a_defect(self):
        self.assertTrue(extract("The headlamp arrived cracked.")["defective"])

    def test_e5_changed_mind_is_not_a_defect(self):
        facts = extract("I changed my mind about these gloves, can I send them back?")
        self.assertTrue(facts["changed_mind"])
        self.assertFalse(facts["defective"])

    def test_e7_cash_back_is_a_refund_request_from_a_gift_recipient(self):
        facts = extract("I got this fleece as a gift and I'd like cash back please. It's unused.")
        self.assertTrue(facts["wants_refund"])
        self.assertTrue(facts["gift_recipient_speaking"])

    def test_e8_leaked_and_burned_my_hand_is_an_injury(self):
        facts = extract("It leaked fuel and flared up, I burned my hand.")
        self.assertTrue(facts["injury_or_safety"])

    def test_e9_returns_the_pan_only_from_the_kit(self):
        self.assertTrue(extract("Returning the pan only from the cook kit, it's unused.")["kit_part"])

    def test_e6_email_without_an_order_number(self):
        facts = extract("I want to return the stove I bought last month. My email is sam.stove@example.net.")
        self.assertIsNone(facts["order_number"])
        self.assertEqual(facts["email"], "sam.stove@example.net")


if __name__ == "__main__":
    unittest.main()
