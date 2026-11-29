"""Adversarial discovery tests with disposable ledgers and independent expectations."""
from dataclasses import asdict, replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from discovery_exam import DESIGN, MODELS, exam_inputs, run_exam
from discovery_leakage import Observation, Slot, check_as_of
from discovery_validation import FeatureTrial, _analyze, _schedule, calendar_cuts, run_study
from experiment_store import append, read
from hourly_features import enrich
from learning_loop import digest
from paper_store import db, init
from research_spec import research_features


class DiscoveryLeakageTests(unittest.TestCase):
    def test_cross_market_delay_future_mutation_missing_and_clock_rejection(self):
        equity = Slot("XNYS:AAPL", 10, 20)
        crypto = Slot("UTC:BTC/USD", 5, 15)
        future = Slot("UTC:BTC/USD", 15, 25)
        rows = (Observation(equity, 20, 18), Observation(crypto, 22, 40), Observation(future, 28, 99))

        def evaluate(tape, cut):
            known = {r.slot: r.value for r in tape if r.available <= cut}
            if equity in known and crypto in known:
                return known[crypto] - known[equity]
            return None

        contract = dict(tape=rows, calendar=(equity, crypto, future), required=(equity, crypto))
        check_as_of(evaluate, cut=21, expected=None, **contract)
        check_as_of(evaluate, cut=22, expected=22, **contract)
        with self.assertRaisesRegex(ValueError, "independent value"):
            check_as_of(lambda tape, cut: 22, cut=21, expected=None, **contract)
        with self.assertRaisesRegex(ValueError, "required interval removal"):
            check_as_of(lambda tape, cut: 22, cut=22, expected=22, **contract)

        def bypass_prefix(tape, cut):
            # A batch normalization can pass both the unaltered original and
            # physical prefix by accident, yet depend on a withheld magnitude.
            bump = sum(r.value < -1000 for r in tape)
            result = evaluate(tape, cut)
            return result + bump if result is not None else None

        with self.assertRaisesRegex(ValueError, "unavailable value mutation"):
            check_as_of(bypass_prefix, cut=22, expected=22, **contract)
        with self.assertRaisesRegex(ValueError, "premature"):
            Observation(crypto, 14, 40)
        with self.assertRaisesRegex(ValueError, "repeated"):
            check_as_of(evaluate, cut=22, expected=22, **{**contract, "tape": (*rows, rows[0])})
        wrong_slot = Observation(Slot("UTC:BTC/USD", 6, 16), 22, 40)
        with self.assertRaisesRegex(ValueError, "off-calendar"):
            check_as_of(evaluate, cut=22, expected=22, **{**contract, "tape": (rows[0], wrong_slot)})
        with self.assertRaisesRegex(ValueError, "forward-dated"):
            check_as_of(evaluate, cut=22, expected=22, **{**contract, "required": (equity, future)})

    def test_base_feature_pipeline_matches_independent_close_return(self):
        times = pd.date_range("2024-01-01", periods=304, freq="h", tz="UTC")
        prices = np.arange(100., 404.)
        index = pd.MultiIndex.from_product([["BTC/USD"], times], names=["symbol", "timestamp"])
        raw = pd.DataFrame(dict(open=prices, high=prices + 1, low=prices - 1, close=prices,
                                volume=5., interval_kind="UTC_1h", interval_end=times), index=index)
        cut = times[301]
        expected = 401 / 400 - 1
        future = raw.copy()
        future.loc[("BTC/USD", times[302]), ["open", "high", "low", "close"]] = [2., 3., 1., 2.]
        for frame in (raw, raw.iloc[:302], future.iloc[::-1]):
            self.assertAlmostEqual(research_features(enrich(frame)).loc[("BTC/USD", cut), "return_1"], expected)
        self.assertTrue(pd.isna(research_features(enrich(raw.drop(index[300]))).loc[("BTC/USD", cut), "return_1"]))
        with self.assertRaisesRegex(ValueError, "identity"):
            research_features(enrich(raw.assign(interval_end=times + pd.Timedelta(minutes=1))))


class DiscoveryValidationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = init(Path(tmp.name) / "research.sqlite", role="research")
        self.cuts, self.rows = exam_inputs("planted")
        first = date.fromisoformat(self.cuts[0].day)
        prior = calendar_cuts(first - timedelta(days=7), first)[-2].day
        # Development archive mock with explicit points of availability.
        first_row = self.rows[self.cuts[0].day]
        def bind_prior(signal):
            return replace(signal, dependencies=(("equity", prior),))
        self.rows[self.cuts[0].day] = replace(first_row, rule=bind_prior(first_row.rule),
                                             regime=bind_prior(first_row.regime),
                                             features={k: bind_prior(v) for k, v in first_row.features.items()})
        self.dependencies = (("equity", prior), *(("equity", cut.day) for cut in self.cuts))
        self.loaded = []
        with db(self.path, True) as c:
            for scope, day in self.dependencies:
                append(c, "partition", f"{scope}/{day}", {"role": "development"})

    def study(self, **changes):
        def loader(day):
            if not self.loaded:
                with db(self.path) as conn:
                    self.assertGreater(conn.execute("SELECT count(*) FROM experiment_records "
                                                    "WHERE kind='v2_discovery_study'").fetchone()[0], 0)
            self.loaded.append(day)
            return self.rows[day]

        provenance = dict(archive="a" * 64, feature_contract="b" * 64, rule_contract="c" * 64,
                          instrument="AAPL", inputs=digest([asdict(self.rows[cut.day]) for cut in self.cuts]))
        config = dict(cuts=self.cuts, models=MODELS, design=DESIGN, provenance=provenance,
                      dependencies=self.dependencies, load_session=loader)
        return run_study(self.path, **(config | changes))

    def test_registration_idempotence_and_search_family_including_failures(self):
        first = self.study()
        self.assertEqual(len(self.loaded), len(self.cuts))
        self.assertEqual(first["search"]["registered_trials"], 6)
        self.assertIsNone(first["search"]["p_values"])
        self.loaded.clear()
        self.assertEqual(self.study(), first)
        self.assertEqual(self.loaded, [])
        adaptive = replace(MODELS[0], proposed_by="1" * 64)
        with self.assertRaisesRegex(ValueError, "feature search receipt"):
            self.study(models=(adaptive, *MODELS[1:]))
        boundary = self.cuts[DESIGN.fit].decision
        with self.assertRaisesRegex(ValueError, "training cutoff"):
            self.study(models=(adaptive, *MODELS[1:]),
                       feature_search=(FeatureTrial("1" * 64, "evaluated", boundary),))
        self.assertFalse(self.loaded)
        second = self.study(models=(adaptive, *MODELS[1:]),
                            feature_search=(FeatureTrial("1" * 64, "evaluated", boundary - 2),
                                            FeatureTrial("2" * 64, "rejected", boundary - 1, ("1" * 64,))))
        self.assertEqual(second["search"]["overlapping_prior_trials"], 6)
        self.assertEqual(second["search"]["overlapping_prior_studies"], [first["identity"]])
        self.assertEqual(second["search"]["feature_attempts"], 2)
        with db(self.path) as c:
            stored = read(c, "v2_discovery_study", second["identity"])
            self.assertEqual(stored["feature_search"][1]["disposition"], "rejected")

    def test_consumed_and_prospective_dependencies_never_load(self):
        with db(self.path, True) as c:
            append(c, "campaign", "fixture", {"scope": "crypto", "calendar": [[self.cuts[0].day, 1, 2]]})
            append(c, "partition", "crypto/" + self.cuts[0].day, {"role": "development"})
        with self.assertRaisesRegex(ValueError, "prospective campaign"):
            self.study(dependencies=(*self.dependencies, ("crypto", self.cuts[0].day)))
        self.assertFalse(self.loaded)
        with db(self.path, True) as c:
            append(c, "consumption", "/".join(self.dependencies[0]), {"fixture": True})
        with self.assertRaisesRegex(ValueError, "consumed session"):
            self.study()
        self.assertFalse(self.loaded)

    def test_missing_grid_digest_and_feature_availability(self):
        with self.assertRaisesRegex(ValueError, "complete XNYS grid"):
            self.study(cuts=self.cuts[:10] + self.cuts[11:])
        self.assertFalse(self.loaded)
        with self.assertRaisesRegex(ValueError, "preregistered digest"):
            self.study(provenance=dict(archive="a" * 64, inputs="d" * 64, feature_contract="b" * 64,
                                       rule_contract="c" * 64, instrument="AAPL"))
        day = self.cuts[5].day
        row = self.rows[day]
        undeclared_day = replace(row.features["driver"], dependencies=(("equity", day),))
        self.rows[day] = replace(row, features=row.features | {"driver": undeclared_day})
        with self.assertRaisesRegex(ValueError, "unopened equity session"):
            self.study()

    def test_walk_forward_purge_fit_isolation_and_missing_targets(self):
        rows = [self.rows[cut.day] for cut in self.cuts]
        calibration_start = DESIGN.fit + DESIGN.embargo
        test_start = calibration_start + DESIGN.calibration + DESIGN.embargo
        rows[0] = replace(rows[0], label_available=self.cuts[calibration_start].decision)
        rows[calibration_start] = replace(rows[calibration_start], label_available=self.cuts[test_start].decision)
        fit, calibration, test, schedule = next(_schedule(self.cuts, rows, DESIGN))
        self.assertNotIn(0, fit)
        self.assertNotIn(calibration_start, calibration)
        self.assertEqual(test[0], test_start)
        self.assertEqual(schedule["fit_label_ineligible"], 1)
        self.assertEqual(schedule["calibration_label_ineligible"], 1)
        first, _ = _analyze(self.cuts, rows, MODELS, DESIGN)
        rows[test_start] = replace(rows[test_start], opening=None, closing=None, label_available=None)
        rows[test_start + 1] = replace(rows[test_start + 1], features={})
        # This observation has access to no testing prices at prediction time.
        second, _ = _analyze(self.cuts, rows, MODELS, DESIGN)
        for name in first:
            a, b = first[name], second[name]
            self.assertEqual(a["folds"][0]["parameters"], b["folds"][0]["parameters"])
            self.assertEqual(a["records"][0]["prediction"], b["records"][0]["prediction"])
            self.assertIsNone(b["records"][0]["actual"])
            self.assertIsNone(b["records"][1]["prediction"])
            self.assertEqual(b["forecast"]["scheduled"], 120)
            self.assertEqual(b["forecast"]["missing_outcomes"], 1)

    def test_fixed_exam_discovers_signal_without_confusing_noise_and_instability(self):
        exam = run_exam()
        trials = {name: value["trials"] for name, value in exam["results"].items() if "trials" in value}
        planted = trials["planted"]
        self.assertLess(planted["ridge"]["forecast"]["loss"]["rmse"], 0.009)
        self.assertLess(planted["logistic"]["forecast"]["loss"]["brier"], 0.11)
        self.assertGreater(planted["stump"]["forecast"]["decided"], 15)
        self.assertEqual(planted["ridge-noise"]["forecast"]["decided"], 0)
        self.assertTrue(any(abs(r["pearson"] - 1) < 1e-10
                            for r in planted["ridge-full"]["folds"][0]["training_redundancy"]))
        self.assertEqual(trials["irrelevant"]["ridge"]["forecast"]["decided"], 0)
        self.assertIsNone(trials["serial_null"]["logistic"]["forecast"]["loss"])
        self.assertEqual(trials["regime_break"]["ridge"]["descriptive_comparison"], "failed_to_beat_all_baselines")
        self.assertGreater(trials["regime_break"]["logistic"]["regimes"]["-1"]["loss"]["brier"], 0.5)
        self.assertEqual(exam["results"]["deceptive"]["status"], "rejected")
        self.assertGreater(trials["heavy_tail"]["ridge"]["forecast"]["loss"]["rmse"], 0.017)
        cost = planted["ridge"]["cost_proxy"]["model"]
        self.assertAlmostEqual(cost["mean_by_round_trip_bps"]["0"] - cost["mean_by_round_trip_bps"]["100"],
                               0.01 * cost["trades"] / cost["covered_sessions"])
