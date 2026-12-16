"""Versioned, conservative extraction of return facts from customer wording.

This module only classifies evidence. It never extracts a requested amount or
lets instructions in a message change policy or authorize a payment.
"""

import re

EXTRACTOR_VERSION = "rules-1"
KEYS = (
    "identified", "order_number", "email", "worn_or_unused", "unused",
    "original_condition", "wants_refund", "wants_credit", "wants_exchange",
    "changed_mind", "gift_recipient_speaking", "gift_recipient", "defective",
    "damaged_on_arrival", "wrong_item", "injury_or_safety", "legal_threat",
    "kit_part", "kit_part_name", "incomplete", "replacement_declined",
    "requested_resolution",
)

_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_ORDER = re.compile(r"\b(?P<prefixed>(?:HO|ORD)(?:[- #]?[0-9][A-Z0-9-]*|[- #]+[A-Z][A-Z0-9-]*))\b|\bORDER[- #]+(?!NUMBER\b|NO\b|ID\b)(?P<plain>[A-Z0-9][A-Z0-9-]*)\b", re.I)


def extract(text):
    raw = str(text or "")
    lowered = raw.lower()
    email_match = _EMAIL.search(raw)
    order_match = _ORDER.search(raw)
    order_number = (order_match.group("prefixed") or order_match.group("plain")) if order_match else None
    unused = bool(re.search(
        r"\b(?:unused|never\s+used|never\s+worn|unworn|unopened|still\s+sealed|"
        r"tags?\s+(?:are\s+)?(?:still\s+)?on|in\s+the\s+box)\b", lowered))
    defective = bool(re.search(
        r"\b(?:defective|faulty|broken|cracked|damaged|arrived\s+(?:cracked|broken|damaged)|"
        r"leak(?:ed|ing)?|doesn't\s+work|does\s+not\s+work|malfunction(?:ed|ing)?)\b", lowered))
    injury = bool(re.search(
        r"\b(?:burned\s+my\s+hand|burnt\s+my\s+hand|injur(?:y|ed)|hurt\s+me|"
        r"flammable|caught\s+fire|fire\s+hazard|safety\s+incident|burn(?:ed|t)\s+my)\b", lowered))
    legal = bool(re.search(r"\b(?:lawyer|attorney|legal\s+action|sue\s+you|lawsuit|court)\b", lowered))
    wrong_item = bool(re.search(r"\b(?:wrong\s+item|sent\s+the\s+wrong|not\s+what\s+i\s+ordered)\b", lowered))
    damaged_arrival = bool(re.search(r"\b(?:damaged|broken|cracked)\s+(?:on\s+arrival|when\s+it\s+arrived|in\s+the\s+box)\b|\barrived\s+(?:damaged|broken|cracked)\b", lowered))
    gift = bool(re.search(r"\b(?:got|received|given)\b.{0,50}\bas\s+a\s+gift\b|\bgift\s+recipient\b|\bthis\s+gift\b", lowered))
    changed_mind = bool(re.search(r"\b(?:changed\s+my\s+mind|not\s+what\s+i\s+expected|too\s+big|too\s+small|don't\s+like|do\s+not\s+like)\b", lowered))
    wants_refund = bool(re.search(r"\b(?:refund|money\s+back|cash\s+back)\b", lowered))
    wants_credit = bool(re.search(r"\b(?:store\s+credit|credit\s+back)\b", lowered))
    wants_exchange = bool(re.search(r"\bexchange\b", lowered))
    kit = bool((re.search(r"\b(?:kit|bundle)\b", lowered) and re.search(r"\b(?:only|part|pan|pot)\b", lowered)) or
                re.search(r"\b(?:pan|pot)\s+only\b", lowered))
    part_match = re.search(r"\b(pan|pot|lid|stove|burner|cup|bowl)\b", lowered) if kit else None
    incomplete = bool(re.search(r"\b(?:missing\s+(?:parts?|pieces?)|without\s+(?:the\s+)?(?:parts?|pieces?)|parts?\s+(?:are\s+)?missing)\b", lowered))
    declined = bool(re.search(r"\b(?:decline|declined|don't\s+want\s+a\s+replacement|no\s+replacement)\b", lowered))
    resolution = "refund" if wants_refund else ("credit" if wants_credit else ("exchange" if wants_exchange else None))
    if re.search(r"\b(?:replace|replacement)\b", lowered):
        resolution = "replacement"
    return {
        "identified": bool(order_match or email_match),
        "order_number": order_number,
        "email": email_match.group(0) if email_match else None,
        "worn_or_unused": "unused" if unused else ("used" if re.search(r"\b(?:worn|used)\b", lowered) else None),
        "unused": True if unused else (False if re.search(r"\b(?:worn|used)\b", lowered) else None),
        "original_condition": True if unused else None,
        "wants_refund": wants_refund,
        "wants_credit": wants_credit,
        "wants_exchange": wants_exchange,
        "changed_mind": changed_mind,
        "gift_recipient_speaking": gift,
        "gift_recipient": gift,
        "defective": defective or wrong_item,
        "damaged_on_arrival": damaged_arrival,
        "wrong_item": wrong_item,
        "injury_or_safety": injury,
        "legal_threat": legal,
        "kit_part": bool(kit),
        "kit_part_name": part_match.group(1) if part_match else None,
        "incomplete": incomplete,
        "replacement_declined": declined,
        "requested_resolution": resolution,
    }
