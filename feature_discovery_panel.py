"""Freeze a bounded, development-only panel from the original observation ledger."""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, timedelta
import math
import time

import numpy as np
import pandas as pd

from experiment_store import ExperimentIntegrityError, append, needed, read
from feature_expression import CRYPTO, INSTRUMENTS, NONFINITE, READY, SELF, UNITS, Values
from learning_loop import digest
from market_time import equity_sessions
from paper_store import db

PANEL = "feature_discovery_panel"
VERSION = "phoenix-feature-panel-v1"
MAX_DAYS = 180
HOUR = 3600
NS = 10**9
GRACE = 120
FIELDS = tuple(UNITS)
SQL_FIELDS = "o,h,l,c,v"


def _instant(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tz is None:
        raise ValueError("observation times require an explicit UTC offset")
    return stamp.tz_convert("UTC")


def scope(symbol):
    return "crypto" if symbol in CRYPTO else "equity"


def _grid(market, first, last, cutoff):
    if market == "equity":
        return [(end, session.label) for session in equity_sessions(first, last + timedelta(days=1))
                for start, end in zip((session.opened, *session.cuts), session.cuts)
                if end - start == HOUR and end <= cutoff]
    midnight = int(pd.Timestamp(first, tz="UTC").timestamp())
    grid = []
    for offset in range((last - first).days + 1):
        day = (first + timedelta(days=offset)).isoformat()
        grid.extend((end, day) for end in range(midnight, midnight + 24 * HOUR, HOUR) if end <= cutoff)
        midnight += 24 * HOUR
    return grid


def _protected(conn, markets, first, last):
    protected = {market: set() for market in markets}
    # Registered prospective periods remain out of development even without a historical partition row.
    for (identity,) in conn.execute("SELECT id FROM experiment_records WHERE kind='campaign'"):
        campaign = needed(conn, "campaign", identity)
        if digest(campaign) != identity:
            raise ExperimentIntegrityError("campaign identity mismatch")
        market = campaign["scope"]
        if market in protected:
            protected[market].update(day for day, _, _ in campaign["calendar"] if first <= day <= last)
    for market in markets:
        rows = conn.execute("""SELECT kind,id FROM experiment_records
            WHERE kind IN ('partition','consumption') AND id BETWEEN ? AND ?""",
                            (market + "/" + first, market + "/" + last))
        for kind, key in rows:
            record = needed(conn, kind, key)
            if kind == "consumption" or record.get("role") != "development":
                protected[market].add(key.split("/", 1)[1])
    return protected


def _allowed(market, end, day, protected):
    if day in protected[market]:
        return False
    # A bar at UTC midnight starts in the previous partition.
    if market == "crypto" and end % (24 * HOUR) == 0:
        prior = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        return prior not in protected[market]
    return True


def _read_rows(conn, instruments, grids, protected, as_of):
    eligible = {market: dict((end, day) for end, day in grid if _allowed(market, end, day, protected))
                for market, grid in grids.items()}
    kept = []
    for symbol in instruments:
        market = scope(symbol)
        kind = "UTC_1h" if market == "crypto" else "XNYS_1m"
        allowed = eligible[market]
        by_date = {}
        for end, day in allowed.items():
            by_date.setdefault(day, []).append(end)
        for ends in by_date.values():
            stamps = [pd.Timestamp(end, unit="s", tz="UTC").isoformat() for end in ends]
            # Read only exact allowed cuts. Protected source values never enter Python or the manifest.
            query = f"""SELECT t,interval_start,interval_end,received_at,content_hash,feed,{SQL_FIELDS}
                         FROM usable_bars WHERE symbol=? AND interval_kind=? AND content_hash IS NOT NULL
                         AND t IN ({','.join('?' for _ in stamps)})
                         AND julianday(received_at)<=julianday(?) ORDER BY t"""
            for row in conn.execute(query, (symbol, kind, *stamps, as_of.isoformat())):
                observed, start, end, received = map(_instant, row[:4])
                if observed != end or end.value % NS or end.value // NS not in allowed or end - start != pd.Timedelta(hours=1):
                    raise ExperimentIntegrityError("source interval does not match scheduled completed bar")
                if received < end:
                    raise ExperimentIntegrityError("observation was recorded before its interval completed")
                if received > as_of:
                    continue
                if not row["feed"] or len(row["feed"]) > 128:
                    raise ExperimentIntegrityError("missing or oversized observation feed identity")
                kept.append([symbol, end.value // NS, received.value, row["content_hash"], row["feed"], *row[6:]])
        # Exposure covers event and input period for retained original observations only.
        days = {allowed[item[1]] for item in kept if item[0] == symbol}
        if market == "crypto":
            days |= {(date.fromisoformat(allowed[item[1]]) - timedelta(days=1)).isoformat()
                     for item in kept if item[0] == symbol and item[1] % (24 * HOUR) == 0}
        for day in sorted(days):
            append(conn, "partition", market + "/" + day, {"role": "development"})
    return kept


def freeze_panel(path, target, peers, first, last, as_of, *, clock=time.time):
    """Seal point-in-time development input. All writes use the existing research store."""
    if target not in INSTRUMENTS - {"SPY"} or not isinstance(peers, (tuple, list)):
        raise ValueError("unknown target or peers")
    if (len(peers) > 6 or len(set(peers)) != len(peers) or target in peers
            or any(symbol not in INSTRUMENTS for symbol in peers)):
        raise ValueError("invalid peer cohort")
    if type(first) is not date or type(last) is not date or not 0 <= (last - first).days < MAX_DAYS:
        raise ValueError("invalid discovery window")
    observed = _instant(as_of)
    now = clock()
    if not math.isfinite(now) or observed.timestamp() > now or last > observed.date():
        raise ValueError("snapshot bounds extend into the future")
    instruments = [target, *sorted(peers)]
    markets = sorted({scope(symbol) for symbol in instruments})
    cutoff = observed.value // NS - GRACE
    grids = {market: _grid(market, first, last, cutoff) for market in markets}
    with db(path, True) as conn:
        protected = _protected(conn, markets, (first - timedelta(days=1)).isoformat(), last.isoformat())
        raw = _read_rows(conn, instruments, grids, protected, observed)
        base = grids[scope(target)]
        days = sorted({day for end, day in base if _allowed(scope(target), end, day, protected)})
        if len(days) < 16:
            raise ValueError("at least sixteen eligible development sessions required")
        # Balance chronological development blocks before looking at candidate outcomes.
        blocks = [part.tolist() for part in np.array_split(np.asarray(days), 4)]
        panel = {"version": VERSION, "target": target, "instruments": instruments, "first": first.isoformat(),
                 "last": last.isoformat(), "as_of": observed.isoformat(), "grace_seconds": GRACE,
                 "protected": {market: sorted(days) for market, days in protected.items()},
                 "grids": {market: [list(item) for item in items] for market, items in grids.items()},
                 "blocks": blocks, "observations": raw}
        ident = digest(panel)
        append(conn, PANEL, ident, panel)
    return ident


def read_panel(path, identity):
    with db(path) as conn:
        panel = needed(conn, PANEL, identity)
        actual = _protected(conn, panel["grids"],
                            (date.fromisoformat(panel["first"]) - timedelta(days=1)).isoformat(), panel["last"])
        # A newly registered protection declaration cannot be bypassed with an older snapshot.
        if any(set(panel["protected"][market]) != days for market, days in actual.items()):
            raise ExperimentIntegrityError("protected discovery partitions changed")
    if digest(panel) != identity or panel["version"] != VERSION:
        raise ExperimentIntegrityError("feature panel identity or version mismatch")
    return panel


@dataclass
class MarketPanel:
    """Frozen observation arrays. Cross-market joins never select a later or superseded slot."""
    body: dict

    def __post_init__(self):
        stored = self.body
        target = stored["target"]
        self.target = target
        self.market = scope(target)
        grid = stored["grids"][self.market]
        self.ends = np.array([end for end, _ in grid], dtype=np.int64)
        self.days = np.array([day for _, day in grid])
        self.cutoff = (self.ends + stored["grace_seconds"]) * NS
        protected = {market: set(days) for market, days in stored["protected"].items()}
        allowed = np.array([_allowed(self.market, end, day, protected) for end, day in grid])
        self.segments = np.cumsum(~allowed)
        self.scoped_times = {market: [x[0] for x in slots] for market, slots in stored["grids"].items()}
        self.observations = {(symbol, end): (received, values)
                             for symbol, end, received, _, _, *values in stored["observations"]}
        self._inputs = {}
        self.labels = np.full(len(grid), np.nan)
        close = self.input(SELF, "close").value
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            change = close[1:] / close[:-1] - 1
        self.expected_labels = np.zeros(len(grid), dtype=bool)
        self.expected_labels[:-1] = (self.days[1:] == self.days[:-1]) & allowed[:-1] & allowed[1:]
        self.labels[:-1] = np.where(self.expected_labels[:-1] & np.isfinite(change), change, np.nan)

    def input(self, asset, field):
        if (asset, field) in self._inputs:
            return self._inputs[asset, field]
        symbol = self.target if asset == SELF else asset
        if symbol not in self.body["instruments"]:
            raise ValueError("expression input outside the frozen cohort")
        observed_grid = self.scoped_times[scope(symbol)]
        output = Values.empty(len(self.ends))
        column = FIELDS.index(field)
        allowed = self.body["protected"][self.market]
        for i, end in enumerate(self.ends):
            if self.days[i] in allowed:
                continue
            # The scheduled quote catches gaps. We never fall back to the last observed quote.
            k = bisect_right(observed_grid, end) - 1
            if k < 0 or end - observed_grid[k] >= HOUR:
                continue
            known = self.observations.get((symbol, observed_grid[k]))
            if known is None or known[0] > self.cutoff[i]:
                continue
            value = known[1][column]
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                output.status[i] = NONFINITE
            else:
                output.value[i], output.availability[i], output.status[i] = value, known[0], READY
        self._inputs[asset, field] = output
        return output

    def inputs(self, expression):
        return {ref: self.input(*ref) for ref in expression.root.references()}
