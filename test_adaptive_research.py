"""End-to-end adaptive research and durable knowledge on frozen fixture data."""
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from adaptive_episodes import pull_replay, receive_rows
from adaptive_exam import periodic
from adaptive_research import EXAM, LINK, RECEIPT, meta, records
from config import Settings, UniverseConfig
from experiment_store import ExperimentIntegrityError, needed
from learning_loop import digest
from paper_store import db, get, init
from research_director import direct, install
from research_memory import retrieve
from research_proposal import MockProposalProvider
from research_report import render, snapshot
from test_research_director import pulse, tape


class AdaptiveResearchTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = init(Path(directory.name) / 'research.sqlite')
        self.settings = replace(Settings.load(), universe=UniverseConfig(['SPY', 'AAPL']))
        self.frame, self.routes = tape()
        self.winner = pulse('ge', 1.25)
        self.loser = pulse('lt', .75)

    def cycle(self, *, provider=None, frame=None, routes=None):
        return direct(self.path, self.settings, self.frame if frame is None else frame,
                      self.routes if routes is None else routes,
                      origin='synthetic', adaptive=True, provider=provider)

    def test_observation_discovery_registered_comparison_lesson_followup_and_restart(self):
        provider = MockProposalProvider([self.winner.to_dict(), self.loser.to_dict()])
        first = self.cycle(provider=provider)
        self.assertEqual(self.cycle(), first)
        with db(self.path) as c:
            jobs = [json.loads(row[0]) for row in c.execute("SELECT request FROM research_jobs ORDER BY rowid")]
            self.assertEqual({j['lane'] for j in jobs}, set(range(5)))
            self.assertLessEqual(len(jobs), 7)
            date = datetime.now(timezone.utc).date().isoformat()
            self.assertEqual(int(get(c, 'development_reserved/' + date)), len(jobs))
            gate = next(j for j in jobs if j['experiment'] == 'feature_discovery')
            result = needed(c, 'exploratory_result', gate['registration_id'])['result']
            self.assertEqual(result['direction'], 'supports', result)
            later = next(j for j in jobs if j['experiment'] == 'feature_competing')
            self.assertEqual(later['parent_job'], gate['registration_id'])
            self.assertEqual(later['observation'], first['observation'])
            self.assertEqual(later['discovered_feature'], gate['discovered_feature'])
            previous = needed(c, RECEIPT, gate['registration_id'])
            self.assertIn(previous['evidence_id'], later['context']['selection']['sources'])
            self.assertTrue(any(link['relation'] == 'competes_with' for _, link in records(c, LINK)))
            report = snapshot(c, 'synthetic', 'trend_up')
            self.assertEqual(c.execute("SELECT count(*) FROM intents").fetchone()[0], 0)
            self.assertIn('feature_competing', render(report))

    def test_adaptive_batch_resumes_its_reserved_slots_after_interruption(self):
        with patch('research_director._materialize', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.cycle()
        with db(self.path) as c:
            prior = dict(c.execute("SELECT slot,ordinal FROM director_proposals"))
            self.assertEqual(len(prior), 5)
        resumed = self.cycle()
        self.assertEqual(resumed, self.cycle())
        with db(self.path) as c:
            self.assertEqual(dict(c.execute("SELECT slot,ordinal FROM director_proposals WHERE ordinal<5")), prior)
            self.assertEqual(len(records(c, EXAM)), 1)
            self.assertTrue(c.execute(
                "SELECT 1 FROM research_jobs WHERE json_extract(request,'$.planner')='phoenix-adaptive-planner/v2'"
            ).fetchone())

    def test_accumulated_results_change_initial_plans_on_a_disjoint_panel(self):
        first = self.cycle(provider=MockProposalProvider([self.winner.to_dict(), self.loser.to_dict()]))
        frame, routes = tape('2025-09-01')
        second = self.cycle(frame=frame, routes=routes)
        with db(self.path) as c:
            prior = c.execute("SELECT experiment FROM director_proposals WHERE batch=? AND ordinal=0",
                              (first['batch'],)).fetchone()[0]
            self.assertEqual(prior, 'screen')
            rows = c.execute("""SELECT p.parent,j.request FROM director_proposals p
                JOIN research_jobs j ON j.id=p.slot
                WHERE p.batch=? AND p.ordinal<5 AND p.experiment='refinement'""",
                             (second['batch'],)).fetchall()
            self.assertTrue(rows)
            parent = needed(c, 'exploratory_registration', rows[0]['parent'])
            refined = json.loads(rows[0]['request'])
            self.assertEqual(refined['control_spec'], parent['spec'])
            self.assertNotEqual(refined['modification']['before'], refined['modification']['after'])
            self.assertIn(needed(c, RECEIPT, rows[0]['parent'])['evidence_id'],
                          refined['context']['selection']['sources'])

    def test_mathematical_feature_does_not_treat_late_receipts_as_ready(self):
        import pandas as pd
        from adaptive_features import discover, values
        feature = discover(0)
        eligible = self.frame.assign(received_at=self.frame.index.get_level_values('timestamp'))
        expected = values(feature, eligible, 'historical')
        expected_ready = expected.notna().to_numpy().nonzero()[0]
        i = int(expected_ready[0])
        row = eligible.index[i]
        eligible.loc[row, 'received_at'] += pd.Timedelta(seconds=121)
        delayed = values(feature, eligible, 'historical')
        self.assertTrue(pd.isna(delayed.iloc[i]))
        self.assertTrue(pd.isna(delayed.iloc[i + 1]))
        self.assertTrue(pd.notna(delayed.iloc[i + 21]))
        self.assertEqual(feature['expression']['version'], 'phoenix-math-feature-v1')

    def test_examination_runs_once_daily_and_changes_with_identity(self):
        with db(self.path, True) as c:
            install(c)
            self.assertEqual(periodic(c, 'a', clock=lambda: 100000),
                             periodic(c, 'a', clock=lambda: 100100))
            self.assertEqual(len(records(c, EXAM)), 1)
            result = periodic(c, 'a', clock=lambda: 200000)
            self.assertTrue(result['ok'])
            self.assertEqual(len(records(c, EXAM)), 2)

    def test_overlaps_do_not_add_independent_information(self):
        from adaptive_research import outcome
        candidate = self.cycle(provider=MockProposalProvider([self.winner.to_dict()]))
        with db(self.path, True) as c:
            request = json.loads(c.execute("SELECT request FROM research_jobs WHERE batch=? AND lane=0",
                                           (candidate['batch'],)).fetchone()[0])
            meta_before = meta(c, 'synthetic', 'trend_up')[request['experiment']]
            baseline = needed(c, RECEIPT, request['registration_id'])
            job = dict(id='frozen-counterexample', result={'direction': 'challenges'}, lane=0, state='completed')
            evidence = 'counterexample-fixture'
            outcome(c, job, request, evidence)
            contrary = needed(c, RECEIPT, job['id'])
            self.assertFalse(contrary['informative'])
            self.assertTrue(any(link['left'] == ['evidence', baseline['evidence_id']]
                                and link['right'] == ['evidence', evidence]
                                for _, link in records(c, LINK)))
            self.assertLessEqual(meta(c, 'synthetic', 'trend_up')[request['experiment']]['useful'],
                                 meta_before['useful'])

    def test_episode_receipts_are_atomic_scoped_and_influence_next_research(self):
        from test_replay_scheduler import scheduled_fixture, scenario

        data, assumptions = scenario()
        catalog, experiment, store = scheduled_fixture(self.path, data, assumptions)
        with patch('adaptive_episodes._effect', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                pull_replay(self.path, store, experiment, 'synthetic', 'trend_up', catalog=catalog)
        self.assertEqual(pull_replay(self.path, store, experiment, 'synthetic', 'trend_up', catalog=catalog),
                         {'checkpoint': 3, 'applied': 3})
        self.cycle()
        with db(self.path) as c:
            loss, = c.execute("SELECT id,subject FROM research_evidence WHERE kind='loss'")
            self.assertFalse(retrieve(c, 'paper', 'trend_up', loss['subject']))
            self.assertTrue(any(link['relation'] == 'motivated_by' and link['right'] == ['evidence', loss['id']]
                                for _, link in records(c, LINK, limit=250)))

    def test_native_experimental_episodes_arrive_via_verified_producer_feed(self):
        from test_replay_scheduler import scheduled_fixture, scenario

        data, assumptions = scenario()
        catalog, experiment, store = scheduled_fixture(self.path, data, assumptions)
        result = pull_replay(self.path, store, experiment, 'synthetic', 'trend_up', catalog=catalog)
        self.assertEqual(result, {'checkpoint': 3, 'applied': 3})
        self.assertEqual(pull_replay(self.path, store, experiment, 'synthetic', 'trend_up', catalog=catalog)['applied'], 0)
        with self.assertRaisesRegex(ValueError, 'origin or endpoint'):
            pull_replay(self.path, store, experiment, 'retained_development', 'trend_up', catalog=catalog)
        with db(self.path) as c:
            loss, = c.execute("SELECT id,facts FROM research_evidence WHERE kind='loss'").fetchall()
            self.assertEqual(json.loads(loss['facts'])['episode']['net_usd'], '-0.0309697625')
            report = snapshot(c, 'synthetic', 'trend_up')
            self.assertTrue(any(x['classification'] == 'paired_contrast' for x in report['attributed_episodes']))
            self.assertTrue(any(x['classification'] == 'failure_investigation' for x in report['attributed_episodes']))

    def test_matched_missed_opportunity_is_a_question_without_a_second_win(self):
        import test_experience_replay as fixture
        from test_replay_scheduler import scheduled_fixture

        start = fixture.tick(1, features=(fixture.feature(fixture.CUT + fixture.T),), decision=True)
        data = fixture.tape(start, fixture.tick(2), fixture.tick(3, "109", "109.02"),
                            fixture.tick(4, "109", "109.02"), fixture.tick(5, "109", "109.02"))
        catalog, experiment, store = scheduled_fixture(self.path, data)
        self.assertEqual(pull_replay(self.path, store, experiment, 'synthetic', 'trend_up', catalog=catalog)['applied'], 3)
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM research_evidence WHERE kind='win'").fetchone()[0], 1)
            self.assertTrue(c.execute("SELECT 1 FROM research_questions WHERE reason='missed_opportunity'").fetchone())

    def test_replay_learning_rejects_altered_pair_and_groups_shared_archives(self):
        from experience_replay import read_evidence
        from test_replay_scheduler import ADMITTED, scenario, scheduled_fixture
        from replay_scheduler import advance

        data, assumptions = scenario()
        catalog, experiment, store = scheduled_fixture(self.path, data, assumptions)
        page = read_evidence(store, experiment)
        pair = page[-1]
        altered = dict(pair['body'], left_minus_right_usd='1')
        with self.assertRaisesRegex(ExperimentIntegrityError, 'independent source proof'):
            receive_rows(self.path, experiment, 'synthetic', 'trend_up',
                         [*page[:-1], dict(pair, body=altered, body_hash=digest(altered))])
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind='adaptive_episode_receipt'"
                                       ).fetchone()[0], 0)
        self.assertEqual(advance(self.path, catalog, admission=ADMITTED)['applied'], 3)
        self.assertEqual([advance(self.path, catalog, admission=ADMITTED)['state'] for _ in range(3)],
                         ['registered', 'completed', 'delivered'])
        with db(self.path) as c:
            self.assertEqual(c.execute(
                "SELECT count(DISTINCT evidence_set) FROM research_evidence WHERE kind='loss'").fetchone()[0], 1)

    def test_adaptive_discovery_cannot_use_a_second_daily_budget(self):
        from paper_store import put

        utc_day = datetime.now(timezone.utc).date().isoformat()
        with db(self.path, True) as c:
            put(c, 'development_reserved/' + utc_day, 99)
        self.cycle()
        with db(self.path) as c:
            self.assertEqual(int(get(c, 'development_reserved/' + utc_day)), 100)
            self.assertEqual(c.execute("SELECT count(*) FROM research_candidate_slots").fetchone()[0], 1)
