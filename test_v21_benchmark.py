"""Operator input, dependence diagnostics and read-only Oracle summary checks."""
from contextlib import closing
from dataclasses import asdict, replace
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import development_benchmark
import discovery_validation
from development_benchmark import VERSION, run_benchmark
from discovery_adequacy import _interval_diagnostics, trade_adequacy
from discovery_exam import DESIGN, MODELS, exam_inputs
from discovery_validation import calendar_cuts
from experiment_store import append, read
from learning_loop import digest, encode
from oracle_screening import summarize_snapshot
from paper_store import db, init
from research import passes


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ledger = init(self.root / "research.sqlite", role="research")
        cuts, rows = exam_inputs("planted")
        first = date.fromisoformat(cuts[0].day)
        prior = calendar_cuts(first - timedelta(days=7), first)[-2].day
        self.prior = prior
        row = rows[cuts[0].day]

        def preceding(signal):
            return replace(signal, dependencies=(("equity", prior),))

        rows[cuts[0].day] = replace(row, rule=preceding(row.rule), regime=preceding(row.regime),
                                    features={key: preceding(value) for key, value in row.features.items()})
        self.inputs = self.root / "rows.jsonl"
        raw = "".join(encode({"day": cut.day, **asdict(rows[cut.day])}) + "\n" for cut in cuts).encode()
        self.inputs.write_bytes(raw)
        self.plan_path = self.root / "plan.json"
        deps = [("equity", prior), *(("equity", cut.day) for cut in cuts)]
        trial = digest("an evaluated generated feature")
        rejected = digest("a rejected generated feature")
        models = (replace(MODELS[0], proposed_by=trial), replace(MODELS[1], proposed_by=trial),
                  replace(MODELS[2], proposed_by=trial), MODELS[3],
                  replace(MODELS[4], proposed_by=trial), replace(MODELS[5], proposed_by=trial))
        before = cuts[20].decision
        self.plan = dict(version=VERSION, first=cuts[0].day, last=cuts[-1].day, dependencies=deps,
                         provenance=dict(instrument="AAPL", archive="a" * 64, feature_contract="b" * 64,
                                         rule_contract="c" * 64, inputs=digest([asdict(rows[cut.day]) for cut in cuts])),
                         design=asdict(DESIGN), models=[asdict(m) for m in models],
                         feature_search=[dict(identity=trial, disposition="evaluated", evidence_through=before),
                                         dict(identity=rejected, disposition="rejected", evidence_through=before)],
                         generated_columns={"driver": dict(trial=trial, artifact="d" * 64, expression="e" * 64)},
                         rows_sha256=sha256(raw).hexdigest())
        with db(self.ledger, True) as c:
            for scope, day in deps:
                append(c, "partition", f"{scope}/{day}", {"role": "development"})

    def run_plan(self):
        self.plan_path.write_text(encode(self.plan), encoding="utf-8")
        return run_benchmark(self.ledger, self.plan_path, self.inputs)

    def test_eligible_data_report_and_immutable_search_accounting(self):
        result = self.run_plan()
        audit = result["adequacy"]
        self.assertEqual(audit["search"]["registered_trials"], 6)
        self.assertEqual(audit["search"]["feature_attempts"], 2)
        self.assertIsNone(audit["search"]["false_discovery_rate"])
        self.assertIsNone(audit["search"]["selected_model"])
        models = audit["models"]
        self.assertEqual(models["ridge"]["completed_proxy_longs"], 44)
        self.assertEqual(models["ridge-noise"]["matched_completed_proxy_longs"], 0)
        self.assertEqual(models["ridge-noise"]["economic_information"], "inconclusive_fewer_than_20_completed_proxy_longs")
        self.assertIsNone(models["ridge"]["skill"]["rule"]["interval"])
        same = self.run_plan()
        self.assertEqual(same, result)
        output = self.root / "new-report.json"
        cmd = [sys.executable, development_benchmark.__file__, "--ledger", str(self.ledger),
               "--plan", str(self.plan_path), "--rows", str(self.inputs), "--out", str(output)]
        processed = subprocess.run(cmd, check=True, capture_output=True, text=True)
        self.assertEqual(processed.stdout.strip(), result["identity"])
        self.assertEqual(json.loads(output.read_text(encoding="utf-8")), result)
        self.plan["design"]["confidence"] = .80
        other = self.run_plan()
        self.assertNotEqual(other["identity"], result["identity"])
        self.assertEqual(other["adequacy"]["search"]["overlapping_prior_trials"], 6)
        with db(self.ledger) as c:
            self.assertEqual(read(c, "v21_benchmark_result", other["identity"]), other)

    def test_engine_revision_registers_a_distinct_immutable_benchmark(self):
        first = self.run_plan()
        implementation = discovery_validation._implementation()
        newer = {**implementation, "numpy": "fixture-runtime-revision"}
        with patch.object(discovery_validation, "_implementation", return_value=newer):
            second = self.run_plan()
            self.assertEqual(self.run_plan(), second)
        self.assertNotEqual(first["identity"], second["identity"])
        self.assertNotEqual(first["study"]["identity"], second["study"]["identity"])
        self.assertEqual(first["study"]["inputs"], second["study"]["inputs"])
        self.assertEqual(second["adequacy"]["search"]["overlapping_prior_trials"], 6)
        with db(self.ledger) as c:
            stored = read(c, "v21_benchmark_plan", second["identity"])
            self.assertEqual(stored["implementation"]["predictive_engine"], newer)
            self.assertEqual(read(c, "v21_benchmark_result", first["identity"]), first)

    def test_consumed_dependency_denied_before_file_open(self):
        with db(self.ledger, True) as c:
            append(c, "consumption", f"equity/{self.prior}", {"fixture": True})
        self.inputs.unlink()
        with self.assertRaisesRegex(ValueError, "consumed session"):
            self.run_plan()

    def test_new_plan_requires_exact_row_bytes_and_training_only_generation(self):
        self.run_plan()
        self.plan["rows_sha256"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "file differs"):
            self.run_plan()
        self.plan["feature_search"][0]["evidence_through"] = 5_000_000_000
        with self.assertRaisesRegex(ValueError, "training cutoff"):
            self.run_plan()
        self.plan["design"]["minimum_testable"] = 19
        with self.assertRaisesRegex(ValueError, "20 matched"):
            self.run_plan()


