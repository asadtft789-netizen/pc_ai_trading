"""Independent arithmetic and claim checks for declared exploratory evidence.

The caller must resolve receipts from retained records. These checks do not
authenticate a producer, issue a certificate, or authorize a policy change.
"""
from dataclasses import dataclass
from decimal import Decimal, localcontext


@dataclass(frozen=True)
class FillFact:
    identity: str
    side: str
    quantity: Decimal
    price: Decimal
    fee: Decimal | None


def closed_episode(fills):
    """Derive gross and net cash flows of one ordered, long-only flat episode."""
    fills = tuple(fills)
    if not 2 <= len(fills) <= 256:
        raise ValueError("invalid attributed fill count")
    with localcontext() as context:
        context.prec = 96
        inventory = Decimal(0)
        gross = Decimal(0)
        fees = Decimal(0)
        complete = True
        seen = set()
        for fill in fills:
            amounts = (fill.quantity, fill.price) if fill.fee is None else (fill.quantity, fill.price, fill.fee)
            if (not fill.identity or fill.identity in seen or fill.side not in {"buy", "sell"}
                    or not all(type(value) is Decimal and value.is_finite()
                               and len(value.as_tuple().digits) <= 24
                               and abs(value.as_tuple().exponent) <= 24 for value in amounts)
                    or min(fill.quantity, fill.price) <= 0 or fill.fee is not None and fill.fee < 0
                    or seen and inventory == 0):
                raise ValueError("inconsistent attributed fill")
            signed = fill.quantity if fill.side == "buy" else -fill.quantity
            inventory += signed
            if inventory < 0:
                raise ValueError("exit precedes attributed entry")
            gross -= signed * fill.price
            seen.add(fill.identity)
            if fill.fee is None:
                complete = False
            else:
                fees += fill.fee
        if not seen or inventory:
            raise ValueError("unresolved episode exposure")
        return {"gross": gross, "fees": fees if complete else None, "net": gross - fees if complete else None}


@dataclass(frozen=True)
class PairedFact:
    identity: str
    arm: str
    opportunity: str
    common_inputs: str
    assumptions: str
    origin: str
    net: Decimal | None


def matched_contrast(arm, control):
    """Attribute a descriptive difference only when opportunity and inputs match."""
    left = (arm.opportunity, arm.common_inputs, arm.assumptions, arm.origin)
    right = (control.opportunity, control.common_inputs, control.assumptions, control.origin)
    if (not all(left) or left != right or arm.origin not in {"synthetic", "retained_development"}
            or not all((arm.arm, control.arm, arm.identity, control.identity))
            or arm.arm == control.arm or arm.identity == control.identity):
        raise ValueError("unmatched simulated episodes")
    if arm.net is None or control.net is None:
        return None
    if not all(type(amount) is Decimal and amount.is_finite() for amount in (arm.net, control.net)):
        raise ValueError("invalid net attribution")
    with localcontext() as context:
        context.prec = 96
        return arm.net - control.net


@dataclass(frozen=True)
class Citation:
    identity: str
    origin: str
    dependence_group: str
    direction: str


def check_conclusion(*, citations, origin, claim, conclusion, groups, confidence=None):
    """Check a typed claim against resolved citations and scope.

    Counts measure only distinct declared dependence groups. They never
    imply independent observations. Confidence must stay unquantified here.
    """
    citations = tuple(citations)
    scoped = {item.identity for item in citations}
    if (origin not in {"synthetic", "retained_development", "historical", "shadow", "paper"}
            or claim != "descriptive" or confidence is not None):
        raise ValueError("unsupported causal, confirmatory or quantified confidence claim")
    if (len(scoped) != len(citations)
            or any(not (item.identity and item.dependence_group) or item.origin != origin
                   or item.direction not in {"supports", "challenges", "unknown"} for item in citations)):
        raise ValueError("replayed or out-of-scope citation")
    support = {item.dependence_group for item in citations if item.direction == "supports"}
    challenge = {item.dependence_group for item in citations if item.direction == "challenges"}
    expected = ("mixed" if support and challenge else "tentative_support" if support
                else "tentative_challenge" if challenge else "insufficient")
    if conclusion != expected or type(groups) is not int or groups != len(support | challenge):
        raise ValueError("conclusion or evidence coverage exceeds retained citations")
    return expected
