"""Point-in-time collection, retained runtime artifacts and atomic replay seals."""
from bisect import bisect_left
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from hashlib import sha256
from pathlib import Path
import time

from campaign_registry import _record_session, frozen_campaign
from campaign_strategy import evaluator
from config import PAPER_EQUITIES
from experiment_store import append, needed, read
from hourly_features import FEATURE_VERSION
from learning_loop import digest, encode, require
from marked_session import SessionTape, replay_marked_session
from paper_store import db
from portfolio_events import Decision, ExecutionPolicy, MarketFrame, VERSION, quote_ok
from strategy_worker import FEATURES


ARTIFACT = "portfolio_artifact"
SEGMENT = "portfolio_input_segment"
SOURCE = "portfolio_session_inputs"
CORRECTION = "portfolio_source_correction"
MAX_POLLS = 24_000
MAX_SEGMENT_BYTES = 32 * 1024 * 1024
VERSION_TAG = "portfolio-lineage-v2"
HOUR = timedelta(hours=1)
PRECISION = 28


def _canonical(item):
    if isinstance(item, Decimal):
        require(item.is_finite(), "nonfinite lineage value")
        if not item:
            return "0"
        sign, coefficient, exponent = item.as_tuple()
        digits = "".join(str(n) for n in coefficient)
        significant = digits.rstrip("0")
        exponent += len(digits) - len(significant)
        return ("-" if sign else "") + significant + "e" + str(exponent)
    if isinstance(item, datetime):
        require(item.utcoffset() is not None, "naive lineage timestamp")
        return item.astimezone(timezone.utc).isoformat()
    if isinstance(item, dict):
        return {_canonical(k): _canonical(v) for k, v in item.items()}
    if isinstance(item, (tuple, list)):
        return [_canonical(v) for v in item]
    return item


def _code_hashes(*names):
    root = Path(__file__).resolve().parent
    return {name: sha256((root / name).read_bytes()).hexdigest() for name in names}


def _artifacts(policy, universe, delay_quotes, gap_atr):
    require(type(policy) is ExecutionPolicy and bool(universe) and set(universe) <= PAPER_EQUITIES
            and len(set(universe)) == len(universe), "unsupported runtime equity scope")
    require(type(delay_quotes) is int and delay_quotes > 0
            and Decimal(str(gap_atr)).is_finite() and Decimal(str(gap_atr)) > 0,
            "invalid runtime stress policy")
    runtime = asdict(policy)
    costs = {key: runtime.pop(key) for key in ("fee_per_order", "scenario_bps")}
    code = _code_hashes("portfolio_events.py", "portfolio_account.py", "portfolio_policy.py",
                        "strategy_worker.py", "marked_session.py", "config.py",
                        "market_time.py", "learning_loop.py", "portfolio_lineage.py",
                        "campaign_registry.py", "campaign_strategy.py", "research_spec.py",
                        "requirements-verified.txt")
    artifacts = {
        "code": {"sources": code},
        "feature_schema": {"version": FEATURE_VERSION, "flags": list(FEATURES),
                           "atr": "ATR14 in USD", "sources": _code_hashes("hourly_features.py", "research_spec.py")},
        "risk_policy": {"limits": runtime, "account": code["portfolio_account.py"]},
        "execution_policy": {"version": VERSION, "scope": "equity", "universe": sorted(universe),
                             "benchmark": "SPY", "delay_quotes": delay_quotes, "gap_atr": Decimal(str(gap_atr)),
                             "engine": code["portfolio_events.py"],
                             "decimal": {"precision": PRECISION, "rounding": ROUND_HALF_EVEN}},
        "cost_policy": {"basis": "observed bid/ask and estimated fee per order and turnover",
                        **costs, "engine": code["portfolio_events.py"]},
        "producer": {"version": VERSION_TAG, "source": code["portfolio_lineage.py"]},
    }
    return {key: _canonical({"kind": key, **body}) for key, body in artifacts.items()}


def retain_runtime_artifacts(path, policy, universe, *, delay_quotes, gap_atr):
    """Retain content-addressed runtime artifacts before registering a new campaign."""
    artifacts = _artifacts(policy, universe, delay_quotes, gap_atr)
    with db(path, True) as conn:
        for artifact in artifacts.values():
            append(conn, ARTIFACT, digest(artifact), artifact)
    return {**{key: digest(body) for key, body in artifacts.items()},
            "universe": sorted(universe), "benchmark": "SPY", "base_fill_bps": float(policy.scenario_bps),
            "delay_quotes": delay_quotes, "gap_atr": float(gap_atr)}


