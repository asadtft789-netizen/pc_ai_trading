"""Regression fixtures for the retired hourly-paper-1 populations and V2.1 intake."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_experience_replay as replay_fixture

import legacy_research as legacy
from adaptive_episodes import SCHEDULED, pull_replay, receive_rows
from adaptive_research import RECEIPT, pick, study_options
from config import Settings, UniverseConfig
from experiment_store import ExperimentIntegrityError, append, needed, read
from experience_replay import ReplayAssumptions, read_evidence, run_replay
from learning_loop import digest
from paper_store import SCHEMA, db, init
from replay_admission import ReplayApproval
from research_jobs import WorkerBusy, heavy_worker
import research_diagnostics as diagnostics
from research_director import direct
from research_proposal import MockProposalProvider
from research_report import render, snapshot
from test_research_director import pulse, tape

STAMP = '2023-11-08T14:35:22.100+00:00'
SCOPE = 'trend_up'


def legacy_fixture(path):
    # This is the original schema, including rules.text and the original timestamps.
    with sqlite3.connect(path) as c:
        c.executescript(SCHEMA)
        c.execute("INSERT INTO meta VALUES('schema','hourly-paper-1')")
        for idx in range(78):
            sid, rid = f'candidate-{idx:02}', f'rule-{idx:02}'
            source = f'raise AssertionError("inert source {idx % 12}")'
            guard = f'guard-{idx % 3}'
            c.execute('INSERT INTO strategies VALUES(?,?,?,?,?,?,?,?,?)',
                      (sid, sid, source, json.dumps([guard, rid]), None, idx, 'retired', SCOPE, STAMP))
            c.execute('INSERT INTO rules VALUES(?,?,?,?,?,?)', (rid, f'raw lesson {idx}', guard, 'unvalidated', STAMP, None))
            train = {'total_trades': 25, 'pnl': 1.25 if idx == 12 else -0.5}
            validation = {'total_trades': 3, 'pnl': 4}
            if idx == 0:
                validation = {'total_trades': 0, 'pnl': 0, '_reason': 'no_data_or_no_signals'}
            if idx == 1:
                validation = {'total_trades': 0, 'pnl': 0, '_reason': 'invalid_input'}
            train_text = json.dumps(train) if idx != 2 else '{ damaged trial payload'
            for phase, metrics in (('train', train_text), ('validation', json.dumps(validation))):
                c.execute('INSERT INTO trials VALUES(?,?,?,?)', (sid, STAMP, phase, metrics))
                c.execute('INSERT INTO reflections VALUES(?,?,?,?)',
                          (f'{sid}/{phase}', sid, f'{phase} note for {sid}', STAMP))
        c.executemany('INSERT INTO decisions VALUES(?,?,?,?,?,?)',
                      ((f'SYM{i}', STAMP, None if i % 2 else '', None, None, None) for i in range(184)))
    return path


class LegacyResearchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = legacy_fixture(self.root / 'hourly.sqlite')
        self.sidecar = self.root / 'learning.sqlite'
        self.sidecar.touch()
        self.archive_path = self.root / 'diagnostics.json'

    def test_quarantine_retains_actual_schema_records_and_audit_counts(self):
        original = self.source.read_bytes()
        archive = legacy.import_archive(self.source, self.archive_path, learning=self.sidecar)
        self.assertEqual(archive, legacy.load_archive(self.archive_path))
        self.assertEqual(archive['classification'], legacy.CLASSIFICATION)
        self.assertEqual(archive['source_sha256'], hashlib.sha256(original).hexdigest())
        summary = archive['summary']
        self.assertEqual([summary[k] for k in ('retired', 'distinct_source_guard', 'trials', 'reflections',
                                               'unvalidated_rules', 'champions', 'fills')], [78, 12, 156, 156, 78, 0, 0])
        self.assertEqual(summary['repeated_candidate_definitions'], 66)
        self.assertEqual(summary['decisions'], {'total': 184, 'assigned': 0, 'unassigned': 184})
        self.assertEqual(summary['learning_sidecar']['state'], 'empty')
        rules = archive['records']['rules']
        self.assertEqual(rules[0]['fields']['text'], 'raw lesson 0')
        self.assertEqual(archive['records']['trials'][4]['fields']['metrics'], '{ damaged trial payload')
        for table, rows in archive['records'].items():
            for row in rows:
                self.assertEqual(row['original_timestamp'], STAMP)
                body = {k: v for k, v in row.items() if k != 'record_sha256'}
                self.assertEqual(row['record_sha256'], legacy.digest([table, body]))
        self.assertEqual(archive['findings'], dict(insufficient_sample=78, unavailable_inputs=1,
            repeated_experiments=132, negative_performance=76, architecture_gap=1,
            conflicting_metrics=1, malformed_or_unknown_trials=1, other_run_failures=1))
        self.assertEqual(legacy.import_archive(self.source, self.archive_path, learning=self.sidecar), archive)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.sidecar.stat().st_size, 0)
        self.assertFalse(list(self.root.glob('*-wal')))
        self.assertEqual(self.archive_path.stat().st_mode & 0o077, 0)
        rendered = json.dumps(legacy.report(archive))
        self.assertNotIn('raw lesson', rendered)
        self.assertNotIn('inert source', rendered)

    def test_refuses_to_overwrite_source_operational_file_or_link(self):
        other = init(self.root / 'operational.sqlite', role='research')
        hardlink = self.root / 'hardlink'
        os.link(self.source, hardlink)
        for output in (self.source, self.sidecar, other, hardlink):
            with self.subTest(output=output), self.assertRaises(ValueError):
                legacy.import_archive(self.source, output)
        self.assertTrue(other.read_bytes().startswith(b'SQLite format 3'))
        self.assertEqual(self.sidecar.stat().st_size, 0)
        self.assertFalse(list(self.root.glob('.phoenix-legacy-*')))

    def test_checks_version_consistent_snapshot_and_bounds_before_publication(self):
        with patch('legacy_research.MAX_ROWS', 77), self.assertRaisesRegex(ValueError, 'record limit'):
            legacy.import_archive(self.source, self.archive_path)
        wal = Path(str(self.source) + '-wal')
        wal.write_bytes(b'pending')
        with self.assertRaisesRegex(ValueError, 'standalone SQLite backup'):
            legacy.import_archive(self.source, self.archive_path)
        wal.unlink()
        with sqlite3.connect(self.source) as c:
            c.execute("UPDATE meta SET v='unknown'")
        with self.assertRaisesRegex(ValueError, 'unsupported legacy SQLite schema'):
            legacy.import_archive(self.source, self.archive_path)
        self.assertFalse(self.archive_path.exists())

    def test_cli_reports_and_rejects_tampered_archive(self):
        cli = [sys.executable, '-m', 'legacy_research']
        imported = subprocess.check_output([*cli, 'import', str(self.source), str(self.archive_path),
                                             '--learning', str(self.sidecar)], text=True)
        self.assertEqual(imported, subprocess.check_output([*cli, 'report', str(self.archive_path)], text=True))
        self.assertEqual(json.loads(imported)['summary']['learning_sidecar']['state'], 'empty')
        self.archive_path.write_text(self.archive_path.read_text().replace('raw lesson 0', 'altered lesson'))
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            legacy.load_archive(self.archive_path)

    def test_stages_questions_only_in_an_explicit_research_database(self):
        archive = legacy.import_archive(self.source, self.archive_path, learning=self.sidecar)
        research = init(self.root / 'research.sqlite', role='research')
        supervisor = init(self.root / 'supervisor.sqlite', role='supervisor')
        for wrong in [supervisor, self.source, self.sidecar]:
            with self.subTest(wrong=wrong), self.assertRaises((ValueError, sqlite3.OperationalError)):
                diagnostics.stage_questions(wrong, archive, 'synthetic', SCOPE)
        staged = diagnostics.stage_questions(research, archive, 'synthetic', SCOPE)
        self.assertEqual(len(staged['staged']), 6)
        self.assertFalse(diagnostics.stage_questions(research, archive, 'synthetic', SCOPE)['staged'])
        with db(research) as c:
            staged = diagnostics.questions(c, 'synthetic', SCOPE)
            self.assertFalse(diagnostics.questions(c, 'historical', SCOPE))
            self.assertFalse(diagnostics.questions(c, 'synthetic', 'range_quiet'))
            for question in staged:
                self.assertEqual(question['domain'], 'legacy_diagnostic')
                self.assertEqual(question['archive_sha256'], archive['archive_sha256'])
            self.assertFalse(c.execute("SELECT 1 FROM sqlite_schema WHERE name='research_evidence'").fetchone())

    def test_director_learns_without_a_champion_or_fills_then_chooses_a_followup(self):
        archive = legacy.import_archive(self.source, self.archive_path, learning=self.sidecar)
        research = init(self.root / 'research.sqlite', role='research')
        diagnostics.stage_questions(research, archive, 'synthetic', SCOPE)
        settings = replace(Settings.load(), universe=UniverseConfig(['SPY', 'AAPL']))
        frame, routes = tape()
        provider = MockProposalProvider([pulse('ge', 1.25).to_dict(), pulse('lt', .75).to_dict()])
        first = direct(research, settings, frame, routes, origin='synthetic', adaptive=True, provider=provider)
        self.assertEqual(direct(research, settings, frame, routes, origin='synthetic', adaptive=True), first)
        with db(research) as c:
            jobs = [json.loads(row[0]) for row in c.execute("SELECT request FROM research_jobs ORDER BY rowid")]
            selected = [job for job in jobs if job.get('context', {}).get('question', {}) and
                        job['context']['question'].get('domain') == 'legacy_diagnostic']
            self.assertTrue(selected)
            findings = [job['context']['question']['finding'] for job in selected]
            self.assertEqual(len(findings), len(set(findings)))
            discovery = next(job for job in selected if job['experiment'] == 'feature_discovery')
            self.assertEqual(discovery['context']['question']['finding'], 'repeated_experiments')
            lesson = needed(c, RECEIPT, discovery['registration_id'])
            self.assertEqual(lesson['direction'], 'supports')
            matching = next(job for job in jobs if job['experiment'] == 'feature_competing')
            self.assertEqual(matching['parent_job'], discovery['registration_id'])
            self.assertIn(lesson['evidence_id'], matching['context']['selection']['sources'])
            for table in ('intents', 'fills', 'strategies'):
                self.assertEqual(c.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)
            self.assertFalse(c.execute('SELECT 1 FROM research_evidence WHERE source_id=?',
                                       (archive['archive_sha256'],)).fetchone())
            document = snapshot(c, 'synthetic', SCOPE)
            self.assertTrue(all(claim['state'] in ('tentative', 'unresolved', 'contested') for claim in document['claims']))
            self.assertIn('Questions from quarantined legacy records', render(document))
            prior = discovery['protocol']
            overlapping = dict(prior, input_id='different-capture-of-same-observations')
            remaining = diagnostics.questions(c, 'synthetic', SCOPE, overlapping)
            self.assertNotIn('repeated_experiments', [q['finding'] for q in remaining])
            disjoint = dict(prior, input_id='distinct-capture', start='2030-01-01', end='2030-02-01')
            self.assertIn('repeated_experiments', [q['finding'] for q in diagnostics.questions(c, 'synthetic', SCOPE, disjoint)])

    def test_older_contradiction_favors_competing_claim_only_on_a_distinct_panel(self):
        from adaptive_research import meta

        research = init(self.root / 'research.sqlite', role='research')
        base = pulse('ge', 1.25)
        candidate, claim = base.identity, digest('disputed')
        prior = dict(hypothesis_id=claim, lane=0, action='screen', candidate_id=candidate,
                     direction='supports', window=['2025-01-01', '2025-03-30'])
        with db(research, True) as c:
            append(c, 'exploratory_registration', 'latest-support', dict(spec=base.to_dict()))
            append(c, RECEIPT, 'older-counterexample', dict(prior, direction='challenges'))
            append(c, RECEIPT, 'latest-support', prior)
            history = [('latest-support', prior)]
            current = dict(start='2025-03-01', end='2025-04-30')
            self.assertEqual([x.action for x in study_options(c, history, 0, current, discovery=False)], ['screen'])
            later = dict(start='2025-05-01', end='2025-06-30')
            choices = study_options(c, history, 0, later, discovery=False)
            selected, _ = pick(choices, meta(c, 'synthetic', SCOPE), 'targeted')
            self.assertEqual((selected.action, selected.parent), ('competing', 'latest-support'))

    def test_scheduled_agent2_intake_pins_archive_and_learns_from_an_unfilled_opportunity(self):
        research = init(self.root / 'research.sqlite', role='research')
        replay = self.root / 'replay.sqlite'
        data = replay_fixture.tape(replay_fixture.tick(1, decision=True), replay_fixture.tick(2))
        run = run_replay(replay, data, (replay_fixture.CANDIDATE, replay_fixture.CASH), ReplayAssumptions())
        identity = run['id']
        archive = data.archive
        with self.assertRaisesRegex(ExperimentIntegrityError, 'archive mismatch'):
            pull_replay(research, replay, identity, 'synthetic', SCOPE, expected_archive='wrong')
        unpinned = init(self.root / 'unpinned.sqlite', role='research')
        receive_rows(unpinned, identity, 'synthetic', SCOPE, read_evidence(replay, identity, limit=1))
        with self.assertRaisesRegex(ExperimentIntegrityError, 'previously unpinned'):
            pull_replay(unpinned, replay, identity, 'synthetic', SCOPE, expected_archive=archive)
        with self.assertRaisesRegex(ExperimentIntegrityError, 'independently approved'):
            pull_replay(research, replay, identity, 'retained_development', SCOPE, expected_archive=archive)
        self.assertEqual(pull_replay(research, replay, identity, 'synthetic', SCOPE,
                                     expected_archive=archive, limit=1), {'checkpoint': 1, 'applied': 1})
        rows = read_evidence(replay, identity, after=1)
        with self.assertRaisesRegex(ExperimentIntegrityError, 'requires pinned producer'):
            receive_rows(research, identity, 'synthetic', SCOPE, rows)
        self.assertEqual(pull_replay(research, replay, identity, 'synthetic', SCOPE,
                                     expected_archive=archive), {'checkpoint': 3, 'applied': 2})
        self.assertEqual(pull_replay(research, replay, identity, 'synthetic', SCOPE,
                                     expected_archive=archive)['applied'], 0)
        with db(research) as c:
            self.assertEqual(needed(c, SCHEDULED, identity)['archive'], archive)
            self.assertEqual(c.execute("SELECT count(*) FROM research_evidence WHERE kind IN ('win','loss')").fetchone()[0], 0)
            self.assertTrue(c.execute("SELECT 1 FROM research_questions WHERE reason='entry_attribution'").fetchone())
            self.assertEqual(c.execute("SELECT count(*) FROM fills").fetchone()[0], 0)

    def test_retained_replay_regeneration_uses_existing_worker_fence(self):
        research = init(self.root / 'research.sqlite', role='research')
        identity = digest('fixture experiment')
        approval = ReplayApproval(identity, digest('fixture archive'), digest('fixture tape'), SCOPE,
                                  (('equity', '2025-03-11'),))
        with heavy_worker(research), self.assertRaises(WorkerBusy):
            pull_replay(research, self.root / 'replay.sqlite', identity, 'retained_development', SCOPE,
                        approval=approval)
        with db(research) as c:
            self.assertIsNone(read(c, SCHEDULED, identity))

    def test_scheduled_first_admission_rejects_tampered_producer_money_atomically(self):
        research = init(self.root / 'research.sqlite', role='research')
        replay = self.root / 'replay.sqlite'
        data, assumptions = replay_fixture.ReplayExperience().scenario()
        run = run_replay(replay, data, (replay_fixture.CANDIDATE, replay_fixture.CASH), assumptions)
        identity = run['id']
        altered = next(row for row in read_evidence(replay, identity) if row['body'].get('arm') == 'candidate')
        body = dict(altered['body'], net_usd='1')
        with sqlite3.connect(replay) as c:
            c.execute("DROP TRIGGER freeze_replay_evidence_UPDATE")
            c.execute("UPDATE replay_evidence SET body=?,body_hash=? WHERE experiment=? AND sequence=?",
                      (json.dumps(body), digest(body), identity, altered['sequence']))
        with self.assertRaisesRegex(ExperimentIntegrityError, 'disagrees with attributed fills'):
            pull_replay(research, replay, identity, 'synthetic', SCOPE, expected_archive=data.archive)
        with db(research) as c:
            self.assertIsNone(read(c, SCHEDULED, identity))
            self.assertFalse(c.execute("SELECT 1 FROM experiment_records WHERE kind='adaptive_episode_receipt'").fetchone())
