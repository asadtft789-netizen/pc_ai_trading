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


def closed_episode(fills, *, maximum=256, digits=24):
    """Derive gross and net cash flows of one ordered, long-only flat episode."""
    fills = tuple(fills)
    if not 2 <= len(fills) <= maximum:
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
                               and len(value.as_tuple().digits) <= digits
                               and abs(value.as_tuple().exponent) <= digits for value in amounts)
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


UNAVAILABLE_DECISIONS = {"missing_features", "unready_features", "missing_atr"}
PAIR_CLAIM_V2 = ("Descriptive policy comparison under shared simulation assumptions. "
                 "Overlapping opportunities are dependent and causal effects in markets are unestablished.")


def _receipt_money(text):
    if not isinstance(text, str) or not 0 < len(text) <= 96:
        raise ValueError("invalid replay receipt money")
    try:
        amount = Decimal(text)
    except ArithmeticError as error:
        raise ValueError("invalid replay receipt money") from error
    if not amount.is_finite() or abs(amount.as_tuple().exponent) > 48:
        raise ValueError("invalid replay receipt money")
    return amount


def audit_episode(body):
    """Check reported net cash against the original attributed fill rows."""
    if body["kind"] != "episode/v2":
        raise ValueError("expected replay episode")
    state = body["outcome"]
    fills = tuple(FillFact(event["fill_id"], event["side"], _receipt_money(event["qty"]),
                           _receipt_money(event["price"]), _receipt_money(event["estimated_fee"]))
                  for event in body["execution"] if event["state"] in {"filled", "partial_fill"})
    if state in {"unresolved_position", "unresolved_order"}:
        if body["complete"] is not False or body["net_usd"] is not None:
            raise ValueError("unresolved replay reported a known net")
        return None
    if state not in {"closed", "no_trade"} or body["complete"] is not True:
        raise ValueError("invalid replay outcome")
    if state == "no_trade":
        if fills:
            raise ValueError("unattributed fills in a no-trade episode")
        gross = fees = net = Decimal(0)
    else:
        if body["decision"] != "enter" or body["decision_reason"] in UNAVAILABLE_DECISIONS:
            raise ValueError("closed fills lack an eligible decision")
        attributed = closed_episode(fills, maximum=24_000, digits=48)
        gross, fees, net = (attributed[key] for key in ("gross", "fees", "net"))
    if _receipt_money(body["net_usd"]) != net or _receipt_money(body["costs"]["estimated_fees"]) != fees:
        raise ValueError("episode money disagrees with attributed fills")
    return {"gross": gross, "fees": fees, "net": net}


def audit_pair(body, left, right, *, tape, assumptions, origin):
    """Reconcile comparison arms, decisions and money against both retained episodes."""
    if (body["kind"] != "paired/v2"
            or any(body["opportunity_id"] != ep["opportunity_id"]
                   or body[f"{label}_episode"] != ep["id"]
                   or body[f"{label}_arm"] != ep["arm"]
                   or body[f"{label}_decision"] != ep["decision"]
                   for label, ep in (("left", left), ("right", right)))
            or any(left[key] != right[key] for key in ("symbol", "cut", "opened", "at"))):
        raise ValueError("paired receipt does not match retained episode decisions or opportunity")
    if body.get("claim") != PAIR_CLAIM_V2:
        raise ValueError("unsupported paired replay claim")
    arms = []
    for episode in (left, right):
        audited = audit_episode(episode)
        eligible = audited is not None and episode["decision_reason"] not in UNAVAILABLE_DECISIONS
        arms.append(PairedFact(episode["id"], episode["arm"], episode["opportunity_id"],
                               tape, assumptions, origin, audited["net"] if eligible else None))
    expected = matched_contrast(*arms)
    actual = None if body["left_minus_right_usd"] is None else _receipt_money(body["left_minus_right_usd"])
    completeness = "observed_simulated_outcomes" if expected is not None else "inconclusive"
    if expected != actual or body["completeness"] != completeness:
        raise ValueError("paired delta disagrees with retained episode outcomes")
    return expected
