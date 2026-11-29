"""Retained point-in-time inputs for the V2 experimental replay."""
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from config import PAPER_EQUITIES
from learning_loop import digest, require
from portfolio_events import MarketFrame, Quote, quote_ok
from portfolio_lineage import SessionObservations, SourceStamp
from strategy_worker import FEATURES

MAX_TICKS = 24_000
QUALITY = frozenset(("verified", "synthetic", "unverified"))


def canonical(value):
    if isinstance(value, datetime):
        require(aware(value), "replay timestamps must be timezone aware")
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, Decimal):
        require(value.is_finite(), "nonfinite replay amount")
        if not value:
            return "0"
        plain = format(value, "f")
        return plain.rstrip("0").rstrip(".") if "." in plain else plain
    if isinstance(value, dict):
        return {key: canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    return value


def aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def label(value):
    return isinstance(value, str) and 0 < len(value) <= 128 and value.strip() == value


def content_id(value):
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def amount(value, *, positive=False):
    return (isinstance(value, Decimal) and value.is_finite()
            and value >= 0 and (not positive or value > 0)
            and (not value or -20 <= value.adjusted() <= 15) and value.as_tuple().exponent >= -24)


@dataclass(frozen=True)
class FeatureSample:
    symbol: str
    start: datetime
    end: datetime
    atr: Decimal | None
    values: tuple
    stamp: SourceStamp


@dataclass(frozen=True)
class DiscoveredValue:
    symbol: str
    key: str
    panel: str
    stamp: SourceStamp
    value: Decimal


@dataclass(frozen=True)
class ReplayTick:
    at: datetime
    session_open: datetime
    session_close: datetime
    quotes: tuple = ()
    features: tuple = ()
    cut: datetime | None = None
    discovered: tuple = ()


@dataclass(frozen=True)
class ReplayTape:
    origin: str
    archive: str
    feature_schema: str
    symbols: tuple
    ticks: tuple


def restore_tape(body):
    """Rebuild typed replay inputs from the canonical store representation."""
    timestamp = datetime.fromisoformat

    def source(row):
        return SourceStamp(row["source"], row["sequence"], timestamp(row["observed_at"]),
                           timestamp(row["available_at"]), row["quality"])

    def quote(row):
        return Quote(row["symbol"], timestamp(row["at"]), Decimal(row["bid"]),
                     Decimal(row["ask"]), row["entry_ok"])

    def sample(row):
        return FeatureSample(row["symbol"], timestamp(row["start"]), timestamp(row["end"]),
                             Decimal(row["atr"]) if row["atr"] is not None else None,
                             tuple((name, Decimal(value) if isinstance(value, str) else value)
                                   for name, value in row["values"]), source(row["stamp"]))

    ticks = tuple(
        ReplayTick(timestamp(row["at"]), timestamp(row["session_open"]), timestamp(row["session_close"]),
                   tuple((quote(observation), source(stamp)) for observation, stamp in row["quotes"]),
                   tuple(sample(item) for item in row["features"]),
                   timestamp(row["cut"]) if row["cut"] is not None else None,
                   tuple(DiscoveredValue(item["symbol"], item["key"], item["panel"],
                                         source(item["stamp"]), Decimal(item["value"]))
                         for item in row["discovered"]))
        for row in body["ticks"]
    )
    return ReplayTape(body["origin"], body["archive"], body["feature_schema"], tuple(body["symbols"]), ticks)


def session_ticks(observations, session_open, session_close, decision_polls):
    """Adapt retained lineage observations without applying later corrections.

    Supply an independently selected development archive and an ex-ante schedule
    mapping poll timestamps to completed hourly cuts. Missing polls are explicit.
    """
    require(isinstance(observations, SessionObservations), "expected retained session observations")
    polls = tuple(observations.polls)
    times = {poll.at for poll in polls}
    require(set(decision_polls) <= times, "scheduled decision poll missing from retained grid")
    features = sorted(observations.features, key=lambda row: max(row.decided_at, row.stamp.available_at))
    cursor = 0
    ticks = []
    for poll in polls:
        batch = []
        while cursor < len(features):
            row = features[cursor]
            if max(row.decided_at, row.stamp.available_at) > poll.at:
                break
            require(len(row.flags) == len(FEATURES), "invalid retained Boolean feature schema")
            values = tuple((f"flag_{name}", value) for name, value in zip(FEATURES, row.flags)) + row.numeric
            batch.append(FeatureSample(row.symbol, row.stamp.observed_at - timedelta(hours=1),
                                       row.stamp.observed_at, row.atr, values, row.stamp))
            cursor += 1
        ticks.append(ReplayTick(poll.at, session_open, session_close, tuple(poll.observations),
                                tuple(batch), decision_polls.get(poll.at)))
    require(cursor == len(features), "retained feature receipts exceed supplied poll grid")
    return tuple(ticks)


def _source(stamp, observed, at, origin):
    require(isinstance(stamp, SourceStamp) and label(stamp.source)
            and type(stamp.sequence) is int and 0 <= stamp.sequence < 2**63
            and stamp.quality in QUALITY and aware(stamp.observed_at) and aware(stamp.available_at)
            and stamp.observed_at == observed <= stamp.available_at <= at,
            "source observation is invalid or unavailable at replay poll")
    return stamp.quality == "verified" or (origin == "synthetic" and stamp.quality == "synthetic")


class TapeCursor:
    """Validate the archive in arrival order and construct strictly as-of snapshots."""

    def __init__(self, tape):
        require(isinstance(tape, ReplayTape) and tape.origin in ("synthetic", "retained_development")
                and label(tape.archive) and label(tape.feature_schema) and isinstance(tape.symbols, tuple)
                and bool(tape.symbols) and set(tape.symbols) <= PAPER_EQUITIES
                and tape.symbols == tuple(sorted(set(tape.symbols)))
                and isinstance(tape.ticks, tuple) and 0 < len(tape.ticks) <= MAX_TICKS,
                "invalid replay tape declaration")
        self.tape = tape
        self.previous = None
        self.last_cut = None
        self.sources = {}
        self.features = {}
        self.discovered = {}
        self.latest_quote = {}

    def _identity(self, kind, stamp, value):
        key = (kind, stamp.source, stamp.sequence)
        if key in self.sources:
            require(self.sources[key] == value, "changed replay observation identity")
        else:
            self.sources[key] = value

    def step(self, tick):
        require(isinstance(tick, ReplayTick)
                and all(aware(t) for t in (tick.at, tick.session_open, tick.session_close))
                and tick.session_open <= tick.at <= tick.session_close
                and isinstance(tick.quotes, tuple) and len(tick.quotes) <= len(self.tape.symbols)
                and isinstance(tick.features, tuple) and len(tick.features) <= 128
                and isinstance(tick.discovered, tuple) and len(tick.discovered) <= 128,
                "invalid replay poll")
        if self.previous:
            require(self.previous.at < tick.at, "replay polls must be strictly chronological")
            if (tick.session_open, tick.session_close) != (self.previous.session_open, self.previous.session_close):
                require(self.previous.session_close < tick.session_open, "overlapping replay sessions")
                self.sources.clear()
                self.features.clear()
                self.discovered.clear()
                self.latest_quote.clear()
                self.last_cut = None
        self.previous = tick
        if tick.cut is not None:
            require(aware(tick.cut) and tick.session_open < tick.cut <= tick.at
                    and (tick.cut - tick.session_open).total_seconds() % 3600 == 0
                    and (self.last_cut is None or self.last_cut < tick.cut),
                    "invalid or repeated replay decision cut")
            self.last_cut = tick.cut

        quotes, market = {}, {}
        for quote, stamp in tick.quotes:
            require(isinstance(quote, Quote) and quote.symbol in self.tape.symbols and quote.symbol not in market
                    and aware(quote.at) and type(quote.entry_ok) is bool
                    and amount(quote.bid, positive=True) and amount(quote.ask, positive=True)
                    and quote.bid <= quote.ask, "invalid or duplicate replay quote")
            verified = _source(stamp, quote.at, tick.at, self.tape.origin)
            self._identity("quote", stamp, (stamp, quote))
            previous = self.latest_quote.get(quote.symbol)
            current = (quote, stamp)
            status = "known"
            if not verified:
                status = "unverified"
            elif previous and (quote.at < previous[0].at or (quote.at == previous[0].at and current != previous)):
                status = "out_of_order_or_conflicting"
            elif not tick.session_open <= quote.at <= tick.session_close or not quote_ok(quote, tick.at, False):
                status = "stale_or_outside_session"
            if status == "known":
                quotes[quote.symbol] = quote
                self.latest_quote[quote.symbol] = current
            market[quote.symbol] = {"status": status, "observation": asdict(quote), "source": asdict(stamp)}
        for symbol in self.tape.symbols:
            market.setdefault(symbol, {"status": "missing", "observation": None, "source": None})

        for sample in tick.features:
            require(isinstance(sample, FeatureSample) and sample.symbol in self.tape.symbols
                    and aware(sample.start) and aware(sample.end)
                    and tick.session_open <= sample.start < sample.end <= tick.at
                    and sample.end - sample.start == timedelta(hours=1)
                    and (sample.start - tick.session_open).total_seconds() % 3600 == 0
                    and (sample.atr is None or amount(sample.atr, positive=True))
                    and isinstance(sample.values, tuple) and len(sample.values) <= 128,
                    "invalid replay feature sample")
            names = set()
            for name, value in sample.values:
                require(label(name) and name not in names and
                        (value is None or type(value) is bool or
                         isinstance(value, Decimal) and amount(value.copy_abs())), "invalid replay feature value")
                names.add(name)
            verified = _source(sample.stamp, sample.end, tick.at, self.tape.origin)
            self._identity("feature", sample.stamp, sample)
            key = (sample.symbol, sample.end)
            if verified:
                previous = self.features.get(key)
                require(previous is None or previous == sample, "conflicting feature inputs for completed cut")
                self.features[key] = sample
        for row in tick.discovered:
            require(isinstance(row, DiscoveredValue) and row.symbol in self.tape.symbols
                    and isinstance(row.key, str) and row.key.startswith("feature/") and content_id(row.key[8:])
                    and content_id(row.panel)
                    and isinstance(row.value, Decimal) and amount(row.value.copy_abs())
                    and isinstance(row.stamp, SourceStamp) and aware(row.stamp.observed_at)
                    and row.stamp.source == digest([row.panel, row.key])
                    and tick.session_open < row.stamp.observed_at <= tick.session_close
                    and (row.stamp.observed_at - tick.session_open).total_seconds() % 3600 == 0,
                    "invalid discovered feature observation")
            observed = row.stamp.observed_at
            verified = _source(row.stamp, observed, tick.at, self.tape.origin)
            self._identity("discovered", row.stamp, row)
            if verified:
                key = row.symbol, observed
                values = self.discovered.setdefault(key, {})
                require(row.key not in values or values[row.key] == row, "conflicting discovered feature observation")
                values[row.key] = row
        samples = {symbol: (self.features.get((symbol, tick.cut)),
                            self.discovered.get((symbol, tick.cut), {})) for symbol in self.tape.symbols}
        frame = MarketFrame(tick.at, tick.session_open, tick.session_close, quotes=quotes.values())
        return frame, market, samples
