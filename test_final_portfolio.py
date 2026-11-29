"""Cross-version and end-to-end acceptance of the final portfolio producer."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import unittest
from unittest.mock import patch

from campaign_strategy import campaign_spec
from experiment_store import read
from frozen_campaign_protocol import ORIGINAL_RULES, supports_frozen_measurement
from paper_store import db
from portfolio_lineage import ObservedValue, read_replay_inputs, read_sealed_inputs, retain_correction
from research_spec import StrategySpec
import test_portfolio_lineage as lineage_fixtures
import test_experiment_validation as fixtures
import campaign_evidence

D = Decimal


class BoundNumericalAndRetention(unittest.TestCase):
    def setUp(self):
        fixture = lineage_fixtures.ProducerLineageTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.bound = fixture

    def test_registered_numerical_policy_and_neighbors_share_decimal_replay(self):
        fixture = self.bound
        usable = StrategySpec({"feature": "rsi14", "op": "lt", "value": 40}).to_dict()
        registered = campaign_spec(usable)
        producer = fixture.registry
        producer.proposal["spec"] = registered
        producer.kw["seed"] += 1
        campaign, manifest, candidate = producer.start()
        scenarios = manifest["scenarios"][candidate]
        self.assertEqual(len([k for k in scenarios if k.startswith("neighbor/spec/")]), 2)
        day = fixture.d1
        original = fixture.market[day]
        with self.assertRaisesRegex(ValueError, "unavailable numeric decision"):
            fixture.record(day, identity=campaign)
        values = (D(35), *(D(55) for _ in original.features[1:]))
        ready = replace(original, features=tuple(
            replace(feature, numeric=(("rsi14", value),)) for feature, value in zip(original.features, values, strict=True)))
        panel = fixture.record(day, identity=campaign, market={day: ready})
        primary = panel["portfolios"][candidate]
        self.assertAlmostEqual(primary["marks"][-1][1], 9.975703)
        self.assertEqual(len(primary["episodes"]), 1)
        self.assertTrue(any(not panel["scenarios"][candidate][key]["episodes"]
                            for key in scenarios if key.startswith("neighbor/spec/")))
        self.assertEqual(read_sealed_inputs(fixture.path, campaign, day)["receipt"]["panel"], panel)
        # No signal from any numerical scenario on the following session.
        idle = fixture.market[fixture.d2]
        idle = replace(idle, features=tuple(replace(feature, numeric=(("rsi14", D(55)),))
                                           for feature in idle.features))
        extended = fixture.record(fixture.d2, identity=campaign, market={day: ready, fixture.d2: idle})
        second = extended["portfolios"][candidate]
        self.assertEqual(second["episodes"], [])
        self.assertTrue(all(value == primary["marks"][-1][1] for _, value in second["marks"]))

    def test_unknown_strategy_and_unresolved_policy_spend_no_budget(self):
        fixture = self.bound
        registry = fixture.registry
        with db(fixture.path) as conn:
            before = conn.execute("SELECT count(*) FROM experiment_records WHERE kind='budget'").fetchone()[0]
        spec = campaign_spec(StrategySpec({"feature": "rsi14", "op": "lt", "value": 40}).to_dict())
        registry.proposal["spec"] = {**spec, "evaluator": "unsupported"}
        registry.kw["seed"] += 1
        with self.assertRaisesRegex(ValueError, "unsupported campaign evaluator"):
            registry.start()
        registry.proposal["spec"] = spec
        registry.kw["common"]["cost_policy"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "unregistered portfolio_artifact"):
            registry.start()
        with db(fixture.path) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM experiment_records WHERE kind='budget'").fetchone()[0], before)

    def test_original_artifact_and_later_correction_remain_separate(self):
        fixture = self.bound
        day = fixture.d1
        first = fixture.record(day)
        original = read_sealed_inputs(fixture.path, fixture.identity, day)
        _, stamp = fixture.market[day].polls[2].observations[0]
        received = datetime.fromtimestamp(fixture.closes[day] + 10, timezone.utc)
        revised = ObservedValue({"bid": "99.90", "ask": "100.00"},
                               replace(stamp, sequence=100, available_at=received))
        args = dict(kind="quote", source=stamp.source, sequence=stamp.sequence,
                    correction=revised, clock=lambda: received.timestamp())
        correction = retain_correction(fixture.path, fixture.identity, day, **args)
        self.assertEqual(correction, retain_correction(fixture.path, fixture.identity, day, **args))
        with db(fixture.path) as conn:
            self.assertEqual(read(conn, "portfolio_source_correction", correction)["correction"]["value"]["bid"], "99.90")
        with self.assertRaisesRegex(ValueError, "conflicting portfolio_source_correction"):
            retain_correction(fixture.path, fixture.identity, day,
                              **{**args, "correction": replace(revised, value={"bid": "90"})})
        self.assertEqual(original, read_sealed_inputs(fixture.path, fixture.identity, day))
        fixture.record(fixture.d2)
        export = read_replay_inputs(fixture.path, fixture.identity, fixture.d2)
        self.assertEqual(export["segments"][0], original)
        self.assertEqual(len(export["segments"]), 2)
        self.assertEqual(export["artifacts"]["producer"]["version"], export["version"])
        self.assertEqual(first, fixture.record(day))


class FrozenComparisonCompatibility(unittest.TestCase):
    def test_fully_populated_reviewed_old_campaign_retains_measurement_under_F16(self):
        fixture = fixtures.Tournament()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        old = {**ORIGINAL_RULES,
               "implementation": "35ac3604b737a14308cbaef9461205b29d1a41d9df556962a1fd9cc887900981"}
        with patch("campaign_registry.protocol", return_value=old):
            identity, manifest, candidate = fixture.start()
            panels = fixture.fill(identity, manifest, candidate)
        expected, portfolios, sensitivity = campaign_evidence._measure(
            manifest, [panels[day] for day, _, _ in manifest["calendar"]])
        self.assertTrue(expected)
        result = fixture.finish(identity, manifest)
        self.assertEqual(result["comparisons"], expected)
        self.assertEqual(result["portfolios"], portfolios)
        self.assertEqual(result["sensitivity"], sensitivity)
        parsed = result["certificates"][candidate]
        with db(fixture.path) as conn:
            cert = read(conn, "certificate", parsed)
        self.assertEqual(cert["protocol"], old)
        self.assertIn("F16_statistical_calibration_release_hold", cert["reasons"])
        self.assertNotIn("protocol_implementation_changed", cert["reasons"])
        self.assertFalse(campaign_evidence.verify_eligibility(fixture.path, parsed, candidate=candidate,
                         routing=cert["routing"], parent=cert["parent"]))
        current = campaign_evidence.protocol()
        self.assertFalse(supports_frozen_measurement({**old, "allowance_bps": 1}, current, vars(campaign_evidence)))
        self.assertFalse(supports_frozen_measurement(old, current, {**vars(campaign_evidence), "_measure": lambda: 0}))
