"""Versioned, finite proposal language for historical development experiments."""
import hashlib
import json
import operator
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType

import numpy as np
import pandas as pd

from hourly_features import FEATURE_VERSION, _contiguous_groups, feature_column, validate_raw
from market_time import MINUTE_INTERVAL, equity_sessions, minute_cuts
from strategy_worker import FEATURES

NUMERIC_VERSION = "hourly-development-spec-1"
PROBE_VERSION = "numerical-probes-1"
FAST_EMAS = (10, 20)
SLOW_EMAS = (50, 100)
MOMENTUM_WINDOWS = (3, 5, 10, 20)
VOL_WINDOWS = (20, 50, 100)
RSI_LEVELS = (20, 30, 40, 60, 70, 80)
VOLUME_RATIOS = (0.75, 1, 1.25, 1.5, 2)
ATR_DISTANCES = (0.5, 1, 1.5, 2, 3)
RATE_LEVELS = (0.005, 0.01, 0.02)
OPS = {"lt": operator.lt, "le": operator.le, "gt": operator.gt, "ge": operator.ge,
       "eq": operator.eq}


@dataclass(frozen=True)
class Feature:
    units: str
    levels: tuple
    source: str
    version: str = NUMERIC_VERSION
    availability: str = "completed interval, after instrument-specific input history is ready"


def _registry():
    registry = {
        "rsi14": Feature("RSI points", RSI_LEVELS, "hourly_features.rsi from close"),
        "atr_fraction": Feature("fraction of close", RATE_LEVELS, "hourly_features.atr / close"),
        "relative_volume20": Feature("ratio", VOLUME_RATIOS, "volume / previous 20-bar mean volume"),
        "breakout_atr": Feature("ATR14", (0, *ATR_DISTANCES), "(close - previous 30-bar high) / ATR14"),
        "resistance_atr": Feature("ATR14", ATR_DISTANCES, "(previous 30-bar high - close) / ATR14"),
        "support_atr": Feature("ATR14", ATR_DISTANCES, "(close - previous 30-bar low) / ATR14"),
        "session_minutes": Feature("minutes", (60, 120, 180, 240, 300),
                                   "XNYS scheduled time from open to interval close"),
        "spread_bps": Feature("basis points", (5, 10, 20), "attributed bid/ask midpoint spread",
                              availability="quote received by interval close and at most ten seconds old"),
    }
    for name in FEATURES:
        registry["flag_" + name] = Feature("boolean", (False, True), feature_column(name),
                                            FEATURE_VERSION, "ready bit and instrument history at close")
    for window in (1, *MOMENTUM_WINDOWS):
        registry[f"return_{window}"] = Feature("fraction", (0,), f"close / close {window} bars ago - 1")
    for fast in FAST_EMAS:
        registry[f"ema{fast}_slope"] = Feature("fraction", (0,), f"EMA{fast} return over five bars")
        for slow in SLOW_EMAS:
            registry[f"ema{fast}_{slow}_atr"] = Feature(
                "ATR14", (0, *ATR_DISTANCES), f"(EMA{fast} - EMA{slow}) / ATR14")
    for window in VOL_WINDOWS:
        registry[f"volatility_{window}"] = Feature(
            "fraction per bar", RATE_LEVELS, f"sample standard deviation of {window} one-bar returns")
    return MappingProxyType(registry)


FEATURE_REGISTRY = _registry()


def _quote_spread(group, ends):
    required = {"bid", "ask", "quote_at", "quote_received_at", "quote_source"}
    if not required.issubset(group):
        return np.nan
    bid, ask = group.bid, group.ask
    if any(not pd.api.types.is_numeric_dtype(x) or pd.api.types.is_bool_dtype(x) for x in (bid, ask)):
        return np.nan
    # The observation contract uses UTC; a bare wall time has unknown availability.
    for col in ("quote_at", "quote_received_at"):
        if not isinstance(group[col].dtype, pd.DatetimeTZDtype):
            return np.nan
    age = ends - group.quote_at
    ready = ((bid > 0) & (ask >= bid) & np.isfinite(ask) & np.isfinite(bid)
             & age.between(pd.Timedelta(0), pd.Timedelta(seconds=10))
             & group.quote_received_at.between(group.quote_at, ends)
             & group.quote_source.fillna("").astype(str).str.strip().ne(""))
    return (20000 * (ask - bid) / (ask + bid)).where(ready)


