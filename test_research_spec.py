"""Development-only synthetic acceptance checks for the bounded feature language."""
import unittest

import numpy as np
import pandas as pd

from hourly_features import enrich
from research_spec import FEATURE_REGISTRY, NUMERIC_VERSION, StrategySpec, propose_spec, research_features


def bars(symbol="A", periods=320):
    index = pd.MultiIndex.from_product(
        [[symbol], pd.date_range("2025-02-01", periods=periods, freq="h", tz="UTC")],
        names=["symbol", "timestamp"])
    n = np.arange(periods)
    price = 10 + n / 20 + np.sin(n / 3)
    frame = pd.DataFrame({"open": price, "high": price + 1, "low": price - 1, "close": price,
                          "volume": 200 + n, "interval_kind": "UTC_1h"}, index=index)
    frame["interval_end"] = index.get_level_values("timestamp")
    return frame


def comparison(name="rsi14", op="le", value=30):
    return {"feature": name, "op": op, "value": value}


class ResearchSpecTests(unittest.TestCase):
    def test_language_bounds_and_canonical_identity(self):
        a, b = comparison(), comparison("return_3", "gt", 0)
        canonical = StrategySpec({"all": [a, b]})
        self.assertEqual(canonical, StrategySpec({"all": [b, dict(a, value=30.0)]}))
        self.assertEqual(canonical, StrategySpec.from_dict(canonical.to_dict()))
        self.assertNotEqual(canonical.identity, canonical.ablation().identity)
        for invalid in [comparison("unregistered"), comparison(value=True), comparison(value=np.nan),
                        comparison(value=31), comparison(op="exec"), {"all": [a] * 7},
                        {"any": [{"all": [a] * 5}, a, a]}, {"not": {"not": {"not": b}}},
                        {"python": "return True"}, comparison("flag_volume", "gt", True),
                        comparison("flag_volume", "eq", 1), dict(a, script="unknown")]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                StrategySpec(invalid)
        with self.assertRaises(ValueError):
            StrategySpec.from_dict({"version": "stale", "when": a})
        # Modifying a decoded manifest cannot alter a registered specification.
        canonical.to_dict()["when"].clear()
        self.assertEqual(canonical.to_dict()["version"], NUMERIC_VERSION)

    def test_frozen_behavior_unknown_and_exploration(self):
        predicate = comparison("rsi14", "le", 30)
        spec = StrategySpec(predicate)
        equivalent = StrategySpec({"not": comparison("rsi14", "gt", 30)})
        self.assertNotEqual(spec.identity, equivalent.identity)
        self.assertEqual(spec.behavior, equivalent.behavior)
        self.assertNotEqual(spec.behavior, StrategySpec(comparison(value=20)).behavior)
        self.assertEqual(propose_spec(0, 0).behavior,
                         "numerical-probes-1/9069890d38101cdfdafa85d37ba2cf610142ac6b03b09d445bbeb45fe1762e96")
        for lane in range(5):
            self.assertNotEqual(propose_spec(lane, 0).behavior, propose_spec(lane, 1).behavior)
        self.assertEqual(len({propose_spec(lane, 0).behavior for lane in range(5)}), 5)
        for lane, variant in ((5, 0), (-1, 0), (1, -1), (True, 1)):
            with self.assertRaises(ValueError):
                propose_spec(lane, variant)
        f = pd.DataFrame({"rsi14": [10., 40., np.nan, np.inf], "flag_volume": [1, 0, 1, 2]})
        self.assertEqual(spec.signals(f).tolist(), [True, False, pd.NA, pd.NA])
        composite = StrategySpec({"any": [predicate, comparison("flag_volume", "eq", True)]})
        self.assertTrue(composite.signals(f).iloc[0])
        self.assertTrue(composite.signals(f.drop(columns="flag_volume")).isna().all())
        self.assertTrue(spec.signals(pd.DataFrame({"rsi14": [True]})).isna().all())

    def test_temporal_prefix_readiness_and_units(self):
        raw = bars()
        frame = enrich(raw)
        computed = research_features(frame)
        self.assertEqual(set(computed.columns), set(FEATURE_REGISTRY))
        self.assertTrue(computed.iloc[:300].isna().all().all())
        self.assertTrue(computed.spread_bps.isna().all())
        final = computed.iloc[-1]
        self.assertAlmostEqual(final.return_3, raw.close.iloc[-1] / raw.close.iloc[-4] - 1)
        self.assertAlmostEqual(final.relative_volume20, raw.volume.iloc[-1] / raw.volume.iloc[-21:-1].mean())
        self.assertAlmostEqual(final.breakout_atr,
                               (raw.close.iloc[-1] - raw.high.iloc[-31:-1].max()) / frame.atr.iloc[-1])
        pd.testing.assert_frame_equal(computed.iloc[:-1], research_features(enrich(raw.iloc[:-1])))
        b = bars("B")
        b["close"] = b["close"].iloc[::-1].to_numpy()
        b["open"], b["high"], b["low"] = b.close, b.close + 1, b.close - 1
        grouped = research_features(enrich(pd.concat([b, raw])))
        pd.testing.assert_frame_equal(computed, grouped.loc[["A"]])
        # The quote has an attributed feed and known event and receipt times at bar close.
        frame["quote_at"] = frame.interval_end - pd.Timedelta(seconds=2)
        frame["quote_received_at"] = frame.interval_end
        frame["quote_source"], frame["bid"], frame["ask"] = "synthetic-quote", 100., 100.1
        frame.iloc[-1, frame.columns.get_loc("quote_received_at")] += pd.Timedelta(seconds=1)
        quoted = research_features(frame).spread_bps
        self.assertAlmostEqual(quoted.iloc[-2], 20000 * 0.1 / 200.1)
        self.assertTrue(pd.isna(quoted.iloc[-1]))

    def test_gap_resets_prior_knowledge_without_crossing_instruments(self):
        raw = bars(periods=630).drop(index=bars(periods=630).index[310])
        result = research_features(enrich(raw))
        self.assertTrue(result.return_3.iloc[300:310].notna().all())
        self.assertTrue(result.iloc[310:610].isna().all().all())
        self.assertTrue(result.return_3.iloc[610:].notna().all())
        enriched = enrich(raw)
        enriched["interval_end"] += pd.Timedelta(hours=1)
        with self.assertRaises(ValueError):
            research_features(enriched)


if __name__ == "__main__":
    unittest.main()