class ScreeningAndUncertaintyTests(unittest.TestCase):
    def test_original_screen_arithmetic_and_threshold_semantics(self):
        self.assertFalse(passes({"max_drawdown": -.01, "total_trades": 16, "pnl": .01}))
        self.assertFalse(passes({"max_drawdown": -.01, "total_trades": 20, "pnl": 0}))
        self.assertTrue(passes({"max_drawdown": -.01, "total_trades": 20, "pnl": .01}))
        stats = trade_adequacy([(6, -.01), (16, 0), (4, -.09)])
        self.assertEqual((stats["below_minimum"], stats["positive_pnl"], stats["negative_pnl"]), (3, 0, 2))
        self.assertIsNone(stats["independently_qualified_evaluations"])

    def test_snapshot_summarizes_only_materialized_results(self):
        with TemporaryDirectory() as location:
            path = Path(location) / "oracle-sanitized.sqlite"
            with closing(sqlite3.connect(path)) as c:
                with c:
                    c.execute("CREATE TABLE trials(strategy,cut,phase,metrics)")
                    c.executemany("INSERT INTO trials VALUES('s','2025-01-02',?,?)", [
                        ("development_validation", '{"total_trades":16,"pnl":0}'),
                        ("validation", '{"total_trades":4,"pnl":-0.025,"_reason":"proxy"}'),
                        ("development_training", '{"sensitive":"unused"}'),
                        ("validation", '{"total_trades":40,"pnl":0,"pnl":50}'),
                    ])
            expected = sha256(path.read_bytes()).hexdigest()
            report = summarize_snapshot(path)
            self.assertEqual((report["evaluations"], report["max_completed_trades"], report["positive_pnl"]), (3, 16, 0))
            self.assertEqual((report["valid_evaluations"], report["invalid_evaluations"]), (2, 1))
            self.assertEqual(report["recorded_validation_phases"], {"validation": 2, "development_validation": 1})
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), expected)

    def test_missing_dates_cannot_shrink_the_calendar_or_supply_confidence_interval(self):
        days = [(f"2025-03-{day:02}", value) for day, value in enumerate([1., None, 3., 4., 5., 6.], 1)]
        result = _interval_diagnostics(days, [("2025-03-01", "2025-03-06")])
        self.assertEqual(result["blocks"]["3"]["incomplete_blocks"], 1)
        self.assertEqual(result["blocks"]["3"]["window_block_summaries"]["mean"], 5)
        self.assertEqual(result["matched_session_deltas"]["mean"], 3.8)
        self.assertIsNone(result["interval"])
        self.assertIsNone(result["leave_one_window_out"])
