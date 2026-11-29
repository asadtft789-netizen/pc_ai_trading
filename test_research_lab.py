import json
import unittest

import numpy as np
import pandas as pd

from config import Settings
from market_time import equity_sessions
from research_lab import endpoint, evaluate_experiment
from research_spec import StrategySpec


class DevelopmentLabTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings.load()
        self.times = pd.date_range("2026-01-02", periods=220, freq="h", tz="UTC")
        index = pd.MultiIndex.from_product([["AAPL"], self.times], names=["symbol", "timestamp"])
        i = np.arange(len(index))
        # Low entry open next interval, high exit open one interval after entry.
        prices = np.where(i % 4 == 2, 104., 100.)
        self.panel = pd.DataFrame({"open": prices, "close": prices}, index=index)
        self.features = pd.DataFrame({"return_3": (i % 4 == 0).astype(float),
                                      "rsi14": np.full(len(index), 10.)}, index=index)
        self.routing = {t.isoformat(): "trend_up" for t in self.times}
        self.spec = StrategySpec({"all": [{"feature": "return_3", "op": "gt", "value": 0},
                                          {"feature": "rsi14", "op": "lt", "value": 30}]})
        self.request = {"spec": self.spec.to_dict(), "scope": "trend_up", "origin": "synthetic",
                        "protocol": {"symbols": ["AAPL"], "endpoint": endpoint("screen")},
                        "experiment": "screen"}

    def run_lab(self):
        result = evaluate_experiment(self.request, self.panel, self.features, self.routing, self.settings)
        json.dumps(result, allow_nan=False)
        return result

    def test_known_return_and_extra_delay_have_opposite_signs(self):
        screen = self.run_lab()
        self.assertEqual(screen["direction"], "supports", screen)
        self.assertEqual(screen["control"]["net_usd"], 0)
        self.request.update(experiment="delay")
        self.request["protocol"]["endpoint"] = endpoint("delay")
        delayed = self.run_lab()
        self.assertEqual(delayed["direction"], "challenges", delayed)
        self.assertEqual(delayed["counterfactual"]["metrics"], screen["candidate"])
        self.assertEqual(delayed["origin"], "synthetic")

    def test_ablation_compares_same_calendar_and_costs(self):
        self.request.update(experiment="ablation")
        self.request["protocol"]["endpoint"] = endpoint("ablation")
        # Keep a strictly larger number of candidate-control decision disagreements.
        self.features["rsi14"] = np.where(np.arange(len(self.features)) % 8 == 0, 10., 60.)
        result = self.run_lab()
        self.assertEqual(result["direction"], "challenges", result)
        self.assertLess(result["candidate"]["episodes"], result["control"]["episodes"])
        self.assertEqual(result["counterfactual"]["metrics"], result["control"])

    def test_incomplete_feature_calendar_and_cohort_are_inconclusive(self):
        self.features.iloc[104, 0] = np.nan
        self.assertEqual(self.run_lab()["reason"], "missing_features_after_warmup")
        self.panel = self.panel.drop(self.panel.index[51])
        self.assertEqual(self.run_lab()["reason"], "missing_synthetic_interval")
        self.request["protocol"]["symbols"].append("MSFT")
        self.assertEqual(self.run_lab()["reason"], "incomplete_cohort")

    def test_common_cohort_warmup_and_late_symbol(self):
        # A profitable AAPL history cannot stand in for missing MSFT controls.
        other_panel = self.panel.rename(index={"AAPL": "MSFT"}, level="symbol")
        other_features = self.features.rename(index={"AAPL": "MSFT"}, level="symbol")
        other_features["return_3"] = np.nan
        self.panel = pd.concat([self.panel, other_panel])
        self.features = pd.concat([self.features, other_features])
        self.request["protocol"]["symbols"].append("MSFT")
        unavailable = self.run_lab()
        self.assertEqual(unavailable["outcome"], "inconclusive")
        self.assertEqual(unavailable["reason"], "no_common_cohort_readiness")
        self.assertEqual(unavailable["coverage"]["ready_by_symbol"]["MSFT"], 0)
        # A late starting feature leaves only the jointly comparable tail.
        self.features.loc[("MSFT", self.times[-8:]), "return_3"] = 1.0
        sparse = self.run_lab()
        self.assertEqual(sparse["outcome"], "inconclusive")
        self.assertLessEqual(sparse["coverage"]["jointly_ready_events"], 16)
        self.assertLessEqual(sparse["candidate"]["episodes"], 3)

    def test_conflicting_symbol_signals_cannot_manufacture_differing_exposure(self):
        self.request.update(experiment="ablation")
        self.request["protocol"]["endpoint"] = endpoint("ablation")
        self.request["protocol"]["symbols"].append("MSFT")
        other_panel = self.panel.rename(index={"AAPL": "MSFT"}, level="symbol")
        other_features = self.features.rename(index={"AAPL": "MSFT"}, level="symbol")
        # Both arms select AAPL every time MSFT requests the same shared capital.
        other_features["rsi14"] = 80.
        self.panel = pd.concat([self.panel, other_panel])
        self.features = pd.concat([self.features, other_features])
        result = self.run_lab()
        self.assertGreaterEqual(result["coverage"]["differing_timestamps"], 10)
        self.assertEqual(result["coverage"]["differing_episodes"], 0)
        self.assertEqual(result["outcome"], "inconclusive")

    def test_guard_ablation_replays_cash_abstention_against_original_signal(self):
        from hourly_features import ALL_READY, feature_column
        from strategy_worker import FEATURES, SEED

        self.panel = self.panel.assign(history_ready=True, readiness_mask=ALL_READY)
        for flag in FEATURES:
            self.panel[feature_column(flag)] = False
        self.panel["trend"] = np.arange(len(self.panel)) % 4 == 0
        source = SEED.split(":")[0] + ":\n    return 1 if trend else 0"
        self.request.update(experiment="guard_ablation")
        self.request["protocol"].update(endpoint=endpoint("guard_ablation"),
                                        parent_policy={"strategy_id": "old", "source": source, "guard": "volume"})
        result = self.run_lab()
        self.assertEqual(result["candidate"]["episodes"], 0)
        self.assertGreater(result["control"]["net_usd"], 0)
        self.assertEqual(result["direction"], "challenges")

    def test_sparse_regime_and_endpoint_change(self):
        self.routing = {}
        self.assertEqual(self.run_lab()["outcome"], "inconclusive")
        self.request["protocol"]["endpoint"]["minimum_episodes"] = 1
        with self.assertRaisesRegex(ValueError, "registration"):
            self.run_lab()

    def test_historical_provenance_and_short_session(self):
        self.request["origin"] = "historical"
        self.assertEqual(self.run_lab()["reason"], "missing_interval_provenance")
        from datetime import date
        sessions = equity_sessions(date(2025, 11, 26), date(2025, 11, 29))
        ends = pd.to_datetime([cut for day in sessions for cut in day.cuts], unit="s", utc=True)
        starts = pd.to_datetime([start for day in sessions for start in (day.opened, *day.cuts[:-1])],
                                unit="s", utc=True)
        index = pd.MultiIndex.from_product([["AAPL"], ends], names=["symbol", "timestamp"])
        self.panel = pd.DataFrame(dict(open=100., close=100., interval_start=starts,
                                       interval_end=ends, interval_kind="XNYS_1m",
                                       feed="test:certified", received_at=ends), index=index)
        self.features = pd.DataFrame(dict(return_3=1., rsi14=10.), index=index)
        self.routing = {t.isoformat(): "trend_up" for t in ends}
        result = self.run_lab()
        self.assertEqual(result["reason"], "insufficient_differing_decisions_or_episodes")
        self.assertGreater(result["candidate"]["episodes"], 0)
        self.assertEqual(result["candidate"]["execution_model"], "exploratory_legacy_next_open_proxy")
        self.assertEqual(result["coverage"]["eligible_events"], len(index) - len(sessions))
        self.panel.index = self.panel.index.set_levels(ends.as_unit("us"), level="timestamp")
        self.features.index = self.panel.index
        self.panel["interval_start"] = self.panel.interval_start.dt.as_unit("ms")
        self.panel["interval_end"] = self.panel.interval_end.dt.as_unit("us")
        self.assertEqual(self.run_lab()["reason"], result["reason"])
        self.panel.loc[self.panel.index[0], "interval_start"] += pd.Timedelta(milliseconds=1)
        self.assertEqual(self.run_lab()["reason"], "invalid_interval_bounds")
        self.panel["interval_start"] = starts
        self.panel["feed"] = "unspecified"
        self.assertEqual(self.run_lab()["reason"], "missing_source_identity")
        self.panel["feed"] = "test:certified"
        self.panel.loc[self.panel.index[0], "received_at"] = starts[0]
        self.assertEqual(self.run_lab()["reason"], "invalid_receipt_time")
        self.panel["received_at"] = ends
        self.panel = self.panel.iloc[:-1]
        trimmed = self.run_lab()
        self.assertEqual(trimmed["reason"], result["reason"])
        self.assertEqual(trimmed["coverage"]["excluded_edge_sessions"], ["2025-11-28"])
        self.assertEqual(trimmed["coverage"]["replay_events"], len(sessions[0].cuts))
        self.panel = self.panel.drop(index[2])
        self.assertEqual(self.run_lab()["reason"], "incomplete_market_calendar")


if __name__ == "__main__":
    unittest.main()
