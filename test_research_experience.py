import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

from paper_store import db, init, rebuild
from research_experience import sync_experience
from research_memory import retrieve
from rule_review import learn_from_closes


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = init(Path(work.name) / 'experience.sqlite')
        self.end = datetime(2026, 1, 25, 19, tzinfo=timezone.utc)
        with db(self.path, True) as c:
            c.execute("""INSERT INTO strategies(id,rule_ids,status,regime) VALUES
                         ('policy','["trend","rule"]','champion','trend_up')""")
            c.execute("INSERT INTO rules(id,state) VALUES('rule','active')")

    def episode(self, c, lot, exit_price, start=None, close=True, snapshot=True):
        start = start or self.end - timedelta(hours=2)
        end = start + timedelta(hours=1)
        if snapshot:
            c.execute("""INSERT INTO decisions(symbol,t,strategy,target,atr,regime)
                         VALUES('AAPL',?,'policy',1,2,'trend_up')""", (start.isoformat(),))
            c.execute("""INSERT INTO decision_snapshots
                         (symbol,t,strategy,lot,regime,feature_version,readiness_mask,history_ready,
                          flags,rsi,received_at,content_hash) VALUES('AAPL',?,'policy',?,
                         'trend_up','v1',4095,1,'{"trend":true,"momentum":false,"volume":false,"quiet":false}',60,?,'entry-hash')""",
                      (start.isoformat(), lot, start.isoformat()))
        orders = [('buy', '100', 'policy', start)]
        if close:
            orders.append(('sell', str(exit_price), 'later-policy', end))
        for side, price, policy, at in orders:
            ident = lot + side
            c.execute("""INSERT INTO intents(id,lot,symbol,strategy,side,qty,stop_gap,broker,state)
                VALUES(?,?,'AAPL',?,?,'1','2',?,'filled')""", (ident, lot, policy, side, 'broker-' + ident))
            c.execute("INSERT INTO fills(id,intent,qty,price,at) VALUES(?,?,'1',?,?)",
                      ('fill-' + ident, ident, price, at.isoformat()))
        return start, end

    def sync(self, **kwargs):
        return sync_experience(self.path, origin='synthetic', as_of=self.end, **kwargs)

    def test_owned_wins_and_losses_retain_entry_evidence_and_conflicting_outcomes(self):
        with db(self.path, True) as c:
            start, end = self.episode(c, 'W', 110)
            self.episode(c, 'L', 98, start - timedelta(days=1))
            self.episode(c, 'open', 0, start - timedelta(days=2), close=False)
            c.execute("INSERT INTO bars VALUES('AAPL',?,100,114,89,110,2000)", (end.isoformat(),))
            c.execute("""INSERT INTO bar_versions VALUES('AAPL',?,'bar-hash',100,114,89,110,2000,
                       'synthetic','XNYS_1m',?,?,?,1)""",
                      (end.isoformat(),start.isoformat(),end.isoformat(),end.isoformat()))
            rebuild(c)
        self.assertEqual(self.sync()['episodes'], 2)
        self.assertEqual(self.sync()['episodes'], 0)
        with db(self.path) as c:
            lesson, = retrieve(c, 'synthetic', 'trend_up', 'gross_episode/policy')
            self.assertEqual(lesson['status'], 'mixed')
            self.assertEqual(len(lesson['supports']), 1)
            self.assertEqual(len(lesson['counterexamples']), 1)
            win = next(e['facts'] for e in lesson['evidence'] if e['kind']=='win')
            self.assertEqual(win['strategy'], 'policy')
            self.assertEqual(win['fills'][-1]['intent_strategy'], 'later-policy')
            self.assertEqual(win['entry_decision']['content_hash'], 'entry-hash')
            self.assertEqual(win['holding_path']['coverage'], 'full')
            self.assertEqual(Decimal(win['holding_path']['observed_adverse_per_share']), Decimal(11))
            self.assertEqual(Decimal(win['gross_usd']), Decimal(10))
            self.assertIsNone(win['net_usd'])
            self.assertEqual(retrieve(c, 'paper', 'trend_up'), [])
            reasons = {r[0] for r in c.execute('SELECT reason FROM research_questions')}
            self.assertTrue({'failure_investigation','contradiction','entry_signal_association',
                             'volume_association','volatility_association'} <= reasons)

    def test_null_target_and_flat_decision_are_different_observations(self):
        with db(self.path, True) as c:
            for symbol,target in [('AAPL',0),('MSFT',None)]:
                c.execute("""INSERT INTO decisions(symbol,t,strategy,target,regime)
                          VALUES(?,?,'policy',?,'trend_up')""", (symbol,self.end.isoformat(),target))
        self.assertEqual(self.sync(limit=1)['decisions'], 1)
        self.assertEqual(self.sync(limit=1)['decisions'], 1)
        self.assertEqual(self.sync()['decisions'], 0)
        with db(self.path) as c:
            self.assertEqual({tuple(r) for r in c.execute("SELECT kind,direction FROM research_evidence")},
                             {('abstention','unknown'),('observation','unknown')})

    def test_partial_exit_gross_keeps_decimal_ledger_precision(self):
        with db(self.path, True) as c:
            start, end = self.episode(c, 'partial', 0, close=False)
            for i, price in enumerate(('100.2', '100.4')):
                ident = 'partial-sell-' + str(i)
                c.execute("""INSERT INTO intents(id,lot,symbol,strategy,side,qty,stop_gap,broker,state)
                             VALUES(?,'partial','AAPL','later-policy','sell','0.5','2',?,'filled')""",
                          (ident, 'broker-' + ident))
                c.execute("INSERT INTO fills(id,intent,qty,price,at) VALUES(?,?,'0.5',?,?)",
                          ('fill-' + ident, ident, price, (end + timedelta(minutes=i)).isoformat()))
            rebuild(c)
        self.assertEqual(self.sync()['episodes'], 1)
        with db(self.path) as c:
            lesson, = retrieve(c, 'synthetic', 'trend_up', 'gross_episode/policy')
            facts = lesson['evidence'][0]['facts']
            self.assertTrue(facts['matched_fills'])
            self.assertIsInstance(facts['gross_usd'], str)
            self.assertEqual(Decimal(facts['gross_usd']), Decimal('0.3'))
            self.assertEqual(sum((Decimal(r['gross']) for r in facts['outcomes']), Decimal(0)), Decimal('0.3'))
            self.assertEqual(lesson['status'], 'tentative_support')

    def test_historical_rejected_and_inconclusive_trials_stay_distinct(self):
        with db(self.path, True) as c:
            c.execute("INSERT INTO development_batches VALUES('trend_up','2026-01-24',?)",
                      (json.dumps([{'candidate':0,'status':'rejected','trades':22,'pnl':-0.2,'drawdown':-0.01},
                                   {'candidate':1,'status':'inconclusive','trades':1}]),))
            c.execute("INSERT INTO strategies(id,status,regime) VALUES('child','rejected','trend_up')")
            c.execute("""INSERT INTO trials VALUES('child','2026-01-24','development_validation',
                      '{"total_trades":21,"pnl":-0.4}')""")
        result = sync_experience(self.path,as_of=self.end)
        self.assertEqual((result['batches'],result['validations']), (1,1))
        with db(self.path) as c:
            rows = list(c.execute("SELECT origin,direction FROM research_evidence WHERE kind='rejection'"))
            self.assertEqual([tuple(r) for r in rows], [('historical','challenges')]*2)
            self.assertEqual(c.execute("SELECT status FROM strategies WHERE id='child'").fetchone()[0], 'rejected')

    def test_drift_assigns_closed_lots_to_windows_and_requires_two_populated_cohorts(self):
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        self.end = epoch + timedelta(days=((self.end - epoch).days // 28) * 28)
        with db(self.path, True) as c:
            for i in range(39):
                start = self.end - timedelta(days=16 if i < 20 else 4, minutes=2*i)
                self.episode(c, str(i), 110 if i<20 else 102, start)
            rebuild(c)
        self.assertEqual(self.sync()['degradation'], 0)
        with db(self.path, True) as c:
            self.episode(c, 'last', 103, self.end-timedelta(days=5))
            self.episode(c, 'future', 1, self.end+timedelta(hours=2))
            rebuild(c)
        self.assertEqual(self.sync()['degradation'], 1)
        self.assertEqual(self.sync()['degradation'], 0)
        with db(self.path) as c:
            facts = json.loads(c.execute("SELECT facts FROM research_evidence WHERE kind='degradation'").fetchone()[0])
            self.assertEqual((len(facts['earlier_lots']), len(facts['recent_lots'])), (20,20))
            self.assertEqual(Decimal(facts['earlier_mean_gross_usd']), Decimal(10))
            self.assertEqual(c.execute("SELECT status FROM strategies WHERE id='policy'").fetchone()[0], 'champion')

    def test_legacy_lesson_projection_never_invokes_provider(self):
        mutator = Mock()
        with db(self.path, True) as c:
            self.episode(c, 'local', 99, snapshot=False)
            rebuild(c)
        learn_from_closes(self.path, mutator)
        learn_from_closes(self.path, mutator)
        mutator.generate_lesson.assert_not_called()
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM lessons").fetchone()[0], 1)
            f = json.loads(c.execute("SELECT facts FROM research_evidence").fetchone()[0])
            self.assertIsNone(f['entry_decision'])
            self.assertIsNone(f['exit_reason'])

    def test_drift_threshold_uses_exact_decimal_sums_and_records_decimal_text(self):
        from experiment_store import read

        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        self.end = epoch + timedelta(days=((self.end - epoch).days // 28) * 28)
        recent_gross = '0.0800000000000000000001'
        with db(self.path, True) as c:
            for i in range(40):
                at = self.end - timedelta(days=20 if i < 20 else 2)
                lot = 'decimal-' + str(i)
                c.execute("INSERT INTO lots(id,symbol,strategy,qty) VALUES(?,'AAPL','policy','0')", (lot,))
                c.execute("""INSERT INTO outcomes(id,lot,symbol,strategy,gross,at)
                             VALUES(?,?,'AAPL','policy',?,?)""",
                          (lot, lot, '0.1' if i < 20 else recent_gross, at.isoformat()))
        result = sync_experience(self.path, limit=1, as_of=self.end)
        self.assertEqual(result['degradation'], 0)
        with db(self.path) as c:
            ident = c.execute("SELECT id FROM experiment_records WHERE kind='drift_review'").fetchone()[0]
            review = read(c, 'drift_review', ident)
            self.assertEqual(review['status'], 'observed')
            self.assertTrue(all(isinstance(value, str) for value in review['gross_means']))
            self.assertEqual([Decimal(value) for value in review['gross_means']],
                             [Decimal('0.1'), Decimal(recent_gross)])


class NominationTests(unittest.TestCase):
    def setUp(self):
        from research_jobs import install_jobs
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = init(Path(work.name) / 'nominations.sqlite')
        with db(self.path, True) as c:
            install_jobs(c)

    def screen(self, ident, lane, origin='historical', outcome='supported', experiment='screen'):
        from research_jobs import register_job, run_next
        from research_spec import propose_spec
        spec = propose_spec(lane, 0)
        req = {'candidate_id':spec.identity, 'behavior':spec.behavior, 'scope':'trend_up', 'origin':origin,
               'spec':spec.to_dict(), 'experiment':experiment, 'protocol':{'evaluation':'development-fixture'}}
        with db(self.path, True) as c:
            register_job(c, ident, req, batch='batch', lane=lane, priority=1, deadline=100, now=50)
        run_next(self.path, lambda _: {'direction':'supports' if outcome=='supported' else 'unknown',
                                      'origin':origin, 'outcome':outcome}, clock=lambda:51)

    def test_external_shortlist_freezes_all_four_manifests_once(self):
        from research_nominations import freeze_nominations
        ids = [str(lane) for lane in range(5)]
        for lane in range(5):
            self.screen(ids[lane], lane)
        args = (self.path, 'registrar-1', 'trend_up')
        with self.assertRaises(ValueError):
            freeze_nominations(*args, ids)
        selected = freeze_nominations(*args, ids[:4])
        self.assertEqual([s['job_id'] for s in selected], ids[:4])
        self.assertTrue(all(s['manifest']['protocol'] and s['result'] for s in selected))
        self.assertEqual(freeze_nominations(*args, ids[:4]), selected)
        with self.assertRaises(ValueError):
            freeze_nominations(*args, ids[1:])
        with db(self.path) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM strategies').fetchone()[0], 0)

    def test_ineligible_or_duplicate_shortlist_does_not_freeze_partial_state(self):
        from research_nominations import freeze_nominations
        args = (self.path, 'registrar-1', 'trend_up')
        self.screen('good', 0)
        self.screen('same', 0)
        self.screen('synthetic', 1, origin='synthetic')
        self.screen('sparse', 2, outcome='inconclusive')
        self.screen('ablation', 3, experiment='ablation')
        for other in ('same','synthetic','sparse','ablation','missing'):
            with self.subTest(other=other), self.assertRaises(ValueError):
                freeze_nominations(*args, ['good',other])
        self.assertEqual(len(freeze_nominations(*args, ['good'])), 1)