def _resolve(conn, manifest, policy):
    common = manifest["common"]
    artifacts = _artifacts(policy, common["universe"], common["delay_quotes"], common["gap_atr"])
    require(manifest["scope"] == "equity" and common["benchmark"] == "SPY"
            and policy.capital == Decimal(str(manifest["protocol"]["capital"]))
            and policy.scenario_bps == Decimal(str(common["base_fill_bps"])),
            "registered scope or base cost disagrees with runtime")
    for key, actual in artifacts.items():
        registered = needed(conn, ARTIFACT, common[key])
        require(digest(registered) == common[key] and registered == actual,
                f"runtime {key} disagrees with retained artifact")


def resolve_registered_policy(conn, manifest):
    """Validate all retained bindings before a typed campaign can spend its slot."""
    common = manifest["common"]
    risk = needed(conn, ARTIFACT, common["risk_policy"])["limits"]
    costs = needed(conn, ARTIFACT, common["cost_policy"])
    policy = ExecutionPolicy(**risk, fee_per_order=costs["fee_per_order"], scenario_bps=costs["scenario_bps"])
    _resolve(conn, manifest, policy)
    return policy


@dataclass(frozen=True)
class SourceStamp:
    source: str
    sequence: int
    observed_at: datetime
    available_at: datetime
    quality: str


@dataclass(frozen=True)
class QuotePoll:
    at: datetime
    observations: tuple  # Ordered (Quote, SourceStamp) pairs.


@dataclass(frozen=True)
class CompletedFeatures:
    symbol: str
    atr: Decimal
    flags: tuple  # In strategy_worker.FEATURES order.
    decided_at: datetime
    stamp: SourceStamp  # observed_at is the completed cut.
    numeric: tuple = ()  # Ordered (registered feature, Decimal) pairs.


@dataclass(frozen=True)
class ObservedValue:
    value: object
    stamp: SourceStamp


@dataclass(frozen=True)
class SessionObservations:
    polls: tuple
    features: tuple
    benchmark_open: ObservedValue
    benchmark_close: ObservedValue
    regimes: tuple  # Ordered (effective datetime, ObservedValue) pairs.


def _stamp(stamp, observed, deadline):
    require(isinstance(stamp, SourceStamp) and all(isinstance(t, datetime) and t.utcoffset() is not None
            for t in (stamp.observed_at, stamp.available_at, observed, deadline))
            and isinstance(stamp.source, str) and 0 < len(stamp.source) <= 128
            and type(stamp.sequence) is int and 0 <= stamp.sequence < 2**63 and stamp.quality == "verified"
            and stamp.observed_at == observed <= stamp.available_at <= deadline,
            "missing, invalid or unavailable source observation")



class SessionSources:
    """One sequence namespace per registered session, event kind and source stream."""
    def __init__(self):
        self.highest = {}
        self.observed = {}

    def accept(self, kind, stamp, value):
        namespace = (kind, stamp.source)
        key = (*namespace, stamp.sequence)
        identity = _canonical([asdict(stamp), value])
        if key in self.observed:
            require(self.observed[key] == identity, f"changed {kind} observation identity")
            return False
        require(stamp.sequence > self.highest.get(namespace, -1), f"out-of-order {kind} source observation")
        self.highest[namespace] = stamp.sequence
        self.observed[key] = identity
        return True

def _evaluators(manifest):
    specs = [spec for spec in manifest["arms"].values() if spec is not None]
    for settings in manifest["scenarios"].values():
        for name, setting in settings.items():
            if name.startswith("neighbor/"):
                require(set(setting) == {"spec"}, "unresolved parameter-neighborhood evaluator")
                specs.append(setting["spec"])
    return {digest(spec): evaluator(spec) for spec in specs}


