"""Deterministic fixtures for experimental point-in-time feature discovery."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from experiment_store import ExperimentIntegrityError, append
from feature_discovery import (_assess, _enumerate, advance_search, export_feature)
from feature_discovery_panel import MarketPanel, freeze_panel, read_panel
from feature_expression import (NAT, NONFINITE, READY, VERSION, ZERO_DIVISION, Expression, Values, evaluate)
from learning_loop import digest
from market_observations import record_observation
from market_time import equity_sessions
from paper_store import db, get, init, put

FIRST, LAST = date(2025, 1, 6), date(2025, 4, 4)
AS_OF = datetime(2025, 4, 5, 12, tzinfo=timezone.utc)
NOW = AS_OF.timestamp()
PEERS = ("BTC/USD", "SPY")
TRAINING = "2025-04-05"


def ts(value):
    return pd.Timestamp(value, unit="s", tz="UTC")


def expression(body):
    return Expression.from_dict({"version": VERSION, "expression": body})


def input_node(asset, field):
    return {"op": "input", "asset": asset, "field": field}


def op(name, *args, span=None):
    return {"op": name, "args": list(args), **({"periods": span} if span is not None else {})}


def equity_grid(first=FIRST, last=LAST):
    return [(end, day.label) for day in equity_sessions(first, last + timedelta(days=1))
            for start, end in zip((day.opened, *day.cuts), day.cuts) if end - start == 3600]


def bar(conn, symbol, end, close, volume, *, receipt=None):
    kind = "UTC_1h" if "/" in symbol else "XNYS_1m"
    time = ts(end)
    inputs = dict(open=close * .9998, close=close, high=close * 1.001, low=close * .999,
                  volume=volume, feed="synthetic-v2", interval_start=time - pd.Timedelta(hours=1),
                  interval_end=time, interval_kind=kind, received_at=ts(end + 8 if receipt is None else receipt).isoformat())
    record_observation(conn, symbol, time.isoformat(), inputs)


def fixture(path, *, mode="planted", protected=(), mutate_protected=False, future=False,
            missing=None, late=None, change_after=None):
    """Target next-bar return contains a volume-scaled BTC move observed before the decision."""
    grid = equity_grid()
    rng = np.random.default_rng(21)
    start = int(pd.Timestamp(FIRST, tz="UTC").timestamp())
    stop = int(pd.Timestamp(LAST + timedelta(days=1), tz="UTC").timestamp())
    times = range(start, stop, 3600)
    btc = 100 * np.exp(np.cumsum(rng.normal(0, .003, len(times))))
    spy = 500 * np.exp(np.cumsum(rng.normal(0, .004, len(grid))))
    volumes = rng.uniform(50, 2000, len(grid))
    noise = rng.normal(0, .00015 if mode != "noise" else .008, len(grid))
    prices = np.full(len(grid), 100.)
    aligned = np.array([btc[(end - start) // 3600] for end, _ in grid])
    for i in range(4, len(grid) - 1):
        link = (aligned[i] / aligned[i - 1] - 1) * (volumes[i] / volumes[i - 3:i + 1].mean())
        sign = -1 if mode == "shift" and i >= len(grid) // 2 else 1
        known = link * sign if mode != "noise" and grid[i][1] == grid[i + 1][1] else 0.
        prices[i + 1] = prices[i] * (1 + known + noise[i])
    with db(path, True) as c:
        for i, (end, day) in enumerate(grid):
            multiplier = 2 if mutate_protected and ("equity", day) in protected else 1
            bar(c, "AAPL", end, prices[i] * multiplier, volumes[i])
            bar(c, "SPY", end, spy[i] * multiplier, 1000.)
        for i, end in enumerate(times):
            day = ts(end).date().isoformat()
            multiplier = 2 if (mutate_protected and ("crypto", day) in protected
                               or change_after is not None and end > change_after) else 1
            if end != missing:
                bar(c, "BTC/USD", end, btc[i] * multiplier, 1000., receipt=end + 1930 if end == late else None)
        if future:
            bar(c, "BTC/USD", stop + 3 * 3600, 50_000., 20_000.)
            bar(c, "AAPL", ts(grid[-1][0]).value // 10**9 + 4 * 86400, 500., 999.)
        for market, day in protected:
            append(c, "partition", market + "/" + day, {"role": "reserved"})


class FeatureExpressionTests(unittest.TestCase):
    def test_math_and_units_use_deterministic_window(self):
        close, spy = input_node("self", "close"), input_node("SPY", "close")
        values = np.array([1., 2., 3., 4., 5.])
        inputs = {("self", "close"): Values(values, np.arange(5), np.zeros(5, dtype=np.uint8)),
                  ("SPY", "close"): Values(2 * values, np.arange(5) + 1, np.zeros(5, dtype=np.uint8))}
        grid = np.zeros(5)
        formulas = [
            (op("add", close, spy), 15.), (op("difference", spy, close), 5.),
            (op("ratio", spy, close), 2.), (op("multiply", close, spy), 50.),
            (op("lag", close, span=2), 3.), (op("mean", close, span=3), 4.),
            (op("volatility", close, span=3), np.sqrt(2 / 3)), (op("slope", close, span=3), 1.),
            (op("standardize", close, span=3), np.sqrt(3 / 2)),
            (op("correlation", close, spy, span=3), 1.),
        ]
        for body, expected in formulas:
            with self.subTest(op=body["op"]):
                feature = expression(body)
                actual = evaluate(feature, grid, inputs)
                self.assertEqual(actual.status[-1], READY)
                self.assertAlmostEqual(actual.value[-1], expected)
                self.assertEqual(feature.identity, Expression.from_dict(feature.to_dict()).identity)
        self.assertEqual(expression(op("multiply", close, spy)).identity, expression(op("multiply", spy, close)).identity)
        self.assertEqual(expression(op("slope", close, span=3)).metadata()["units"]["scheduled_observation"], -1)
        self.assertEqual(expression(op("lag", op("mean", close, span=3), span=2)).metadata()["history"], 5)

    def test_invalid_operations_never_produce_usable_numeric_values(self):
        own = input_node("self", "close")
        literal = {"op": "literal", "value": 0}
        for bad in (op("ratio", own, literal), op("lag", own, span=-1),
                    op("add", own, input_node("self", "volume")), op("eval", own),
                    op("mean", op("lag", op("lag", own, span=32), span=32), span=32),
                    input_node("UNREGISTERED", "close"), input_node("self", "next_close")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                expression(bad)
        array = np.array([1., 2., 0., 1e308, 1e308])
        inputs = {("self", "close"): Values(array, np.arange(len(array)), np.zeros(len(array), dtype=np.uint8))}
        segments = np.zeros(len(array))
        invalid = evaluate(expression(op("ratio", own, own)), segments, inputs)
        self.assertEqual((invalid.status[2], invalid.availability[2]), (ZERO_DIVISION, NAT))
        overflow = evaluate(expression(op("multiply", own, own)), segments, inputs)
        self.assertEqual(overflow.status[-1], NONFINITE)
        array[-1] = np.inf
        self.assertEqual(evaluate(expression(own), segments, inputs).status[-1], NONFINITE)


class PortfolioDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def panel(self, name, **kwargs):
        path = init(self.folder / (name + ".sqlite"))
        fixture(path, **kwargs)
        ident = freeze_panel(path, "AAPL", PEERS, FIRST, LAST, AS_OF, clock=lambda: NOW)
        return path, ident

    def advance(self, path, ident, limit):
        return advance_search(path, ident, limit=limit, clock=lambda: NOW)

    def test_finds_planted_interaction_and_replays_frozen_export(self):
        path, ident = self.panel("plant")
        report = self.advance(path, ident, 25)
        planted = report["trials"][4]
        self.assertEqual("interaction", planted["family"])
        self.assertEqual(planted["status"], "promising")
        self.assertGreater(planted["score"], .95)
        self.assertTrue(all(fold["score"] > .95 for fold in planted["folds"]))
        self.assertTrue(any(row["mode"] == "mutation" and row["parents"] for row in report["trials"]))
        self.assertTrue(any(row["mode"] == "combination" and len(row["parents"]) == 2
                            for row in report["trials"]))
        self.assertEqual(set(row["family"] for row in report["trials"]), {
            "cross_market", "momentum", "shape", "dispersion", "interaction"})
        artifact = export_feature(path, planted["job"])
        self.assertEqual(artifact, export_feature(path, planted["job"]))
        self.assertEqual(artifact["values_digest"], planted["values_digest"])
        self.assertEqual(artifact["identity"], planted["candidate"])
        self.assertTrue(np.isfinite(float.fromhex(artifact["threshold"]["value"])))
        self.assertIn(["BTC/USD", "close"], artifact["metadata"]["inputs"])
        for end, as_of, value, status in artifact["values"]:
            if status == "ready":
                self.assertLessEqual(as_of, (end + 120) * 10**9)
                self.assertTrue(np.isfinite(float.fromhex(value)))
        with db(path) as c:
            self.assertEqual(int(get(c, "development_reserved/" + TRAINING)), 25)

    def test_noise_and_sign_reversal_do_not_earn_same_claim(self):
        path, ident = self.panel("noise", mode="noise")
        trials = self.advance(path, ident, 17)["trials"]
        self.assertFalse(any(row["status"] == "promising" for row in trials))
        path, ident = self.panel("shift", mode="shift")
        target = self.advance(path, ident, 5)["trials"][4]
        self.assertEqual(target["reason"], "weak_or_unstable")
        self.assertLess(min(fold["score"] for fold in target["folds"]), -.9)

    def test_protected_values_and_future_rows_do_not_change_search(self):
        reserved = (("equity", "2025-02-03"), ("crypto", "2025-02-04"))
        path, ident = self.panel("hidden", protected=reserved)
        alternate, same = self.panel("hidden_changed", protected=reserved, mutate_protected=True, future=True)
        self.assertEqual(ident, same)
        self.assertEqual(self.advance(path, ident, 8), self.advance(alternate, same, 8))
        market = MarketPanel(read_panel(path, ident))
        own = expression(op("mean", input_node("self", "close"), span=3))
        result = evaluate(own, market.segments, market.inputs(own))
        slots = np.flatnonzero(market.days == "2025-02-04")
        self.assertTrue(np.isnan(result.value[slots[0]:slots[0] + 2]).all())
        self.assertFalse(np.isnan(result.value[slots[2]]))
        with db(path, True) as c:
            day = "2025-02-05"
            manifest = {"scope": "equity", "calendar": [[day, 0, 1]]}
            append(c, "campaign", digest(manifest), manifest)
        with self.assertRaisesRegex(ExperimentIntegrityError, "partitions changed"):
            self.advance(path, ident, 1)

    def test_later_changes_cannot_rewrite_earlier_feature_values(self):
        end, _ = equity_grid()[140]
        original, first = self.panel("original")
        revised, second = self.panel("revised", change_after=end)
        self.assertNotEqual(first, second)
        candidate = expression(_enumerate(0, 0, list(PEERS)))
        panel = MarketPanel(read_panel(original, first))
        other = MarketPanel(read_panel(revised, second))
        left = evaluate(candidate, panel.segments, panel.inputs(candidate))
        right = evaluate(candidate, other.segments, other.inputs(candidate))
        mask = panel.ends <= end
        np.testing.assert_array_equal(left.value[mask], right.value[mask])
        np.testing.assert_array_equal(left.availability[mask], right.availability[mask])
        self.assertGreater(np.nanmax(np.abs(left.value[~mask] - right.value[~mask])), .01)

    def test_missing_and_late_anchor_slots_never_backfill(self):
        end, _ = equity_grid()[20]
        missing = end - end % 3600
        later = missing + 3600
        path, ident = self.panel("gaps", missing=missing, late=later)
        market = MarketPanel(read_panel(path, ident))
        source = market.input("BTC/USD", "close")
        i = int(np.flatnonzero(market.ends == end)[0])
        self.assertTrue(np.isnan(source.value[i:i + 2]).all())
        self.assertEqual(source.status[i + 2], READY)
        self.assertLess(source.availability[i - 1], market.cutoff[i - 1])
        self.assertNotIn(missing, [row[1] for row in market.body["observations"] if row[0] == "BTC/USD"])

    def test_crypto_target_aligns_equity_without_overnight_forward_fill(self):
        path, _ = self.panel("reverse")
        ident = freeze_panel(path, "BTC/USD", ["SPY"], FIRST, LAST, AS_OF, clock=lambda: NOW)
        market = MarketPanel(read_panel(path, ident))
        series = market.input("SPY", "close")
        last_full, _ = equity_grid()[5]
        following = last_full + 3600 - last_full % 3600
        slot = int(np.flatnonzero(market.ends == following)[0])
        self.assertEqual(series.status[slot], READY)
        self.assertEqual(series.availability[slot], (last_full + 8) * 10**9)
        self.assertTrue(np.isnan(series.value[slot + 1]))
        self.assertFalse(np.isfinite(market.labels[market.ends % (24 * 3600) == 23 * 3600]).any())

    def test_source_receipt_cannot_predate_observation(self):
        path = init(self.folder / "future-clock.sqlite")
        fixture(path)
        end, _ = equity_grid()[10]
        aligned = end - end % 3600
        with db(path, True) as c:
            # A distinct instrument has a forged pre-close receipt for an otherwise eligible interval.
            bar(c, "ETH/USD", aligned, 100., 20., receipt=aligned - 1)
        with self.assertRaisesRegex(ExperimentIntegrityError, "before its interval completed"):
            freeze_panel(path, "AAPL", ["ETH/USD"], FIRST, LAST, AS_OF, clock=lambda: NOW)

    def test_affine_duplicates_are_rejected_on_same_development_mask(self):
        path, ident = self.panel("duplicate")
        market = MarketPanel(read_panel(path, ident))
        definition = _enumerate(4, 0, list(PEERS))
        initial = _assess(market, expression(definition), {})
        alternative = expression(op("multiply", definition, {"op": "literal", "value": 2}))
        rejected = _assess(market, alternative, {initial["behavior"]: expression(definition).identity})
        self.assertEqual(rejected["reason"], "duplicate_behavior")

    def test_restart_resumes_reserved_job_and_exhausts_shared_budget(self):
        path, ident = self.panel("restart")
        with patch("feature_discovery.run_next", return_value=None):
            deferred = self.advance(path, ident, 1)
        self.assertEqual((deferred["state"], deferred["trials"][0]["status"]), ("worker_busy", "queued"))
        restarted = self.advance(path, ident, 8)
        comparison, same = self.panel("uninterrupted")
        self.assertEqual(restarted, self.advance(comparison, same, 8))
        with db(path, True) as c:
            self.assertEqual(int(get(c, "development_reserved/" + TRAINING)), 8)
            put(c, "development_reserved/" + TRAINING, 99)
        cap = self.advance(path, ident, 4)
        self.assertEqual(cap["state"], "budget")
        self.assertEqual(len(cap["trials"]), 9)
        with db(path) as c:
            self.assertEqual(int(get(c, "development_reserved/" + TRAINING)), 100)
            self.assertEqual(c.execute("SELECT count(*) FROM research_candidate_slots").fetchone()[0], 9)
