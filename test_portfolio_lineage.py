"""Adversarial producer lineage tests over disposable registered campaigns."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, localcontext
import unittest

from campaign_registry import record_session
from experiment_store import needed, read
from paper_store import db
from portfolio_events import ExecutionPolicy, Quote
from portfolio_lineage import (CompletedFeatures, ObservedValue, QuotePoll, SessionObservations,
                               SourceStamp, record_bound_session, retain_runtime_artifacts)
from strategy_worker import FEATURES
import test_experiment_validation as fixtures


def facts(opened, close):
    start = datetime.fromtimestamp(opened, timezone.utc)
    stop = datetime.fromtimestamp(close, timezone.utc)
    cuts = [datetime.fromtimestamp(t, timezone.utc) for t in range(opened + 3600, close, 3600)]
    first = cuts[0]
    times = [start, *cuts, stop, first + timedelta(seconds=1), first + timedelta(seconds=2),
             first + timedelta(seconds=3)]
    polls = []
    for i, at in enumerate(sorted(times)):
        bid = D(98) if at == first + timedelta(seconds=3) else D(100)
        quote = Quote("AAPL", at, bid, bid)
        polls.append(QuotePoll(at, ((quote, SourceStamp("test-quotes", i, at, at, "verified")),)))
    features = tuple(CompletedFeatures("AAPL", D(1), tuple(
        name == "momentum" and i == 0 for name in FEATURES), at,
        SourceStamp("test-features", i, at, at, "verified")) for i, at in enumerate(cuts))

    def value(source, sequence, at, value):
        return ObservedValue(value, SourceStamp(source, sequence, at, at, "verified"))

    return SessionObservations(tuple(polls), features, value("test-SPY", 1, start, D(100)),
                               value("test-SPY", 2, stop, D(101)),
                               ((start, value("test-regime", 1, start, "trend_up")),))


class ProducerLineageTests(unittest.TestCase):
    def setUp(self):
        self.registry = fixtures.Tournament()
        self.addCleanup(self.registry.doCleanups)
        self.registry.setUp()
        self.path = self.registry.path
        self.policy = ExecutionPolicy(fee_per_order=D(".002"), scenario_bps=D("1.5"))
        common = retain_runtime_artifacts(self.path, self.policy, ["AAPL"], delay_quotes=1, gap_atr=2)
        self.registry.kw["common"].update(common)
        self.identity, manifest, self.candidate = self.registry.start()
        self.d1, self.d2 = [day for day, _, _ in manifest["calendar"][:2]]
        self.market = {day: facts(op, cl) for day, op, cl in manifest["calendar"][:2]}
        self.closes = {day: cl for day, _, cl in manifest["calendar"]}

    def record(self, day, *, market=None, policy=None, clock=None, identity=None):
        source = self.market if market is None else market
        if day == self.d1 and self.d2 in source:
            source = {d: f for d, f in source.items() if d == day}
        return record_bound_session(self.path, identity or self.identity, day, source,
                                    policy=policy or self.policy, clock=clock or (lambda: self.closes[day] + 1))

    def test_append_retry_and_direct_registry_guard(self):
        from campaign_registry import frozen_campaign
        from portfolio_lineage import _collect, _evaluators
        from marked_session import replay_marked_session

        manifest = frozen_campaign(self.path, self.identity)
        _, op, cl = manifest["calendar"][0]
        tape = _collect(self.market[self.d1], op, cl, {"AAPL"}, _evaluators(manifest),
                        datetime.fromtimestamp(cl + 1, timezone.utc))
        panel = replay_marked_session(manifest, self.d1, {self.d1: tape}, policy=self.policy)
        with self.assertRaisesRegex(ValueError, "unregistered portfolio_input_segment"):
            record_session(self.path, self.identity, self.d1, panel, clock=lambda: cl + 1)
        first = self.record(self.d1)
        self.assertEqual(len(first["portfolios"][self.candidate]["episodes"]), 1)
        with self.assertRaisesRegex(ValueError, "timely closing receipt"):
            self.record(self.d2, clock=lambda: self.closes[self.d2] + 121)
        with db(self.path) as conn:
            self.assertIsNone(read(conn, "portfolio_input_segment", self.identity + "/" + self.d2))
        second = self.record(self.d2)
        self.assertEqual(first, self.record(self.d1, clock=lambda: self.closes[self.d2] + 125))
        with localcontext() as context:
            context.prec = 7
            self.assertEqual(second, self.record(self.d2, clock=lambda: self.closes[self.d2] + 125))
        with db(self.path) as conn:
            seal = needed(conn, "portfolio_input_segment", self.identity + "/" + self.d2)
            receipt = needed(conn, "shadow_session", self.identity + "/" + self.d2)
            from learning_loop import digest
            self.assertEqual(seal["panel"], digest(receipt["panel"]))

    def test_prior_history_cannot_change(self):
        self.record(self.d1)
        a = self.market[self.d1]
        poll = a.polls[2]
        quote, stamp = poll.observations[0]
        different = replace(poll, observations=((replace(quote, ask=D("100.01")), stamp),))
        extra_precision = replace(poll, observations=((replace(quote, ask=D("100.000000000000000000000000001")), stamp),))
        shifted_availability = replace(
            a.features[0], decided_at=a.features[0].decided_at + timedelta(microseconds=1))
        feature = a.features[0]
        flipped = replace(feature, flags=tuple(False for _ in feature.flags))
        mutations = (
            (replace(a, polls=(*a.polls[:2], different, *a.polls[3:])), "sealed prior"),
            (replace(a, polls=(*a.polls[:2], extra_precision, *a.polls[3:])), "sealed prior"),
            (replace(a, polls=(*a.polls[:2], *a.polls[3:])), "sealed prior"),
            (replace(a, polls=(*a.polls[:2], a.polls[3], a.polls[2], *a.polls[4:])), "ordering"),
            (replace(a, features=(flipped, *a.features[1:])), "sealed prior"),
            (replace(a, features=(shifted_availability, *a.features[1:])), "sealed prior"),
            (replace(a, benchmark_close=replace(a.benchmark_close, value=D(102))), "sealed prior"),
            (replace(a, regimes=((a.regimes[0][0], replace(a.regimes[0][1], value="trend_down")),)), "sealed prior"),
        )
        for changed, error in mutations:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.record(self.d2, market={**self.market, self.d1: changed})
        with db(self.path) as conn:
            self.assertIsNone(read(conn, "shadow_session", self.identity + "/" + self.d2))

    def test_unresolved_artifacts_and_runtime_policy_mismatch(self):
        for risk, error in ((replace(self.policy, daily_loss=D(".4")), "risk_policy"),
                            (replace(self.policy, fee_per_order=D(".003")), "cost_policy"),
                            (replace(self.policy, scenario_bps=D("2")), "base cost")):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.record(self.d1, policy=risk)
        from learning_loop import digest
        self.registry.kw["common"]["feature_schema"] = digest("never retained")
        identity, _, _ = self.registry.start()
        with self.assertRaisesRegex(ValueError, "unregistered portfolio_artifact"):
            self.record(self.d1, identity=identity)

    def test_missing_cohort_late_observation_and_noncontiguous_append(self):
        a = self.market[self.d1]
        self.record(self.d1, market={self.d1: a})
        b = self.market[self.d2]
        feature = b.features[0]
        late = replace(feature, stamp=replace(feature.stamp, available_at=feature.decided_at + timedelta(seconds=1)))
        for changed, error in ((replace(b, features=b.features[1:]), "missing completed feature"),
                               (replace(b, features=(late, *b.features[1:])), "unavailable source"),
                               (replace(b, polls=(replace(b.polls[0], observations=()), *b.polls[1:])),
                                "missing quote cohort")):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.record(self.d2, market={self.d1: a, self.d2: changed})
        self.registry.kw["seed"] += 1
        identity, _, _ = self.registry.start()
        with self.assertRaisesRegex(ValueError, "unregistered portfolio_input_segment"):
            self.record(self.d2, identity=identity)

    def test_first_admission_source_identity_and_legitimate_reuse(self):
        a = self.market[self.d1]
        first, second = a.polls[2:4]
        quote, stamp = first.observations[0]
        replayed = replace(second, observations=((quote, stamp),))
        recent = replace(stamp, available_at=second.at)
        feature = a.features[1]
        reused = replace(feature, stamp=replace(feature.stamp, sequence=a.features[0].stamp.sequence))

        for changed, message in (
            (replace(a, features=(a.features[0], reused, *a.features[2:])), "changed feature"),
            (replace(a, polls=(*a.polls[:3], replace(replayed, observations=(
                (replace(quote, entry_ok=not quote.entry_ok), stamp),)), *a.polls[4:])), "changed quote"),
            (replace(a, polls=(*a.polls[:3], replace(replayed, observations=(
                (quote, recent),)), *a.polls[4:])), "changed quote"),
            (replace(a, polls=(*a.polls[:3], replace(replayed, observations=(
                (quote, replace(stamp, quality="quarantined")),)), *a.polls[4:])), "unavailable source"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.record(self.d1, market={self.d1: changed})
        clean = replace(a, polls=(*a.polls[:3], replayed, *a.polls[4:]),
                        features=(a.features[0], a.features[0], *a.features[1:]))
        first_panel = self.record(self.d1, market={self.d1: clean})
        self.assertEqual(first_panel, self.record(self.d1, market={self.d1: clean}))
        # Both source streams reset at the next official session, while prior values replay exactly.
        self.record(self.d2, market={self.d1: clean, self.d2: self.market[self.d2]})