def _collect(raw, opened, close, universe, evaluators, accepted_at):
    opening, closing = (datetime.fromtimestamp(t, timezone.utc) for t in (opened, close))
    require(0 < len(raw.polls) <= MAX_POLLS and len(raw.features) <= 256
            and len(raw.regimes) <= 256, "session input exceeds collector bounds")
    frames = []
    sources = SessionSources()
    for poll in raw.polls:
        require(poll.at.utcoffset() is not None and opening <= poll.at <= closing
                and (not frames or frames[-1].at < poll.at), "invalid quote poll ordering")
        require(len(poll.observations) == len(universe), "missing quote cohort")
        quotes = []
        for quote, stamp in poll.observations:
            _stamp(stamp, quote.at, poll.at)
            require(quote_ok(quote, poll.at, entry=False) and type(quote.entry_ok) is bool,
                    "missing or stale quote observation")
            sources.accept("quote", stamp, asdict(quote))
            quotes.append(quote)
        require({q.symbol for q in quotes} == universe, "missing quote cohort")
        frames.append(MarketFrame(poll.at, opening, closing, quotes=quotes))

    cut = opening + HOUR
    required = set()
    while cut < closing:
        required.update((symbol, cut) for symbol in universe)
        cut += HOUR
    available = [frame.at for frame in frames]
    decisions = {key: {} for key in evaluators}
    completed = []
    for feature in raw.features:
        stamp = feature.stamp
        cut, decided = stamp.observed_at, feature.decided_at
        _stamp(stamp, cut, decided)
        if not sources.accept("feature", stamp, asdict(feature)):
            continue
        require((feature.symbol, cut) in required and stamp.available_at - cut <= timedelta(seconds=120)
                and decided - stamp.available_at <= timedelta(seconds=30)
                and len(feature.numeric) <= 64
                and len(feature.flags) == len(FEATURES) and all(type(v) is bool for v in feature.flags)
                and isinstance(feature.atr, Decimal) and feature.atr.is_finite() and feature.atr > 0,
                "missing or invalid completed feature observation")
        required.remove((feature.symbol, cut))
        index = bisect_left(available, decided)
        require(index < len(available) and available[index] <= cut + timedelta(seconds=300),
                "missing timely decision poll")
        completed.append((feature, available[index]))
    require(not required, "missing completed feature cohort")
    for ident, model in evaluators.items():
        targets = model.targets([feature for feature, _ in completed])
        for (feature, poll_at), target in zip(completed, targets, strict=True):
            stamp = feature.stamp
            cut = stamp.observed_at
            decision = Decision(feature.symbol, ident, cut - HOUR, cut, stamp.available_at,
                                feature.decided_at, target, feature.atr)
            decisions[ident].setdefault(poll_at, []).append(decision)
    for value, event in ((raw.benchmark_open, opening), (raw.benchmark_close, closing)):
        _stamp(value.stamp, event, accepted_at)
        require(isinstance(value.value, Decimal) and value.value.is_finite() and value.value > 0,
                "invalid benchmark observation")
        sources.accept("benchmark", value.stamp, value.value)
    regimes = []
    for effective, value in raw.regimes:
        _stamp(value.stamp, value.stamp.observed_at, effective)
        require(effective.microsecond == 0, "regime effective time must be a whole second")
        sources.accept("regime", value.stamp, [effective, value.value])
        regimes.append((int(effective.timestamp()), value.value))
    return SessionTape(tuple(frames), decisions, tuple(regimes),
                       raw.benchmark_open.value, raw.benchmark_close.value)


def record_bound_session(path, identity, day, observations, *, policy, clock=time.time):
    """Build the registry receipt from a complete, immutable prefix of original observations."""
    manifest = frozen_campaign(path, identity)
    days = [row[0] for row in manifest["calendar"]]
    require(day in days, "unregistered session")
    prefix = days[:days.index(day) + 1]
    require(set(observations) == set(prefix), "incomplete registered session prefix")
    with db(path) as conn:
        _resolve(conn, manifest, policy)
    evaluators = _evaluators(manifest)
    taken_at = clock()
    accepted = datetime.fromtimestamp(taken_at, timezone.utc)
    tapes, segments = {}, {}
    for label, opened, close in manifest["calendar"][:len(prefix)]:
        raw = observations[label]
        tapes[label] = _collect(raw, opened, close, set(manifest["common"]["universe"]), evaluators, accepted)
        body = _canonical({"version": VERSION_TAG, "day": label,
                           "producer": manifest["common"]["producer"],
                           "observations": asdict(raw), "tape": asdict(tapes[label])})
        require(len(encode(body).encode()) <= MAX_SEGMENT_BYTES, "session artifact exceeds retention bound")
        segments[label] = digest(body)
    with localcontext(Context(prec=PRECISION, rounding=ROUND_HALF_EVEN)):
        panel = replay_marked_session(manifest, day, tapes, policy=policy)
    # Keep the registry panel shape. Link its normalized event hash to original source provenance.
    from campaign_registry import replay_inputs
    panel["event_digest"] = digest([panel["event_digest"], list(segments.items())])
    panel["replay_inputs"] = replay_inputs(manifest, panel["event_digest"])
    with db(path, True) as conn:
        existing = read(conn, "shadow_session", identity + "/" + day)
        for previous in prefix[:-1]:
            key = identity + "/" + previous
            seal = needed(conn, SEGMENT, key)
            receipt = needed(conn, "shadow_session", key)
            artifact = needed(conn, SOURCE, segments[previous]) if seal["segment"] == segments[previous] else None
            require(artifact is not None and digest(artifact) == segments[previous]
                    and seal == {"segment": segments[previous], "panel": digest(receipt["panel"])},
                    "sealed prior session input changed")
        key = identity + "/" + day
        seal = {"segment": segments[day], "panel": digest(panel)}
        if existing is not None:
            require(needed(conn, SEGMENT, key) == seal and needed(conn, SOURCE, segments[day]) == body,
                    "conflicting sealed session retry")
        else:
            append(conn, SOURCE, segments[day], body)
            append(conn, SEGMENT, key, seal)
        _record_session(conn, manifest, identity, day, panel, clock=clock)
    return panel