def research_features(enriched_frame):
    """Return close-time feature values. NaN denotes unavailable or unready evidence.

    Process each contiguous instrument segment. The caller supplies versioned enriched
    OHLCV and retains its feed, source revisions and development cut in the manifest.
    """
    if enriched_frame.empty:
        return pd.DataFrame(index=enriched_frame.index, columns=FEATURE_REGISTRY, dtype=float)
    validate_raw(enriched_frame)
    ts = enriched_frame.index.get_level_values("timestamp")
    if not isinstance(ts, pd.DatetimeIndex) or ts.tz is None or ts.hasnans:
        raise ValueError("offset-aware completed timestamps required")
    if "interval_end" in enriched_frame:
        ends = pd.DatetimeIndex(enriched_frame.interval_end)
        if ends.tz is None or not (ts == ends).all():
            raise ValueError("interval close does not match observation identity")

    parts = []
    for g in _contiguous_groups(enriched_frame):
        close, volume = g.close, g.volume
        atr = g.atr.where(g.atr > 0)
        changes = close.pct_change(fill_method=None)
        returns = {"return_1": changes}
        for window in MOMENTUM_WINDOWS:
            returns[f"return_{window}"] = close.pct_change(window, fill_method=None)
        prior_high = g.high.shift().rolling(30).max()
        values = dict(returns, rsi14=g.rsi, atr_fraction=atr / close,
                      relative_volume20=volume / volume.shift().rolling(20).mean().replace(0, np.nan),
                      breakout_atr=(close - prior_high) / atr, resistance_atr=(prior_high - close) / atr,
                      support_atr=(close - g.low.shift().rolling(30).min()) / atr)
        emas = {span: close.ewm(span=span, adjust=False, min_periods=span).mean()
                for span in (*FAST_EMAS, *SLOW_EMAS)}
        for fast in FAST_EMAS:
            values[f"ema{fast}_slope"] = emas[fast].pct_change(5, fill_method=None)
            for slow in SLOW_EMAS:
                values[f"ema{fast}_{slow}_atr"] = (emas[fast] - emas[slow]) / atr
        for window in VOL_WINDOWS:
            values[f"volatility_{window}"] = changes.rolling(window).std()
        for i, name in enumerate(FEATURES):
            ready = (g.readiness_mask & (1 << i)).ne(0)
            values["flag_" + name] = g[feature_column(name)].astype("Float64").where(ready)
        ends = pd.Series(g.index.get_level_values("timestamp"), index=g.index)
        values["spread_bps"] = _quote_spread(g, ends)
        values["session_minutes"] = np.nan
        if "interval_kind" in g and g.interval_kind.isin(("XNYS_1m", MINUTE_INTERVAL)).all():
            local = ends.dt.tz_convert("America/New_York").dt.date
            sessions = equity_sessions(local.iloc[0], local.iloc[-1] + pd.Timedelta(days=1))
            native = g.interval_kind.iloc[0] == MINUTE_INTERVAL
            openings = {cut: session.opened for session in sessions
                        for cut in (minute_cuts(session) if native else session.cuts)}
            seconds = ends.array.as_unit("s").asi8
            values["session_minutes"] = (seconds - pd.Series(seconds).map(openings).to_numpy()) / 60
        block = pd.DataFrame(values, index=g.index, dtype=float)
        parts.append(block.replace([np.inf, -np.inf], np.nan).where(g.history_ready.eq(True), axis=0))
    return pd.concat(parts).reindex(index=enriched_frame.index, columns=FEATURE_REGISTRY)


