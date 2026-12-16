"""Short, plain customer replies with rule references and required signature."""

from .money import format_money

SIGNATURE = "Halden Trail Support"


def render(decision):
    kind = decision.kind
    clauses = set(decision.clauses)
    if kind == "ask_identifier":
        sentence = "Under R9, please provide your order number or the email address on the order so we can identify the return."
    elif kind == "ask_facts":
        clause = _clause_text(decision.clauses)
        sentence = "Under %s, please confirm whether the item is unused and in its original condition." % clause
    elif kind == "hand_to_person":
        sentence = "Under (R11), a person will take over this case."
    elif kind == "decline":
        sentence = "R4 says final sale items cannot be returned unless they are defective."
    elif kind == "no_return":
        sentence = "Under %s, this return is outside the eligible return terms." % _clause_text(decision.clauses)
    elif kind == "no_refund":
        sentence = "Under %s, no amount remains to refund or credit after applying the relevant rules." % _clause_text(decision.clauses)
    elif kind == "credit_offer":
        if not decision.exchange:
            sentence = "Under R2 and R5, we can offer %s as store credit; please let us know if you would like to accept." % _cash(decision.amount)
        elif decision.amount == decision.exchange_amount:
            sentence = "Under R2 and R5, we can offer %s as store credit or an even exchange; please tell us which you prefer." % _cash(decision.amount)
        else:
            sentence = "Under R2 and R5, we can offer %s in store credit or %s for an even exchange; please tell us which you prefer." % (
                _cash(decision.amount), _cash(decision.exchange_amount))
    elif kind == "replacement":
        sentence = "Under R3, we will send a replacement; R5 provides a free label for this error."
    elif kind == "refund":
        sentence = _settlement_sentence(decision, "refund")
    elif kind == "credit":
        sentence = _settlement_sentence(decision, "store credit")
    elif kind == "exchange":
        sentence = "Under %s, we will arrange an even exchange with no added charge." % _clause_text(decision.clauses)
    else:
        sentence = "Under %s, we are reviewing this return." % _clause_text(decision.clauses)
    return sentence + "\n" + SIGNATURE


def _settlement_sentence(decision, label):
    parts = []
    if "R1" in decision.clauses:
        parts.append("R1 covers unused items returned within 30 days")
    elif "R3" in decision.clauses:
        parts.append("R3 covers defective items within one year")
    else:
        parts.append("the return qualifies under %s" % _clause_text(decision.clauses))
    if "R8" in decision.clauses:
        parts.append("R8 provides store credit only for gifts")
    if "R5" in decision.clauses:
        if "R3" in decision.clauses:
            parts.append("R5 refunds original shipping for our error")
        else:
            parts.append("R5 deducts the $8 label fee")
    if "R7" in decision.clauses:
        parts.append("R7 deducts 15% for missing parts")
    if "R12" in decision.clauses:
        parts.append("R12 prorates the kit price by the returned part's list price")
    if decision.needs_approval:
        parts.append("R10 requires approval above the policy limit, so this payment is awaiting approval")
    else:
        if "R10" in decision.clauses:
            parts.append("R10 approval was granted")
        if label == "refund":
            parts.append("We will refund %s" % _cash(decision.amount))
        else:
            parts.append("we will issue %s of %s" % (label, _cash(decision.amount)))
    return "Under %s." % "; ".join(parts)


def _clause_text(clauses):
    return " and ".join(clauses) if clauses else "the return policy"


def _cash(value):
    return "$" + format_money(value or "0.00")
