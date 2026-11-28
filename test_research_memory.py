"""Independent, deterministic examinations of the researcher's evidence handling."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from paper_store import db, init
from research_memory import (
    examine, install_memory, next_question, on_cooldown, open_questions, priorities,
    record_question, remember, resolve_question, retrieve,
)


class ResearchMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = init(Path(tmp.name) / 'operational.sqlite')
        with db(self.path, True) as c:
            install_memory(c)

    def measure(self, c, source_id, **changes):
        fields = dict(origin='synthetic', scope='trend_up', subject='breakout coverage',
                      kind='experiment', direction='supports', facts={'ready_bars': 4, 'eligible': 8},
                      retest='Repeat on a disjoint fixture interval.', lane=1)
        fields.update(changes)
        return remember(c, source_id=source_id, **fields)

    def test_replay_retains_identity_and_rejects_changed_measurement(self):
        with db(self.path, True) as c:
            self.assertEqual(self.measure(c, 'result-a'), self.measure(c, 'result-a'))
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'append-only'):
                c.execute('DELETE FROM research_evidence')
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'append-only'):
                c.execute("UPDATE research_evidence SET direction='unknown'")
            with self.assertRaisesRegex(ValueError, 'conflicting'):
                self.measure(c, 'result-a', facts={'ready_bars': 5})
        with db(self.path, True) as c:
            install_memory(c)
            lesson, = retrieve(c, 'synthetic', 'trend_up')
            self.assertEqual(lesson['supporting'], 1)
            self.assertEqual(lesson['evidence'][0]['facts']['ready_bars'], 4)
            self.assertTrue(lesson['uncertainty'] and lesson['retest'])
            self.assertEqual(lesson['counterexamples'], [])
            self.assertTrue(examine(c, 'synthetic', 'trend_up')['ok'])

    def test_context_and_contradiction_survive_many_recent_unrelated_results(self):
        with db(self.path, True) as c:
            counter = self.measure(c, 'counter', direction='challenges')
            for n in range(10):
                self.measure(c, f'support-{n}')
                self.measure(c, f'other-{n}', subject=f'other-{n}')
            self.measure(c, 'paper', origin='paper', direction='unknown', kind='abstention')
            lesson, = retrieve(c, 'synthetic', 'trend_up', limit=1)
            self.assertEqual((lesson['status'], lesson['supporting']), ('mixed', 10))
            self.assertEqual(lesson['counterexamples'], [counter])
            self.assertEqual(lesson['subject'], next_question(c, 'synthetic', 'trend_up')['subject'])
            paper, = retrieve(c, 'paper', 'trend_up')
            self.assertEqual(paper['status'], 'insufficient')
            self.assertFalse(paper['supports'] or paper['counterexamples'])
            self.assertEqual(retrieve(c, 'synthetic', 'range_quiet'), [])
            self.assertEqual(open_questions(c, 'paper', 'trend_up'), [])
            self.measure(c, 'unavailable', origin='paper', direction='unknown')
            self.assertEqual(next_question(c, 'paper', 'trend_up')['reason'], 'knowledge_gap')

    def test_three_unique_failures_cool_one_evidence_set_and_generate_investigation(self):
        with db(self.path, True) as c:
            context = ('synthetic', 'trend_up', 'breakout coverage')
            args = dict(direction='challenges', evidence_set='window-1', kind='rejection')
            for n in range(2):
                self.measure(c, f'failed-{n}', **args)
                self.measure(c, f'failed-{n}', **args)
            self.assertFalse(on_cooldown(c, *context, 'window-1'))
            self.measure(c, 'failed-2', **args)
            self.assertTrue(on_cooldown(c, *context, 'window-1'))
            self.assertFalse(on_cooldown(c, *context, 'window-2'))
            question = next_question(c, *context[:2])
            self.assertEqual(question['reason'], 'unchanged_evidence')
            self.assertIn('coverage', question['retest'])

    def test_resolution_requires_a_new_scoped_observation_and_preserves_history(self):
        with db(self.path, True) as c:
            old = self.measure(c, 'old')
            args = ('synthetic', 'trend_up', 'breakout coverage', 'sample_overlap', 'Use disjoint intervals.')
            q = record_question(c, *args)
            unknown = self.measure(c, 'missing', direction='unknown')
            other = self.measure(c, 'external', origin='historical')
            for ident in (old, unknown, other):
                with self.assertRaises(ValueError):
                    resolve_question(c, q, ident, 'Retested on separate intervals.')
            new = self.measure(c, 'independent')
            resolve_question(c, q, new, 'Retested on separate intervals.')
            self.assertNotIn(q, [r['id'] for r in open_questions(c, *args[:2])])
            self.assertEqual(c.execute('select resolution from research_questions where id=?', (q,)).fetchone()[0], new)
            self.assertEqual(record_question(c, *args), q)
            self.measure(c, 'additional-window', direction='challenges')
            self.assertNotEqual(record_question(c, *args), q)

    def test_meta_learning_uses_information_and_distinct_inputs(self):
        with db(self.path, True) as c:
            for i in range(6):
                self.measure(c, f'duplicate-{i}', evidence_set='same-window',
                             facts={'pnl': 99999}, lane=0)
            for i in range(3):
                self.measure(c, f'negative-{i}', evidence_set=f'window-{i}',
                             direction='challenges', facts={'pnl': -50}, lane=1)
                self.measure(c, f'unknown-{i}', evidence_set=f'window-{i}',
                             direction='unknown', facts={'ready_bars': 0}, lane=2)
            self.assertEqual(priorities(c, 'synthetic', 'trend_up'), {0: 0, 1: 2, 2: -2, 3: 0, 4: 0})
            self.assertEqual(priorities(c, 'paper', 'trend_up'), dict.fromkeys(range(5), 0))

    def test_exam_detects_corrupt_lesson_independently(self):
        with db(self.path, True) as c:
            self.measure(c, 'a')
            c.execute('update research_lessons set challenging=20')
            exam = examine(c, 'synthetic', 'trend_up')
            self.assertFalse(exam['ok'])
            self.assertEqual(exam['failing_ids'], ['breakout coverage'])

    def test_unattributed_narratives_and_unknown_origins_are_ineligible(self):
        with db(self.path, True) as c:
            for changes in ({'facts': {'narrative': 'I am certain this generated rule wins'}},
                            {'kind': 'model_response'}, {'origin': 'model'},
                            {'facts': {'pnl': float('nan')}}, {'lane': True}):
                with self.assertRaises(ValueError):
                    self.measure(c, 'untrusted', **changes)
            self.assertEqual(retrieve(c, 'synthetic', 'trend_up'), [])

    def test_frozen_intelligence_examination_is_isolated_and_detects_bad_reasoning(self):
        from unittest.mock import patch
        from research_exam import run_exam
        with db(self.path) as c:
            empty = retrieve(c, 'synthetic', 'exam-equity')
        exam = run_exam()
        self.assertEqual(exam, run_exam())
        self.assertTrue(exam['ok'], exam['checks'])
        self.assertEqual(len(exam['checks']), 7)
        with db(self.path) as c:
            self.assertEqual(retrieve(c, 'synthetic', 'exam-equity'), empty)
        with patch('research_exam.priorities', return_value=dict.fromkeys(range(5), 0)):
            impaired = run_exam()
        self.assertFalse(impaired['ok'])
        self.assertFalse(impaired['checks']['reward_informative_rejections'])