def _encode(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _canonical(node, depth, leaves):
    if type(node) is not dict or depth > 3 or not 1 <= len(node) <= 3:
        raise ValueError("invalid rule shape or depth")
    if len(node) == 3 and node.keys() == {"feature", "op", "value"}:
        name, op, value = node["feature"], node["op"], node["value"]
        if type(name) is not str or name not in FEATURE_REGISTRY or type(op) is not str or op not in OPS:
            raise ValueError("unknown feature or comparison")
        feature = FEATURE_REGISTRY[name]
        expected_types = (bool,) if feature.units == "boolean" else (int, float)
        if type(value) not in expected_types or value not in feature.levels:
            raise ValueError("threshold outside the feature registry")
        if feature.units == "boolean" and op != "eq":
            raise ValueError("flag requires Boolean equality")
        leaves.append(name)
        if len(leaves) > 6:
            raise ValueError("at most six comparisons")
        return {"feature": name, "op": op, "value": feature.levels[feature.levels.index(value)]}
    if len(node) != 1:
        raise ValueError("expected a Boolean combinator")
    group, operands = next(iter(node.items()))
    if group == "not":
        return {"not": _canonical(operands, depth + 1, leaves)}
    if group not in ("all", "any") or type(operands) is not list or not 2 <= len(operands) <= 6:
        raise ValueError("invalid Boolean operands")
    children = [_canonical(item, depth + 1, leaves) for item in operands]
    return {group: sorted(children, key=_encode)}


def _interpret(node, frame):
    if "feature" in node:
        name = node["feature"]
        if name not in frame:
            return pd.Series(pd.NA, index=frame.index, dtype="boolean")
        values = frame[name]
        if not pd.api.types.is_numeric_dtype(values) or pd.api.types.is_complex_dtype(values):
            return pd.Series(pd.NA, index=frame.index, dtype="boolean")
        is_flag = FEATURE_REGISTRY[name].units == "boolean"
        if not is_flag and pd.api.types.is_bool_dtype(values):
            return pd.Series(pd.NA, index=frame.index, dtype="boolean")
        ready = np.isfinite(values) & (values.isin([0, 1]) if is_flag else True)
        return OPS[node["op"]](values, node["value"]).astype("boolean").where(ready)
    group, children = next(iter(node.items()))
    if group == "not":
        return ~_interpret(children, frame)
    result = _interpret(children[0], frame)
    for child in children[1:]:
        value = _interpret(child, frame)
        ready = result.notna() & value.notna()
        result = ((result & value) if group == "all" else (result | value)).where(ready)
    return result


@lru_cache(maxsize=1)
def _probe_frame():
    """4096 Boolean assignments, numerical boundaries and 1024 rows with missing inputs."""
    rows = np.arange(5120)
    values = {}
    for name, feature in FEATURE_REGISTRY.items():
        stream = hashlib.shake_256((PROBE_VERSION + "/" + name).encode()).digest(2 * len(rows))
        words = np.frombuffer(stream, dtype="<u2")
        if feature.units == "boolean":
            bit = FEATURES.index(name.removeprefix("flag_"))
            column = ((rows >> bit) & 1).astype(float)
        else:
            # Cover both sides and equality at each threshold without estimating a distribution.
            points = [point for t in feature.levels for point in
                      (np.nextafter(float(t), -np.inf), float(t), np.nextafter(float(t), np.inf))]
            column = np.take(points, words % len(points))
        column[(rows >= 4096) & (words % 11 == 0)] = np.nan
        values[name] = column
    return pd.DataFrame(values)


@dataclass(frozen=True, init=False)
class StrategySpec:
    """A validated declarative predicate. Canonical bytes are immutable after construction."""
    _condition: str

    def __init__(self, condition):
        canonical = _canonical(condition, 1, [])
        object.__setattr__(self, "_condition", _encode(canonical))

    @classmethod
    def from_dict(cls, payload):
        if (type(payload) is not dict or payload.keys() != {"version", "when"}
                or payload["version"] != NUMERIC_VERSION):
            raise ValueError("unknown strategy specification")
        return cls(payload["when"])

    def to_dict(self):
        return {"version": NUMERIC_VERSION, "when": json.loads(self._condition)}

    @property
    def identity(self):
        return hashlib.sha256(_encode(self.to_dict()).encode()).hexdigest()

    @property
    def behavior(self):
        return _behavior(self)

    def signals(self, features):
        """A nullable Boolean entry proposal on the caller's original event index."""
        return _interpret(json.loads(self._condition), features)

    def ablation(self):
        """Drop the last canonical clause in a combination for a frozen development control."""
        rule = json.loads(self._condition)
        group = next(iter(rule))
        if group not in ("all", "any"):
            raise ValueError("ablation requires a compound rule")
        subset = rule[group][:-1]
        return StrategySpec(subset[0] if len(subset) == 1 else {group: subset})


@lru_cache(maxsize=256)
def _behavior(spec):
    decisions = spec.signals(_probe_frame()).astype("Int8").fillna(-1).to_numpy(dtype="int8")
    return PROBE_VERSION + "/" + hashlib.sha256(decisions.tobytes()).hexdigest()


def _cmp(name, op, value):
    return {"feature": name, "op": op, "value": value}


def propose_spec(lane, variant):
    """Enumerate registered parameter and feature combinations without consulting outcomes."""
    if type(lane) is not int or lane not in range(5) or type(variant) is not int or variant < 0:
        raise ValueError("invalid lane or search ordinal")
    if lane == 0:
        fast = FAST_EMAS[variant % 2]
        slow = SLOW_EMAS[(variant // 2) % 2]
        lookback = MOMENTUM_WINDOWS[(variant // 4) % 4]
        clauses = [_cmp(f"ema{fast}_{slow}_atr", "gt", 0), _cmp(f"return_{lookback}", "gt", 0)]
    elif lane == 1:
        level = VOLUME_RATIOS[variant % len(VOLUME_RATIOS)]
        distance = (0, *ATR_DISTANCES)[(variant // len(VOLUME_RATIOS)) % 6]
        clauses = [_cmp("breakout_atr", "gt", distance), _cmp("relative_volume20", "ge", level)]
    elif lane == 2:
        level = RSI_LEVELS[variant % 3]
        distance = ATR_DISTANCES[(variant // 3) % len(ATR_DISTANCES)]
        clauses = [_cmp("rsi14", "le", level), _cmp("support_atr", "le", distance)]
    elif lane == 3:
        window = VOL_WINDOWS[variant % len(VOL_WINDOWS)]
        cap = RATE_LEVELS[(variant // len(VOL_WINDOWS)) % len(RATE_LEVELS)]
        clauses = [_cmp(f"volatility_{window}", "lt", cap), _cmp("flag_resistance", "eq", False)]
    else:
        # A contrarian positive-return challenge can be falsified on the same events as momentum.
        horizon = MOMENTUM_WINDOWS[variant % len(MOMENTUM_WINDOWS)]
        level = RSI_LEVELS[3 + (variant // len(MOMENTUM_WINDOWS)) % 3]
        clauses = [_cmp(f"return_{horizon}", "lt", 0), _cmp("rsi14", "lt", level)]
    return StrategySpec({"all": clauses})
