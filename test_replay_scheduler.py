"""Offline source admission, verification and durable autonomous replay drills."""
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd

from adaptive_episodes import RECEIPT, receive_rows
from config import Settings
from experience_replay import read_evidence, run_replay
from experience_tape import canonical
from experiment_store import ExperimentIntegrityError, append, needed
from feature_discovery_panel import PANEL, freeze_panel, scope as market_scope
from learning_loop import digest, encode
from market_time import equity_sessions
from paper_store import db, get, init, put
from replay_catalog import Catalog, VERSION, approval_bytes, canonical_tape
from replay_scheduler import BATCH, DELIVERED, INVESTIGATE, _state_path, advance
from research_jobs import heavy_worker
import test_experience_replay as replay_fixture
from test_experience_replay import CUT, ReplayAssumptions, ReplayTick, tape
import test_feature_discovery as fixture


ADMITTED = SimpleNamespace(eligible=lambda: True)
WAIT = SimpleNamespace(eligible=lambda: False)


def approved(directory, data, assumptions=None, *, name="catalog", dependencies=(), panels=(None, None)):
    archive = digest(["independent-test-source", data.archive, name])
    data = replace(data, archive=archive)
    tape_bytes = approval_bytes(canonical_tape(data))
    tape_hash = sha256(tape_bytes).hexdigest()
    (directory / (tape_hash + ".json")).write_bytes(tape_bytes)
    manifest = {"version": VERSION, "entries": [{"archive": archive, "tape": tape_hash,
                 "kind": "synthetic_quotes" if data.origin == "synthetic" else "retained_quote_receipts",
                 "scope": "trend_up", "dependencies": sorted(map(list, dependencies)),
                 "training_panel": panels[0], "later_panel": panels[1],
                 "assumptions": canonical(asdict(assumptions or ReplayAssumptions()))}]}
    body = approval_bytes(manifest)
    path = directory / (name + ".json")
    path.write_bytes(body)
    return Catalog(path, sha256(body).hexdigest()), data


def scenario():
    return replay_fixture.ReplayExperience().scenario()


def scheduled_fixture(path, data, assumptions=None, *, name="catalog"):
    catalog, data = approved(path.parent, data, assumptions, name=name)
    with db(path, True) as c:
        put(c, "state_role", "research")
    states = [advance(path, catalog, admission=ADMITTED) for _ in range(2)]
    assert [step["state"] for step in states] == ["registered", "completed"], states
    with db(path) as c:
        proof = json.loads(c.execute("SELECT result FROM research_jobs WHERE id=?", (states[1]["job"],)).fetchone()[0])
    return catalog, proof["experiment"], _state_path(path)


def forged(rows):
    """Make an economically consistent winning outcome from invented fills."""
    items = deepcopy(rows)
    for row in items:
        body = row["body"]
        if body.get("arm") == "candidate":
            executions = [event for event in body["execution"] if "fill_id" in event]
            next(event for event in executions if event["side"] == "sell")["price"] = "200"
            from discovery_claims import FillFact, closed_episode
            from decimal import Decimal

            facts = [FillFact(event["fill_id"], event["side"], Decimal(event["qty"]), Decimal(event["price"]),
                              Decimal(event["estimated_fee"])) for event in executions]
            body["net_usd"] = format(closed_episode(facts)["net"], "f")
            net = body["net_usd"]
            row["body_hash"] = digest(body)
        if body["kind"] == "paired/v2":
            body["left_minus_right_usd"] = net
            row["body_hash"] = digest(body)
    return items


def overwrite(store, rows):
    with sqlite3.connect(store) as c:
        c.execute("DROP TRIGGER freeze_replay_evidence_UPDATE")
        for row in rows:
            c.execute("""UPDATE replay_evidence SET body=?,body_hash=? WHERE experiment=? AND sequence=?""",
                      (encode(row["body"]), row["body_hash"], row["experiment_id"], row["sequence"]))


