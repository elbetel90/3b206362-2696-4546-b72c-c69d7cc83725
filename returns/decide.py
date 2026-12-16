"""Pure, deterministic implementation of the Halden Trail return rules."""

from decimal import Decimal

from .decision import Decision
from .money import anniversary, days_since, money
from .versions import bind

LABEL_FEE = money("8.00")
ZERO = money("0.00")


def refund_window_days(delivered_on, virtual_now, policy_version="1"):
    policy = bind(policy_version)
    if policy_version != "holiday":
        return policy["refund_days"]
    # The marked holiday default is the inclusive Nov 15-Dec 31 window
    # in the season containing virtual_now.
    today = _date(virtual_now)
    delivered = _date(delivered_on)
    season_year = today.year if (today.month, today.day) >= (11, 15) else today.year - 1
    if delivered.year == season_year and (11, 15) <= (delivered.month, delivered.day) <= (12, 31):
        return policy["holiday_refund_days"]
    return policy["refund_days"]


def decide(facts, policy_version="1", policy=None):
    """Return an auditable decision from structured facts (never customer prose)."""
    version = str(policy_version or "1")
    bound = bind(version)
    if policy is not None:
        supplied = dict(policy)
        if any(key in bound and supplied[key] != bound[key] for key in supplied):
            raise ValueError("policy values cannot be mixed with a bound version")

    facts = dict(facts or {})
    # R11 precedes identification and every money decision.
    injury = bool(facts.get("injury_or_safety") or facts.get("injury") or facts.get("safety_incident"))
    legal = bool(facts.get("legal_threat"))
    if injury or legal:
        return Decision("hand_to_person", ["R11"], policy_version=version)
    if not facts.get("identified", True):
        return Decision("ask_identifier", ["R9"], policy_version=version)
    if (facts.get("open_dispute") or facts.get("dispute_open") or
            _int(facts.get("returns_in_90_days", 0)) > 3):
        return Decision("hand_to_person", ["R11"], policy_version=version)

    delivered = facts.get("delivered_on")
    today = facts.get("virtual_now")
    age = None
    if delivered and today:
        age = days_since(delivered, today)

    defective = bool(facts.get("defective") or facts.get("damaged_on_arrival") or facts.get("wrong_item"))
    defect_in_window = False
    if defective and delivered and today:
        defect_in_window = _date(today) <= anniversary(delivered) and age is not None and age >= 0

    final_sale = bool(facts.get("final_sale"))
    if final_sale and not (defective and defect_in_window):
        return Decision("decline", ["R4"], policy_version=version)

    # Covered errors/defects are offered as a replacement first, unless it was
    # declined or the world reports it out of stock.
    error_return = defective
    if defective and defect_in_window:
        base = _base_amount(facts)
        if facts.get("incomplete") or facts.get("missing_parts"):
            base = money(base * Decimal("0.85"))
        shipping = _amount(facts.get("shipping", "0"))
        item_amount, fallback_capped = _cap(base, facts, base)
        shipping_remaining = _amount(facts.get("shipping_remaining", shipping))
        fallback = item_amount + min(shipping, shipping_remaining)
        clauses = ["R3", "R5"]
        if facts.get("kit"):
            clauses.append("R12")
        if facts.get("incomplete") or facts.get("missing_parts"):
            clauses.append("R7")
        if final_sale:
            clauses.append("R4")
        gift = bool(facts.get("gift_recipient") or facts.get("gift_recipient_speaking") or facts.get("gift"))
        declined = bool(facts.get("replacement_declined") or facts.get("replacement_out_of_stock"))
        if not declined:
            return Decision("replacement", clauses, fallback_amount=fallback,
                            free_label=True, policy_version=version)
        amount = fallback
        cap_hit = fallback_capped
        if cap_hit:
            clauses.append("R6")
        if gift:
            clauses.append("R8")
            return _money_decision("credit", amount, clauses, facts, bound, version)
        return _money_decision("refund", amount, clauses, facts, bound, version)

    # Only unused items in original condition qualify for the ordinary R1 path.
    # Never turn missing condition or date evidence into a refund or a decline.
    unused = facts.get("unused")
    wear = facts.get("worn_or_unused")
    if unused is None and wear is not None:
        unused = wear == "unused"
    original = facts.get("original_condition")

    if age is None or age < 0:
        return Decision("ask_facts", ["R1"], policy_version=version)

    # R1 is inclusive: delivery is day zero and day 30 is in the window.
    window = refund_window_days(delivered, today, version)
    if unused is False or original is False:
        clause = "R2" if age > window else "R1"
        return Decision("no_return", [clause], policy_version=version)
    if 0 <= age <= window:
        # R12 itself defines the returned kit-part amount; kit facts therefore
        # supply the eligibility evidence for that specific path.
        if (unused is None or original is None) and not facts.get("kit"):
            return Decision("ask_facts", ["R1"], policy_version=version)
        kind = "credit" if (facts.get("gift_recipient") or facts.get("gift_recipient_speaking") or facts.get("gift")) else "refund"
        clauses = ["R1"]
        amount, arithmetic_clauses = _ordinary_amount(facts, error_return=False)
        clauses.extend(arithmetic_clauses)
        if kind == "credit":
            clauses.append("R8")
        amount, cap_hit = _cap(amount, facts, _base_amount(facts))
        if cap_hit:
            clauses.append("R6")
        return _money_decision(kind, amount, clauses, facts, bound, version)

    # The recorded answer for R2 is incomplete. The acceptance examples and
    # marked default implement a 60-day store-credit/exchange offer, not payment.
    if age is not None and window < age <= bound["late_days"]:
        clauses = ["R2"]
        if ((facts.get("wants_credit") or facts.get("requested_resolution") == "credit") and
                (unused is None or original is None) and not facts.get("kit")):
            return Decision("ask_facts", clauses, policy_version=version)
        exchange_amount, arithmetic_clauses = _ordinary_amount(facts, error_return=False)
        clauses.extend(arithmetic_clauses)
        exchange_amount, exchange_cap = _cap(exchange_amount, facts, _base_amount(facts))
        if exchange_cap:
            clauses.append("R6")
        credit_offer_amount = money(exchange_amount * Decimal(bound["late_credit_bonus"]))
        gift = bool(facts.get("gift_recipient") or facts.get("gift_recipient_speaking") or facts.get("gift"))
        if facts.get("wants_credit") or (gift and facts.get("requested_resolution") == "credit"):
            credit_amount, credit_cap = _cap(credit_offer_amount, facts, _base_amount(facts))
            credit_clauses = list(clauses)
            if credit_cap and "R6" not in credit_clauses:
                credit_clauses.append("R6")
            if gift:
                credit_clauses.append("R8")
            return _money_decision("credit", credit_amount, credit_clauses, facts, bound, version)
        if facts.get("wants_exchange") or facts.get("requested_resolution") == "exchange":
            return Decision("exchange", clauses, exchange_amount=exchange_amount,
                            policy_version=version)
        return Decision("credit_offer", clauses, amount=credit_offer_amount,
                        exchange=not gift, exchange_amount=exchange_amount if not gift else None,
                        policy_version=version)

    clauses = ["R2"] if age is not None and age > window else ["R1"]
    return Decision("no_return", clauses, policy_version=version)


