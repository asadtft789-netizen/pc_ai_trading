"""Offline V2 contract, accounting, point-in-time and durable delivery regressions."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import experience_replay as replay
from experience_discovery import discovery_arm, discovery_ticks
from experience_replay import Arm, FeatureSample, ReplayAssumptions, ReplayTape, ReplayTick
from feature_discovery import advance_search
from feature_discovery_panel import freeze_panel
from learning_loop import digest
from market_time import equity_sessions
from paper_store import db, init
from portfolio_events import Quote
from portfolio_lineage import CompletedFeatures, QuotePoll, SessionObservations, SourceStamp
from research_spec import StrategySpec
from strategy_worker import FEATURES
import test_feature_discovery as discovery_fixture

OPEN = datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc)
CLOSE = OPEN + timedelta(hours=6.5)
CUT = OPEN + timedelta(hours=1)
T = timedelta(seconds=1)
STRATEGY = StrategySpec({"feature": "flag_trend", "op": "eq", "value": True}).to_dict()
CANDIDATE = Arm("candidate", STRATEGY)
CASH = Arm("cash", None)


def stamp(source, sequence, observed, receipt=None):
    return SourceStamp(source, sequence, observed, receipt or observed, "synthetic")


def feature(at, values=(("flag_trend", True),), atr="2"):
    return FeatureSample("AAPL", OPEN, CUT, D(atr), values, stamp("features", 1, CUT, at))


def tick(n, bid="99.95", ask="100", *, features=(), decision=False, observed=None):
    at = CUT + T * n
    quotes = () if bid is None else ((Quote("AAPL", observed or at, D(bid), D(ask)),
                                     stamp("quotes", n, observed or at, at)),)
    return ReplayTick(at, OPEN, CLOSE, quotes, features, CUT if decision else None)


def tape(*ticks, origin="synthetic"):
    return ReplayTape(origin, "test-retained-archive/v1", "fixture-feature-schema/v1", ("AAPL",), ticks)


class ReplayExperience(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Path(directory.name, "experience.sqlite")

    def run_arms(self, data, rules=None, **kwargs):
        return replay.run_replay(self.store, data, (CANDIDATE, CASH), rules or ReplayAssumptions(), **kwargs)

    def records(self, run):
        return replay.read_evidence(self.store, run["id"])

    def candidate(self, run):
        return next(row["body"] for row in self.records(run) if row["body"].get("arm") == CANDIDATE.name)

    def scenario(self):
        rules = ReplayAssumptions(acknowledgment_delay_ticks=2, cancel_after_ticks=2, cancel_confirmation_ticks=1,
                                  fill_fraction=D(".5"), slippage_bps=D(9), fee_per_order=D(".01"), fee_bps=D(5))
        data = tape(tick(1, "99.85", "99.91", features=(feature(CUT + T),), decision=True),
                    tick(2, "99.85", "99.91"), tick(3, "99.85", "99.91"),
                    tick(4, None), tick(5, "94", "94.04"), tick(6, "93.90", "93.95"),
                    tick(7, "102.10", "102.15"))
        return data, rules

    def test_partial_cancel_race_protection_costs_and_observed_excursions(self):
        data, rules = self.scenario()
        run = self.run_arms(data, rules)
        e = self.candidate(run)
        events = e["execution"]
        self.assertEqual([x["state"] for x in events], [
            "submission_unknown", "lookup_acknowledged", "cancel_requested", "partial_fill",
            "cancel_confirmed", "submitted", "partial_fill", "filled"])
        self.assertTrue(events[3]["cancel_race"])
        self.assertEqual(events[3]["qty"], "0.005")
        self.assertEqual(events[3]["price"], "100")
        self.assertEqual(events[4]["remainder"], "0.005")
        self.assertEqual(e["outcome"], "closed")
        self.assertEqual(e["exit_reason"], "stop")
        self.assertEqual(e["costs"]["estimated_fees"], "0.0204947625")
        self.assertEqual(e["costs"]["slippage"], "0.000925")
        self.assertEqual(e["costs"]["spread_vs_mid"], "0.000275")
        self.assertEqual(e["net_usd"], "-0.0309697625")
        self.assertEqual(run["arms"]["candidate"]["net_marked_usd"], e["net_usd"])
        self.assertEqual(run["arms"]["candidate"]["reserved"], "0")
        self.assertEqual(run["arms"]["cash"]["equity"], "10")
        self.assertEqual(e["trade_excursions"]["mae_fraction_observed"], "-0.061")
        self.assertEqual(e["trade_excursions"]["mfe_fraction_observed"], "0.021")
        self.assertEqual(e["trade_excursions"]["unknown_segments"], 1)
        self.assertIsNone(e["path"][3]["bid"])
        paired = next(row["body"] for row in self.records(run) if row["body"]["kind"] == "paired/v2")
        self.assertEqual(paired["left_minus_right_usd"], e["net_usd"])
        self.assertIn("causal effects in markets are unestablished", paired["claim"])

    def test_features_delivered_later_cannot_change_abstention(self):
        data = tape(tick(1, decision=True), tick(2, features=(feature(CUT + T * 2),)), tick(3, "101", "101.01"))
        run = self.run_arms(data)
        episode = self.candidate(run)
        self.assertEqual(episode["decision_reason"], "missing_features")
        self.assertEqual(episode["outcome"], "no_trade")
        self.assertIsNone(episode["evidence"]["feature"])
        self.assertEqual(episode["path"][-1]["bid"], "101")
        self.assertEqual(episode["context_excursions"]["observed_bid_samples"], 3)
        pair = next(row["body"] for row in self.records(run) if row["body"]["kind"] == "paired/v2")
        self.assertEqual(pair["completeness"], "inconclusive")
        self.assertIsNone(pair["left_minus_right_usd"])

    def test_future_or_changed_source_is_rejected_before_registration(self):
        first = tick(1, features=(feature(CUT + T),), decision=True)
        q, s = first.quotes[0]
        invalid = (
            (replace(first, quotes=((q, replace(s, available_at=first.at + T)),)), tick(2)),
            (replace(first, features=(feature(first.at + T),)), tick(2)),
            (first, replace(tick(2), quotes=((replace(q, bid=D("99.90")), s),))),
            (first, replace(tick(2), cut=CUT)),
            (tick(2), first),
        )
        for variant in invalid:
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                self.run_arms(tape(*variant))
            self.assertFalse(self.store.exists())

    def test_stale_receipts_and_market_gaps_stay_unknown(self):
        start = tick(15, observed=CUT + T, features=(feature(CUT + T),), decision=True)
        run = self.run_arms(tape(start, tick(50, None), tick(70, "102", "102.05")))
        episode = self.candidate(run)
        self.assertEqual(episode["evidence"]["quote"]["status"], "stale_or_outside_session")
        self.assertEqual([point["status"] for point in episode["path"]],
                         ["stale_or_outside_session", "unsampled_interval", "missing", "unsampled_interval", "known"])
        self.assertIsNone(episode["context_excursions"])
        self.assertTrue(all(point["bid"] is None for point in episode["path"][:-1]))
        self.assertEqual(episode["execution"], [])

    def test_unchanged_quote_cannot_trigger_delayed_execution(self):
        first = tick(1, features=(feature(CUT + T),), decision=True)
        repeated = [replace(tick(n), quotes=first.quotes) for n in range(2, 6)]
        run = self.run_arms(tape(first, *repeated), ReplayAssumptions(cancel_after_ticks=2))
        e = self.candidate(run)
        self.assertEqual(e["outcome"], "no_trade")
        self.assertEqual([x["state"] for x in e["execution"]], ["submitted", "cancel_requested", "cancel_confirmed"])

    def test_uncertain_order_reserves_capital_until_known(self):
        data = tape(tick(1, features=(feature(CUT + T),), decision=True), tick(2), tick(3))
        run = self.run_arms(data, ReplayAssumptions(acknowledgment_delay_ticks=20, cancel_after_ticks=1))
        episode = self.candidate(run)
        self.assertEqual(episode["outcome"], "unresolved_order")
        self.assertIsNone(episode["net_usd"])
        self.assertEqual(run["arms"]["candidate"]["reserved"], "1")
        self.assertFalse(run["arms"]["candidate"]["entry_order"]["acknowledged"])
        self.assertEqual([row["state"] for row in episode["execution"]], ["submission_unknown", "cancel_requested"])

    def test_open_unmarked_position_has_unknown_equity_and_net(self):
        data = tape(tick(1, features=(feature(CUT + T),), decision=True), tick(2), tick(3, None))
        run = self.run_arms(data)
        episode = self.candidate(run)
        self.assertEqual(episode["outcome"], "unresolved_position")
        self.assertEqual(episode["trade_excursions"]["unknown_segments"], 1)
        self.assertEqual(episode["unknown_drawdown_samples"], 1)
        self.assertIsNone(episode["net_usd"])
        self.assertIsNone(run["arms"]["candidate"]["equity"])
        self.assertIsNone(run["arms"]["candidate"]["net_marked_usd"])
        self.assertEqual(run["arms"]["candidate"]["position_qty"], "0.01")

    def test_latched_drawdown_blocks_entries_across_sessions_and_resume(self):
        start = tick(1, features=(feature(CUT + T),), decision=True)
        very_low = tick(3, "1", "1.05")
        next_day = replace(start, at=start.at + timedelta(days=2), session_open=OPEN + timedelta(days=2),
                           session_close=CLOSE + timedelta(days=2), cut=CUT + timedelta(days=2))
        quote, source = start.quotes[0]
        sample = start.features[0]
        shift = timedelta(days=2)
        next_day = replace(
            next_day,
            quotes=((replace(quote, at=next_day.at),
                     replace(source, observed_at=next_day.at, available_at=next_day.at)),),
            features=(replace(sample, start=sample.start + shift, end=sample.end + shift,
                              stamp=replace(sample.stamp, observed_at=sample.end + shift,
                                            available_at=next_day.at)),))
        data = tape(start, tick(2), very_low, tick(4, "1", "1.05"), next_day,
                    replace(next_day, at=next_day.at + T, cut=None, features=()))
        rules = ReplayAssumptions(fee_per_order=D(".05"))
        self.assertTrue(self.run_arms(data, rules, through=3)["arms"]["candidate"]["drawdown_halt"])
        run = self.run_arms(data, rules)
        self.assertTrue(run["arms"]["candidate"]["drawdown_halt"])
        self.assertFalse(run["arms"]["candidate"]["daily_halt"])
        episodes = [p["body"] for p in self.records(run) if p["body"].get("arm") == "candidate"]
        self.assertEqual(episodes[0]["exit_reason"], "stop")
        self.assertEqual(episodes[1]["entry_disposition"], "risk_halt")
        self.assertEqual(episodes[1]["execution"], [])

    def test_unaffordable_or_invalid_execution_prices_cannot_fill(self):
        start = tick(1, features=(feature(CUT + T),), decision=True)
        result = self.run_arms(tape(start, tick(2, "100.01", "100.05"), tick(3, "1", "1.0005"), tick(4)),
                               ReplayAssumptions(cancel_after_ticks=2, cancel_confirmation_ticks=0))
        episode = self.candidate(result)
        self.assertEqual([event["state"] for event in episode["execution"]],
                         ["submitted", "cancel_requested", "cancel_confirmed"])
        self.assertEqual(result["arms"]["candidate"]["equity"], "10")

    def test_checkpoint_loss_after_append_rolls_back_and_repeat_delivery_is_idempotent(self):
        data, rules = self.scenario()
        checkpoint = self.run_arms(data, rules, through=3)
        self.assertEqual(checkpoint["checkpoint"], 3)
        self.assertEqual(checkpoint["arms"]["candidate"]["position_qty"], "0.005")
        self.assertFalse(checkpoint["complete"])
        insert = replay._commit

        def interrupt(db, experiment, index, *args):
            insert(db, experiment, index, *args)
            if index == 6:
                raise RuntimeError("interrupted after episode append")

        with patch("experience_replay._commit", side_effect=interrupt), self.assertRaises(RuntimeError):
            self.run_arms(data, rules)
        self.assertEqual(self.records(checkpoint), [])
        resumed = replay.resume_replay(self.store, checkpoint["id"])
        packets = self.records(resumed)
        self.assertEqual(resumed, self.run_arms(data, rules))
        self.assertEqual(packets, self.records(resumed))
        self.assertEqual(list(range(1, 4)), [row["sequence"] for row in packets])
        self.assertEqual(packets[1:], replay.read_evidence(self.store, resumed["id"], after=1))
        with self.assertRaises(ValueError):
            replay.read_evidence(self.store, resumed["id"], after=4)
        fresh = replay.run_replay(self.store.with_name("fresh.sqlite"), data, (CASH, CANDIDATE), rules)
        self.assertEqual(fresh, resumed)

        # Agent 3's transaction contract fixture. A consumer may receive the whole page again.
        with sqlite3.connect(self.store.with_name("learning-fixture.sqlite")) as consumer:
            consumer.execute("CREATE TABLE receipt (id TEXT PRIMARY KEY, seq INTEGER UNIQUE, hash TEXT)")
            consumer.execute("CREATE TABLE lesson (id TEXT PRIMARY KEY, type TEXT)")

            def deliver(packet):
                self.assertEqual(packet["body_hash"], digest(packet["body"]))
                if consumer.execute("SELECT hash FROM receipt WHERE id = ?", (packet["id"],)).fetchone():
                    return
                consumer.execute("INSERT INTO receipt VALUES (?, ?, ?)",
                                 (packet["id"], packet["sequence"], packet["body_hash"]))
                consumer.execute("INSERT INTO lesson VALUES (?, ?)", (packet["id"], packet["body"]["kind"]))

            with self.assertRaises(RuntimeError), consumer:
                deliver(packets[0])
                raise RuntimeError("consumer interrupted before checkpoint")
            for row in packets + packets:
                with consumer:
                    deliver(row)
            self.assertEqual(consumer.execute("SELECT count(*) FROM lesson").fetchone()[0], 3)

    def test_checkpoint_is_separate_and_immutable(self):
        with sqlite3.connect(self.store) as db:
            db.execute("CREATE TABLE unrelated_operational_data (payload TEXT)")
        data = tape(tick(1, decision=True), tick(2))
        with self.assertRaisesRegex(ValueError, "separate"):
            self.run_arms(data)
        self.store.unlink()
        run = self.run_arms(data)
        with sqlite3.connect(self.store) as db:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                db.execute("UPDATE replay_evidence SET body='{}'")
            db.execute("DROP TRIGGER freeze_replay_evidence_UPDATE")
            db.execute("UPDATE replay_evidence SET body_hash='changed'")
        with self.assertRaisesRegex(ValueError, "changed evidence checkpoint"):
            self.run_arms(data)
        with self.assertRaisesRegex(ValueError, "changed or missing replay evidence"):
            self.records(run)

    def test_agent_feature_threshold_adapter_binds_exact_frozen_values(self):
        binding = {"expression": {"version": "fixture-expression/v2", "math": "lagged_range"},
                   "thresholds": ["0.1", "0.2"], "units": "fraction", "source": "fixture-source"}
        rule = {"version": "replay-feature-rule/v2", "schema": "fixture-feature-schema/v1", "binding": binding,
                "op": "gt", "threshold": "0.1"}
        key = replay.feature_key(binding)
        signal = feature(CUT + T, values=((key, D(".15")),))
        data = tape(tick(1, features=(signal,), decision=True), tick(2), tick(3, None))
        result = replay.run_replay(self.store, data, (Arm("candidate", rule), CASH), ReplayAssumptions())
        self.assertEqual(self.candidate(result)["decision"], "enter")
        self.assertEqual(replay.read_manifest(self.store, result["id"])["archive"], data.archive)
        other_binding = {**binding, "source": "another-archive"}
        other_rule = {**rule, "binding": other_binding}
        changed = replay.run_replay(self.store, data, (Arm("candidate", other_rule), CASH), ReplayAssumptions())
        self.assertNotEqual(result["id"], changed["id"])
        self.assertEqual(self.candidate(changed)["decision_reason"], "unready_features")
        with self.assertRaisesRegex(ValueError, "threshold outside"):
            replay.run_replay(self.store, data, (Arm("candidate", {**rule, "threshold": "0.15"}),),
                              ReplayAssumptions())

    def test_actual_discovery_export_joins_only_its_later_observation_receipts(self):
        research = init(self.store.with_name("discovery.sqlite"))
        fixture = discovery_fixture
        fixture.fixture(research)
        training = freeze_panel(research, "AAPL", fixture.PEERS, fixture.FIRST, fixture.LAST, fixture.AS_OF,
                                clock=lambda: fixture.NOW)
        result = advance_search(research, training, limit=5, clock=lambda: fixture.NOW)
        job = result["trials"][4]["job"]
        arm = discovery_arm(research, job, "candidate", "fixture-feature-schema/v1")
        first, last = date(2025, 4, 7), date(2025, 5, 2)
        sessions = equity_sessions(first, last + timedelta(days=1))
        with db(research, True) as conn:
            for end, _ in fixture.equity_grid(first, last):
                fixture.bar(conn, "AAPL", end, 100., 1000.)
                fixture.bar(conn, "SPY", end, 500., 1000.)
            anchor = min(s.opened for s in sessions) - 12 * 3600
            base = anchor - anchor % 3600
            for i, end in enumerate(range(base, sessions[-1].cuts[-1] + 3600, 3600)):
                fixture.bar(conn, "BTC/USD", end, 100 * 1.01 ** i, 1000.)
        now = datetime(2025, 5, 3, tzinfo=timezone.utc)
        later = freeze_panel(research, "AAPL", fixture.PEERS, first, last, now, clock=now.timestamp)
        opened, cut, closed = [datetime.fromtimestamp(t, timezone.utc)
                               for t in (sessions[2].opened, sessions[2].cuts[1], sessions[2].cuts[-1])]

        def poll(second, scheduled=False):
            at = cut + T * second
            sample = FeatureSample("AAPL", cut - timedelta(hours=1), cut, D(2), (),
                                   stamp("base-atr", 1, cut, cut + T))
            return ReplayTick(at, opened, closed,
                              ((Quote("AAPL", at, D("99.95"), D("100")), stamp("quote", second, at)),),
                              (sample,) if second == 4 else (), cut if scheduled else None)

        early_grid = (poll(4, True), poll(9), poll(10))
        with self.assertRaisesRegex(ValueError, "training panel"):
            discovery_ticks(research, training, arm, early_grid, quality="synthetic")
        with self.assertRaisesRegex(ValueError, "frozen after replay start"):
            replay.run_replay(self.store, tape(tick(1), tick(2)), (
                replace(arm, strategy={**arm.strategy, "frozen_at": "2026-12-31T00:00:00+00:00"}),),
                ReplayAssumptions())
        early = discovery_ticks(research, later, arm, iter(early_grid), quality="synthetic")
        self.assertFalse(any(row.stamp.observed_at == cut for row in early[0].discovered))
        self.assertEqual(len(early[1].discovered), 1)
        early_result = replay.run_replay(self.store, tape(*early), (arm, CASH), ReplayAssumptions())
        self.assertEqual(self.candidate(early_result)["decision_reason"], "unready_features")
        eligible = discovery_ticks(research, later, arm, (poll(4), poll(9, True), poll(10), poll(11)),
                                   quality="synthetic")
        run = replay.run_replay(self.store, tape(*eligible), (arm, CASH), ReplayAssumptions())
        e = self.candidate(run)
        self.assertEqual(e["decision"], "enter")
        self.assertEqual(e["evidence"]["discovered_features"][0]["stamp"]["available_at"],
                         (cut + T * 8).isoformat())
        self.assertEqual(run["arms"]["candidate"]["fills"], 1)
        self.assertIsNone(e["net_usd"])
        self.assertEqual(replay.resume_replay(self.store, run["id"]), run)

    def test_lineage_adapter_preserves_retained_availability_and_origin(self):
        first, second, third = tick(1, decision=True), tick(2), tick(3)
        observed = CompletedFeatures("AAPL", D(2), (True,) * len(FEATURES), second.at,
                                     stamp("features", 1, CUT, second.at))
        raw = SessionObservations(tuple(QuotePoll(t.at, t.quotes) for t in (first, second, third)),
                                  (observed,), None, None, ())
        adapted = replay.session_ticks(raw, OPEN, CLOSE, {first.at: CUT})
        self.assertEqual(adapted[1].features[0].stamp, observed.stamp)
        self.assertFalse(adapted[0].features)
        result = self.run_arms(tape(*adapted, origin="retained_development"))
        self.assertEqual(self.candidate(result)["evidence"]["quote"]["status"], "unverified")
        self.assertEqual(self.candidate(result)["decision_reason"], "missing_features")


if __name__ == "__main__":
    unittest.main()