def _read_sealed(conn, campaign, day):
    key = campaign + "/" + day
    seal = needed(conn, SEGMENT, key)
    receipt = needed(conn, "shadow_session", key)
    inputs = needed(conn, SOURCE, seal["segment"])
    require(digest(inputs) == seal["segment"] and digest(receipt["panel"]) == seal["panel"],
            "sealed input or receipt integrity mismatch")
    return {"seal": seal, "inputs": inputs, "receipt": receipt}


def read_sealed_inputs(path, campaign, day):
    """Read original normalized facts and realized decision inputs by the committed seal."""
    with db(path) as conn:
        return _read_sealed(conn, campaign, day)


def read_replay_inputs(path, campaign, day):
    """Export the manifest, original input prefix and artifact bodies for independent replay."""
    with db(path) as conn:
        manifest = needed(conn, "campaign", campaign)
        require(digest(manifest) == campaign, "campaign identity mismatch")
        days = [row[0] for row in manifest["calendar"]]
        require(day in days, "unregistered session")
        fields = ("code", "feature_schema", "risk_policy", "execution_policy", "cost_policy", "producer")
        artifacts = {}
        for field in fields:
            identity = manifest["common"][field]
            artifact = needed(conn, ARTIFACT, identity)
            require(digest(artifact) == identity and artifact["kind"] == field, "artifact identity mismatch")
            artifacts[field] = artifact
        segments = [_read_sealed(conn, campaign, label) for label in days[:days.index(day) + 1]]
        require(all(s["inputs"]["producer"] == manifest["common"]["producer"] for s in segments),
                "segment producer identity mismatch")
    return {"version": VERSION_TAG, "manifest": manifest, "artifacts": artifacts, "segments": segments}


def _stamps(raw, kind):
    if kind == "quote":
        return (stamp for poll in raw["polls"] for _, stamp in poll["observations"])
    if kind == "feature":
        return (feature["stamp"] for feature in raw["features"])
    if kind == "benchmark":
        return (raw[key]["stamp"] for key in ("benchmark_open", "benchmark_close"))
    if kind == "regime":
        return (value["stamp"] for _, value in raw["regimes"])
    raise ValueError("unknown observation stream")


def retain_correction(path, campaign, day, *, kind, source, sequence, correction, clock=time.time):
    """Retain a sourced later correction for review. The originally sealed tape still replays."""
    sealed = read_sealed_inputs(path, campaign, day)
    stamps = tuple(_stamps(sealed["inputs"]["observations"], kind))
    original = next((s for s in stamps if (s["source"], s["sequence"]) == (source, sequence)), None)
    require(original is not None, "missing original observation")
    observed = datetime.fromisoformat(original["observed_at"])
    stamp = correction.stamp
    _stamp(stamp, observed, datetime.fromtimestamp(clock(), timezone.utc))
    require(all((stamp.source, stamp.sequence) != (s["source"], s["sequence"]) for s in stamps)
            and stamp.available_at > datetime.fromisoformat(original["available_at"])
            and type(correction.value) is dict, "invalid source correction")
    body = _canonical({"version": VERSION_TAG, "original": [sealed["seal"]["segment"], kind, source, sequence],
                       "correction": asdict(correction)})
    require(len(encode(body).encode()) <= 64 * 1024, "correction exceeds retention bound")
    with db(path, True) as conn:
        # A correction is attributable to a distinct source identity across all seal references.
        key = digest([campaign, day, kind, stamp.source, stamp.sequence])
        append(conn, CORRECTION, key, body)
    return key
