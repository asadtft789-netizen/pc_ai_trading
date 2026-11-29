"""Closeout regression across the integrated callback, replay and permanent memory."""
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd

from adaptive_episodes import RECEIPT as REPLAY_RECEIPT, checkpoint, pull_replay
from adaptive_research import LINK, RECEIPT, meta, records
from config import Settings, UniverseConfig
from experiment_store import needed
from feature_discovery import TRIAL
from legacy_research import import_archive
from main import research_tick
from paper_store import db, init
from replay_scheduler import BATCH, DELIVERED, INVESTIGATE, _state_path, advance
from research_diagnostics import stage_questions
from research_director import direct
from research_jobs import job_record
from research_lab import evaluate_experiment
from research_memory import open_questions
from research_proposal import MockProposalProvider
from research_report import render, snapshot
from test_experience_replay import tick
from test_legacy_research import legacy_fixture
from test_replay_scheduler import ADMITTED, discovery_fixture, scenario
from test_research_director import pulse, tape

SCOPE = 'trend_up'


class FinalLearningTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.path = init(self.root / 'research.sqlite', role='research')

    def report(self):
        with db(self.path) as c:
            return snapshot(c, 'synthetic', SCOPE)

    def test_restarted_callback_discovery_to_verified_opposing_latency(self):
        source, assumptions = scenario()
        # The added polls close both simulated arms' positions. The scheduler sees
        # one frozen quote tape and only changes the latency assumption in the retest.
        source = replace(source, ticks=source.ticks + tuple(tick(n, '109', '109.05') for n in (8, 9, 10)))
        catalog, training, later = discovery_fixture(self.path, (source, assumptions))
        ingest = SimpleNamespace(diagnostics={}, get_train_test_split=lambda: (pd.DataFrame(), pd.DataFrame()))
        phases = []
        for _ in range(12):
            result = research_tick(self.path, Settings.load(), ingest, None, ADMITTED, research_origin='synthetic',
                                   replay_poll=lambda path: advance(path, catalog, admission=ADMITTED))
            phases.append(result['experimental_replay'])
            if phases[-1]['state'] == 'delivered':
                break
        self.assertEqual([p['state'] for p in phases][-3:], ['registered', 'completed', 'delivered'])
        self.assertIn('discovering', [p['state'] for p in phases])
        baseline = phases[-1]['job']
        with db(self.path) as c:
            root = job_record(c, baseline)
            selection = root['request']['selection']
            self.assertEqual(selection['kind'], 'discovered_expression')
            training_job = job_record(c, selection['job'])
            proposal = needed(c, TRIAL, selection['job'])
            self.assertEqual(training_job['request']['panel'], training)
            self.assertNotEqual(training, later)
            self.assertEqual(training_job['result']['status'], 'promising')
            self.assertTrue(proposal['definition']['expression'])
            self.assertIsNone(root['request']['parent'])
            accepted = needed(c, DELIVERED, baseline)
            experiment = accepted['experiment']
            self.assertEqual(checkpoint(c, experiment), 3)
            self.assertEqual(needed(c, INVESTIGATE, baseline)['reasons'], ['loss_latency_sensitivity'])
            questions = open_questions(c, 'synthetic', SCOPE)
            self.assertTrue(questions)
        after_loss = render(self.report())
        self.assertIn('How sensitive is the observed outcome to a different entry latency?', after_loss)
        self.assertIn('-0.0309697625 USD', after_loss)

        # Run the existing CLI in fresh processes against the same durable state.
        argv = [sys.executable, '-m', 'replay_scheduler', str(self.path),
                '--catalog', str(catalog.path), '--pin', catalog.pin]
        registered = json.loads(subprocess.check_output(argv, text=True))
        self.assertEqual(registered['state'], 'registered')
        child = registered['job']
        self.assertIn(f'Registration {child}', render(self.report()))
        self.assertIn('entry latency sensitivity (queued)', render(self.report()))
        completed, delivered, idle = [json.loads(subprocess.check_output(argv, text=True)) for _ in range(3)]
        self.assertEqual([p['state'] for p in (completed, delivered, idle)], ['completed', 'delivered', 'idle'])
        self.assertEqual(completed['job'], child)
        with db(self.path) as c:
            follow = job_record(c, child)
            self.assertEqual(follow['request']['parent'], baseline)
            self.assertEqual(follow['request']['arms'], root['request']['arms'])
            self.assertEqual(follow['request']['tape'], root['request']['tape'])
            self.assertEqual(follow['request']['assumptions'],
                             dict(root['request']['assumptions'], order_delay_ticks=2))
            child_experiment = needed(c, DELIVERED, child)['experiment']
            self.assertNotEqual(child_experiment, experiment)
            self.assertEqual(checkpoint(c, child_experiment), 3)
            self.assertTrue({q['id'] for q in questions} <= {q['id'] for q in open_questions(c, 'synthetic', SCOPE)})
            amounts = {}
            groups = set()
            for row in c.execute("""SELECT kind,facts,evidence_set FROM research_evidence
                WHERE subject GLOB 'experimental_episode/*' AND kind IN ('win','loss')"""):
                facts = json.loads(row['facts'])
                groups.add(row['evidence_set'])
                source_id = facts['experiment_id']
                job = baseline if source_id == experiment else child
                self.assertEqual(facts['verification_id'], needed(c, DELIVERED, job)['verification'])
                amounts[source_id] = Decimal(facts['episode']['net_usd'])
            self.assertEqual(amounts, {experiment: Decimal('-0.0309697625'), child_experiment: Decimal('0.006736375')})
            self.assertEqual(amounts[child_experiment] - amounts[experiment], Decimal('0.0377061375'))
            self.assertEqual(len(groups), 1)
            for table in ('strategies', 'intents', 'fills'):
                self.assertEqual(c.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)
        self.assertEqual(pull_replay(self.path, _state_path(self.path), experiment, 'synthetic', SCOPE,
                                     catalog=catalog)['applied'], 0)
        with db(self.path) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM experiment_records WHERE kind=?',
                                       (REPLAY_RECEIPT,)).fetchone()[0], 6)
            self.assertEqual(c.execute('SELECT count(*) FROM research_jobs WHERE batch=?', (BATCH,)).fetchone()[0], 2)
        final = render(self.report())
        self.assertIn('0.006736375 USD', final)
        self.assertIn('2 verified experiments across 1 approved archive', final)

    def test_staged_legacy_report_is_available_before_first_research_tick(self):
        archive = import_archive(legacy_fixture(self.root / 'old.sqlite'), self.root / 'quarantine.json')
        self.assertEqual(len(stage_questions(self.path, archive, 'synthetic', SCOPE)['staged']), 6)
        text = subprocess.check_output([sys.executable, '-m', 'research_report', str(self.path),
                                        '--origin', 'synthetic', '--scope', SCOPE], text=True)
        self.assertIn('Questions from quarantined legacy records', text)
        self.assertIn(archive['archive_sha256'], text)
        self.assertIn('0 measured research observations', text)
        self.assertNotIn('raw lesson', text)

    def test_measured_conflict_on_overlapping_tape_and_worker_failure_are_distinct(self):
        settings = replace(Settings.load(), universe=UniverseConfig(['AAPL', 'SPY']))
        winner = pulse('ge', 1.25)
        loser = pulse('lt', .75)

        def measure(request, *args, **kwargs):
            if request['lane'] == 2:
                raise RuntimeError('disposable worker failure')
            return evaluate_experiment(request, *args, **kwargs)

        def cycle(peak):
            frame, routes = tape(peak_phase=peak)
            with patch('research_director.evaluate_experiment', side_effect=measure):
                return direct(self.path, settings, frame, routes, origin='synthetic', adaptive=True,
                              provider=MockProposalProvider([winner.to_dict(), loser.to_dict()]))

        first = cycle(2)
        before = self.report()
        claim = next(row for row in before['claims'] if row['relation']['candidate'] == winner.identity)
        self.assertEqual(claim['state'], 'tentative')
        self.assertTrue(claim['evidence']['supports'])
        with db(self.path) as c:
            prior_useful = meta(c, 'synthetic', SCOPE)['screen']['useful']
        self.assertNotEqual(cycle(1)['batch'], first['batch'])
        after = self.report()
        contested = next(row for row in after['claims'] if row['identity'] == claim['identity'])
        self.assertEqual(contested['state'], 'contested')
        self.assertTrue(contested['evidence']['supports'] and contested['evidence']['challenges'])
        with db(self.path) as c:
            self.assertEqual(meta(c, 'synthetic', SCOPE)['screen']['useful'], prior_useful)
            self.assertTrue(any(link['relation'] == 'conflicts_with' for _, link in records(c, LINK, limit=256)))
            receipts = [row for _, row in records(c, RECEIPT)]
            self.assertTrue(any(row['state'] == 'failed' and row['reason'] == 'RuntimeError' for row in receipts))
            self.assertTrue(any(row['state'] == 'completed' and row['direction'] == 'unknown' for row in receipts))
        text = render(after)
        self.assertIn('Execution failed (RuntimeError)', text)
        self.assertIn('Inconclusive (', text)
        self.assertIn('Measured rejection (', text)
        self.assertIn('trailed its frozen comparator', text)
        self.assertIn('Too few differing decisions or completed episodes', text)
        self.assertIn('Uncertainty', text)