def _ordinary_amount(facts, error_return=False):
    base = _base_amount(facts)
    clauses = []
    incomplete = bool(facts.get("incomplete") or facts.get("missing_parts"))
    if facts.get("kit"):
        clauses.append("R12")
    if incomplete:
        if facts.get("lines") and not facts.get("kit"):
            base = ZERO
            for line in facts["lines"]:
                part_amount = _amount(line.get("price_paid", line.get("paid", "0")))
                if line.get("incomplete", incomplete):
                    part_amount = money(part_amount * Decimal("0.85"))
                base += part_amount
            base = money(base)
        else:
            base = money(base * Decimal("0.85"))
        clauses.append("R7")
    if not error_return:
        base = money(base - LABEL_FEE)
        clauses.append("R5")
    else:
        clauses.append("R5")
    return max(base, ZERO), clauses


def _base_amount(facts):
    kit = facts.get("kit") or {}
    # Kit-part shares are based on the kit's price and each returned part's list price.
    if kit:
        kit_price = _amount(kit.get("kit_price", facts.get("price_paid", "0")))
        parts = kit.get("parts")
        if parts:
            selected = [part for part in parts if part.get("returned", False)]
            if not selected:
                selected = parts
            total_list = sum((_amount(part.get("list_price", "0")) for part in parts), ZERO)
            if total_list > ZERO:
                total = ZERO
                for part in selected:
                    total += money(kit_price * _amount(part.get("list_price", "0")) / total_list)
                base = money(total)
            else:
                base = kit_price
        elif kit.get("part_list") is not None and kit.get("sum_list") is not None:
            total_list = _amount(kit["sum_list"])
            base = money(kit_price * _amount(kit["part_list"]) / total_list) if total_list else ZERO
        else:
            base = kit_price
    elif facts.get("lines"):
        lines = facts["lines"]
        base = sum((_amount(line.get("price_paid", line.get("paid", "0"))) for line in lines), ZERO)
        base = money(base)
    else:
        base = _amount(facts.get("price_paid", "0"))
    return money(base)


def _cap(amount, facts, default_paid):
    amount = money(amount)
    facts = facts or {}

    # Prefer an explicit remaining balance, but never let stale or incomplete
    # structured data increase the cap above paid minus prior money movements.
    paid_value = facts.get("price_paid")
    if paid_value is None:
        paid_value = default_paid
    paid = _amount(paid_value)
    already_returned = _amount(facts.get("already_refunded", facts.get("refunded", "0")))
    already_credited = _amount(facts.get("already_credited", facts.get("credited", "0")))
    derived_remaining = max(paid - already_returned - already_credited, ZERO)
    remaining = _amount(facts["remaining"]) if facts.get("remaining") is not None else derived_remaining
    remaining = min(remaining, derived_remaining)
    if amount > remaining:
        return remaining, True
    return amount, False


def _money_decision(kind, amount, clauses, facts, policy, version):
    amount = money(amount)
    if amount <= ZERO:
        return Decision("no_refund", clauses, policy_version=version)
    limit = money(policy["approval_limit"])
    needs_approval = amount > limit
    if needs_approval and "R10" not in clauses:
        clauses = list(clauses) + ["R10"]
    return Decision(kind, clauses, amount=amount,
                    needs_approval=needs_approval,
                    policy_version=version)


def _amount(value):
    if value is None:
        return ZERO
    if isinstance(value, int):
        # Structured policy facts use dollars; world adapters convert cents to
        # dollar strings before calling decide. Keep Decimal/string semantics.
        return money(value)
    return money(value)


def _date(value):
    import datetime
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value)[:10])


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