def discovery_fixture(path, source=None):
    """Bind a frozen training panel to a distinct, later quote-replay fixture."""
    fixture.fixture(path)
    training = freeze_panel(path, "AAPL", fixture.PEERS, fixture.FIRST, fixture.LAST, fixture.AS_OF,
                            clock=lambda: fixture.NOW)
    first, last = date(2025, 4, 7), date(2025, 5, 2)
    sessions = equity_sessions(first, last + timedelta(days=1))
    with db(path, True) as connection:
        for end, _ in fixture.equity_grid(first, last):
            fixture.bar(connection, "AAPL", end, 100., 1000.)
            fixture.bar(connection, "SPY", end, 500., 1000.)
        anchor = sessions[0].opened // 3600 * 3600
        for n, end in enumerate(range(anchor, sessions[-1].cuts[-1] + 3600, 3600)):
            fixture.bar(connection, "BTC/USD", end, 100 * 1.01 ** n, 1000.)
    panel_clock = datetime(2025, 5, 3, tzinfo=timezone.utc)
    later = freeze_panel(path, "AAPL", fixture.PEERS, first, last, panel_clock, clock=panel_clock.timestamp)
    dependencies = set()
    with db(path) as c:
        for identity in (training, later):
            panel = needed(c, PANEL, identity)
            for symbol, end, *_ in panel["observations"]:
                market = market_scope(symbol)
                dependencies.add((market, dict(panel["grids"][market])[end]))
                if market == "crypto" and end % 86400 == 0:
                    dependencies.add((market, (datetime.fromtimestamp(end, timezone.utc)
                                              - timedelta(days=1)).date().isoformat()))

    seed, rules = source or scenario()
    day = sessions[2]
    opened = datetime.fromtimestamp(day.opened, timezone.utc)
    closed = datetime.fromtimestamp(day.cuts[-1], timezone.utc)
    cut = datetime.fromtimestamp(day.cuts[1], timezone.utc)
    shift = cut - CUT + timedelta(seconds=9)

    def shifted(stamp, delta):
        return replace(stamp, observed_at=stamp.observed_at + delta, available_at=stamp.available_at + delta)

    grid = []
    for row in seed.ticks:
        quotes = tuple((replace(q, at=q.at + shift), shifted(s, shift)) for q, s in row.quotes)
        features = tuple(replace(sample, start=cut - timedelta(hours=1), end=cut,
                                 stamp=replace(sample.stamp, observed_at=cut,
                                               available_at=sample.stamp.available_at + shift)) for sample in row.features)
        grid.append(ReplayTick(row.at + shift, opened, closed, quotes, features, cut if row.cut else None))
    catalog, _ = approved(path.parent, tape(*grid), rules, dependencies=dependencies, panels=(training, later))
    return catalog, training, later


class ReplaySchedulerTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = init(self.root / "research.sqlite", role="research")

    def tick(self, catalog, **options):
        return advance(self.path, catalog, admission=options.pop("admission", ADMITTED), **options)

    def count(self, sql, args=()):
        with db(self.path) as c:
            return c.execute(sql, args).fetchone()[0]

    def test_cold_replay_and_follow_up_mature_once_without_champion(self):
        data, rules = scenario()
        catalog, _ = approved(self.root, data, rules)
        phases = [self.tick(catalog) for _ in range(8)]
        self.assertEqual([p["state"] for p in phases],
                         ["registered", "completed", "delivered", "registered", "completed", "delivered", "idle", "idle"])
        self.assertEqual(self.count("SELECT count(*) FROM strategies"), 0)
        self.assertEqual(self.count("SELECT count(*) FROM intents"), 0)
        self.assertEqual(self.count("SELECT count(*) FROM research_jobs WHERE batch=?", (BATCH,)), 2)
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (DELIVERED,)), 2)
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (INVESTIGATE,)), 1)
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)), 6)
        self.assertEqual(self.count("SELECT count(DISTINCT evidence_set) FROM research_evidence"), 1)
        self.assertEqual(self.count("SELECT count(*) FROM research_evidence WHERE origin!='synthetic'"), 0)
        with db(self.path) as conn:
            ledger = needed(conn, INVESTIGATE, phases[0]["job"])
            self.assertEqual(ledger["reasons"], ["loss_latency_sensitivity"])
            reserved = int(get(conn, "development_reserved/" + datetime.now(timezone.utc).date().isoformat()))
            self.assertEqual(reserved, 2)

    def test_tampered_journal_and_packet_only_intake_cannot_create_lessons(self):
        data, rules = scenario()
        catalog, experiment, store = scheduled_fixture(self.path, data, rules)
        rows = forged(read_evidence(store, experiment))
        self.assertGreater(float(rows[0]["body"].get("net_usd", 0)), 0)
        with self.assertRaisesRegex(ExperimentIntegrityError, "independent source proof"):
            receive_rows(self.path, experiment, "synthetic", "trend_up", rows)
        overwrite(store, rows)
        # A rehashed queue result must not make a fabricated journal admissible.
        with db(self.path, True) as c:
            job = c.execute("SELECT id,result FROM research_jobs WHERE batch=?", (BATCH,)).fetchone()
            proof = json.loads(job["result"])
            proof["rows"] = [[row["id"], row["body_hash"]] for row in rows]
            c.execute("DROP TRIGGER final_research_job")
            c.execute("UPDATE research_jobs SET result=? WHERE id=?", (encode(proof), job["id"]))
        self.assertEqual(self.tick(catalog)["state"], "quarantined")
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)), 0)

    def test_independent_rebuild_rejects_journal_before_queue_verification(self):
        data, rules = scenario()
        catalog, _ = approved(self.root, data, rules)
        self.assertEqual(self.tick(catalog)["state"], "registered")

        def alter(path, *args, **kwargs):
            result = run_replay(path, *args, **kwargs)
            overwrite(path, forged(read_evidence(path, result["id"])))
            return result

        with patch("replay_scheduler.run_replay", side_effect=alter):
            self.assertEqual(self.tick(catalog)["state"], "failed")
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)), 0)

    def test_source_pin_protection_and_bar_only_fail_before_learning(self):
        data, rules = scenario()
        fully_retained = tuple(replace(t, quotes=tuple((q, replace(s, quality="verified")) for q, s in t.quotes),
                                       features=tuple(replace(f, stamp=replace(f.stamp, quality="verified"))
                                                      for f in t.features)) for t in data.ticks)
        data = replace(data, ticks=fully_retained, origin="retained_development")
        day = data.ticks[0].at.date().isoformat()
        dependencies = [("equity", day)]
        catalog, _ = approved(self.root, data, rules, dependencies=dependencies)
        with patch("replay_catalog._eligible_tape", wraps=__import__("replay_catalog")._eligible_tape) as parsed:
            self.assertEqual(self.tick(catalog)["state"], "blocked")
            parsed.assert_not_called()
        with db(self.path, True) as c:
            append(c, "partition", f"equity/{day}", {"role": "development"})
        bar_only = replace(data, ticks=tuple(replace(t, quotes=()) for t in data.ticks))
        old, _ = approved(self.root, bar_only, name="bars-only", dependencies=dependencies)
        self.assertEqual(self.tick(old)["state"], "blocked")
        self.assertEqual(self.tick(catalog)["state"], "registered")
        self.assertEqual(self.tick(catalog)["state"], "completed")
        with db(self.path, True) as c:
            append(c, "consumption", f"equity/{day}", {"tainted": True})
        self.assertEqual(self.tick(catalog)["state"], "quarantined")
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)), 0)
        self.assertEqual(self.tick(replace(catalog, pin="0" * 64))["state"], "blocked")

    def test_approved_retained_fixture_has_a_distinct_learning_origin(self):
        data, rules = scenario()
        verified = tuple(replace(t, quotes=tuple((q, replace(s, quality="verified")) for q, s in t.quotes),
                                 features=tuple(replace(f, stamp=replace(f.stamp, quality="verified"))
                                                for f in t.features)) for t in data.ticks)
        data = replace(data, ticks=verified, origin="retained_development")
        day = data.ticks[0].at.date().isoformat()
        with db(self.path, True) as c:
            append(c, "partition", f"equity/{day}", {"role": "development"})
        catalog, _ = approved(self.root, data, rules, dependencies=[("equity", day)])
        states = [self.tick(catalog)["state"] for _ in range(3)]
        self.assertEqual(states, ["registered", "completed", "delivered"])
        self.assertEqual(self.count("SELECT count(*) FROM research_evidence WHERE origin='retained_replay'"), 3)
        self.assertEqual(self.count("SELECT count(*) FROM research_evidence WHERE origin IN ('historical','paper')"), 0)

    def test_existing_shared_day_cap_prohibits_new_replay_work(self):
        data, rules = scenario()
        catalog, _ = approved(self.root, data, rules)
        budget = "development_reserved/" + datetime.now(timezone.utc).date().isoformat()
        with db(self.path, True) as c:
            put(c, budget, 100)
        self.assertEqual(self.tick(catalog)["reason"], "shared_budget_or_pending_job")
        self.assertEqual(self.count("SELECT count(*) FROM research_jobs WHERE batch=?", (BATCH,)), 0)
        self.assertFalse(_state_path(self.path).exists())

    def test_shared_worker_and_admission_leave_only_one_durable_request(self):
        data, rules = scenario()
        catalog, _ = approved(self.root, data, rules)
        self.assertEqual(self.tick(catalog, admission=WAIT)["reason"], "resource_admission")
        first = self.tick(catalog)
        with heavy_worker(self.path):
            self.assertEqual(self.tick(catalog)["reason"], "worker_busy_or_expired")
        self.assertEqual(self.count("SELECT count(*) FROM research_jobs WHERE batch=?", (BATCH,)), 1)
        self.assertEqual(self.tick(catalog)["job"], first["job"])
        with patch("adaptive_episodes._receive_verified", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.tick(catalog)
        self.assertEqual(self.tick(catalog)["applied"], 3)
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)), 3)

    def test_partial_admission_then_quarantine_preserves_only_the_accepted_prefix(self):
        from adaptive_episodes import pull_replay
        from handoffs.v21_replay_closeout_findings import DAY, make_catalog
        from research_jobs import job_record
        from research_report import snapshot

        with db(self.path, True) as c:
            append(c, "partition", "equity/" + DAY, {"role": "development"})
        catalog, _ = make_catalog(self.root, [("equity", DAY)], [])
        identity = self.tick(catalog)["job"]
        self.assertEqual(self.tick(catalog)["state"], "completed")
        with db(self.path) as c:
            proof = job_record(c, identity)["result"]
        args = (self.path, _state_path(self.path), proof["experiment"], "synthetic", "trend_up")
        self.assertEqual(pull_replay(*args, catalog=catalog, limit=1), {"checkpoint": 1, "applied": 1})
        with db(self.path, True) as c:
            append(c, "consumption", "equity/" + DAY, {"fixture": True})
        terminal = self.tick(catalog)
        self.assertEqual((terminal["state"], terminal["rows"], terminal["journal"]),
                         ("quarantined", 1, proof["journal"]))
        with self.assertRaisesRegex(ValueError, "consumed"):
            pull_replay(*args, catalog=catalog)
        self.assertEqual([self.tick(catalog)["state"] for _ in range(3)],
                         ["registered", "completed", "delivered"])
        with db(self.path) as c:
            results = snapshot(c, "synthetic", "trend_up")["replay_experiments"]
            quarantined = next(row for row in results if row["job"] == identity)
            self.assertEqual(quarantined["state"], "quarantined")
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)), 4)

    def test_transient_delivery_retries_after_other_eligible_work_even_when_due(self):
        from handoffs.v21_replay_closeout_findings import CLOCK, make_catalog

        catalog, entries = make_catalog(self.root, [], [])
        job = self.tick(catalog, clock=lambda: CLOCK)["job"]
        self.assertEqual(self.tick(catalog, clock=lambda: CLOCK)["state"], "completed")
        path = self.root / (entries[0]["tape"] + ".json")
        missing = path.with_suffix(".held")
        path.rename(missing)
        self.assertEqual(self.tick(catalog, clock=lambda: CLOCK)["state"], "retry_wait")
        # Real daemon polls can be farther apart than the retry delay.
        due = lambda: CLOCK + 3600
        self.assertEqual([self.tick(catalog, clock=due)["state"] for _ in range(3)],
                         ["registered", "completed", "delivered"])
        missing.rename(path)
        results = [self.tick(catalog, clock=due) for _ in range(4)]
        self.assertEqual(results[-1]["job"], job)
        self.assertEqual(results[-1]["state"], "delivered")

    def test_overlapping_distinct_observations_are_visible_as_dependent_inputs(self):
        from replay_dependence import describe, retain as retain_dependence

        data, _ = scenario()
        last = data.ticks[-1]
        quote, stamp = last.quotes[0]
        altered = replace(data, ticks=(*data.ticks[:-1], replace(last, quotes=((replace(quote, bid=quote.bid - 1), stamp),))))
        with db(self.path, True) as c:
            left = retain_dependence(c, "first", data, {"dependencies": []})
            self.assertEqual(describe(c, "first")["relation"], "unknown")
            right = retain_dependence(c, "second", altered, {"dependencies": []})
            self.assertNotEqual(left, right)
            self.assertEqual(describe(c, "first")["relation"], "potentially overlapping inputs")

    def test_managed_replay_is_refused_before_admission_or_artifact_access(self):
        data, rules = scenario()
        catalog, _ = approved(self.root, data, rules)
        with patch("recovery_admission.PRIVATE", (self.root,)), patch.object(
                type(catalog), "entries", side_effect=AssertionError("must stay closed")):
            self.assertEqual(self.tick(catalog)["reason"], "managed replay recovery is incomplete")
        self.assertFalse(_state_path(self.path).exists())

    def test_interrupted_producer_reuses_its_queued_identity_and_checkpoint(self):
        data, rules = scenario()
        catalog, _ = approved(self.root, data, rules)
        job = self.tick(catalog)["job"]
        interrupted = None

        def stop(path, replay, arms, assumptions):
            nonlocal interrupted
            interrupted = run_replay(path, replay, arms, assumptions, through=2)
            raise SystemExit("disposable producer interrupted")

        with patch("replay_scheduler.run_replay", side_effect=stop), self.assertRaises(SystemExit):
            self.tick(catalog)
        self.assertEqual(self.count("SELECT attempts FROM research_jobs WHERE id=?", (job,)), 1)
        self.assertEqual(self.tick(catalog), {"state": "completed", "job": job, "reason": None})
        self.assertEqual(self.count("SELECT attempts FROM research_jobs WHERE id=?", (job,)), 2)
        self.assertEqual(self.tick(catalog)["applied"], 3)
        with db(self.path) as c:
            self.assertEqual(needed(c, DELIVERED, job)["experiment"], interrupted["id"])
            day = datetime.now(timezone.utc).date().isoformat()
            self.assertEqual(int(get(c, "development_reserved/" + day)), 1)

    def test_actual_callback_runs_discovery_to_verified_experience_and_learning(self):
        from main import research_tick

        catalog, _, _ = discovery_fixture(self.path)
        ingest = SimpleNamespace(diagnostics={}, get_train_test_split=lambda: (pd.DataFrame(), pd.DataFrame()))
        phases = []
        for _ in range(12):
            result = research_tick(self.path, Settings.load(), ingest, None, ADMITTED,
                                   research_origin="synthetic", replay_poll=lambda path: self.tick(catalog))
            phases.append(result["experimental_replay"])
            if phases[-1]["state"] == "delivered":
                break
        self.assertIn("discovering", [phase["state"] for phase in phases], phases)
        self.assertEqual(phases[-1]["state"], "delivered", phases)
        self.assertEqual(self.count("SELECT count(*) FROM strategies"), 0)
        self.assertEqual(self.count("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)), 3)
        body = self.count("SELECT facts FROM research_evidence WHERE subject LIKE 'experimental_episode/%' "
                          "AND kind='loss' LIMIT 1")
        self.assertEqual(json.loads(body)["episode"]["net_usd"], "-0.0309697625")
