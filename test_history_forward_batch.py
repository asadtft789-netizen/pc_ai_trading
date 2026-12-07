"""Chronology, shared trials, and signed capture tests for batched forward research."""
from contextlib import nullcontext
from hashlib import sha256
from math import sin
import sqlite3
from unittest import TestCase
from unittest.mock import patch

import history_forward as forward
import history_forward_batch as batch
import history_forward_capture as capture
from history_discovery_inputs import FEATURES
from history_inputs import SPAN, SYMBOLS, digest, encode
import test_history_forward as fixtures


def planted(start, count=160, *, unconditional=False):
    rows = []
    for index in range(count):
        for slot, symbol in enumerate(SYMBOLS):
            signal = (-1 if slot else 1) * sin(index*.57)
            flows = [signal*(1+(i%3)*.05) + .23*sin(i+index*.17) for i in range(len(FEATURES))]
            gross = 125. if unconditional else signal*350 + 22*sin(index*.33)
            rows.append((start+index*forward.alpha.HORIZON, symbol, gross, encode(flows)))
    return rows


class BatchTests(TestCase):
    def test_screen_examines_one_choice_per_clock_and_controls_for_rising_markets(self):
        for unconditional, expected in ((False, 'screen_pass'), (True, 'no_increment_over_market')):
            rows = planted(0, unconditional=unconditional)
            midpoint = len(rows)//2
            fit, screen = batch._row_panel(rows[:midpoint]), batch._row_panel(rows[midpoint:])
            result = batch._screen((('momentum','high',50),), fit, screen, batch.search.thresholds(fit),
                                   batch._comparison(screen), screen.clocks[len(screen.clocks)//2])
            self.assertEqual(result['status'], expected)
            self.assertLessEqual(result['fit'], len(fit.clocks)//2)
            self.assertLessEqual(result['earlier'], len(screen.clocks)//4)

    def test_refinement_allocates_slots_to_positive_measured_leaders(self):
        seen = {((name, side, rank),) for name in batch.NAMES for side, rank in (('high',60),('low',40))}
        leader = ('persistent-leader', (('momentum','high',60),), 13.)
        new = batch._proposals(seen, [leader], batch.NEW_PER_TICK)
        self.assertEqual(sum(parent == leader[0] for _, _, parent in new), batch.NEW_PER_TICK*7//10)
        self.assertTrue(any(parent is None for _, _, parent in new))


class IntegratedBatchTests(TestCase):
    # Use the disposable signed fixture without inheriting the legacy test cases.
    setUp = fixtures.ForwardResearchTests.setUp
    signed = fixtures.ForwardResearchTests.signed
    enroll = fixtures.ForwardResearchTests.enroll
    manifest = fixtures.ForwardResearchTests.manifest
    bar = fixtures.ForwardResearchTests.bar
    observation = fixtures.ForwardResearchTests.observation
    outcome = fixtures.ForwardResearchTests.outcome

    def test_capture_rejects_an_existing_unbound_journal(self):
        journal = self.root/'journal'
        journal.mkdir(mode=0o700)
        with sqlite3.connect(journal/'capture.sqlite') as existing:
            existing.execute('CREATE TABLE protected_data(id INTEGER)')
        with self.assertRaisesRegex(ValueError, 'own SQLite journal'):
            with capture._store(journal, 'fixture'):
                self.fail('foreign journal was admitted')
        with sqlite3.connect(journal/'capture.sqlite') as existing:
            self.assertEqual(existing.execute('SELECT name FROM sqlite_master').fetchall(), [('protected_data',)])

    def test_batch_uses_settled_labels_and_locks_multiple_forecasts_before_one_outcome(self):
        cohort = self.enroll(31)
        start = self.start + forward.alpha.HORIZON + forward.OFFSET
        rows = planted(start)
        target = rows[-1][0]+2*forward.alpha.HORIZON
        with forward._store() as c:
            journal = forward._witness(self.site, self.witness)
            def seed():
                for i in range(0, len(rows), 2):
                    entry = rows[i][0]
                    c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)', (entry,cohort,None,entry-SPAN,
                        encode(dict(features={symbol:forward.inputs.parse(data) for _,symbol,_,data in rows[i:i+2]}))))
                    c.execute('INSERT INTO seals VALUES(?,?,?)', (entry,entry-SPAN,'synthetic-fixture'))
                    for _, symbol, gross, _ in rows[i:i+2]:
                        c.execute('INSERT INTO outcomes VALUES(?,?,?,?,?)', (entry,symbol,entry+forward.alpha.HORIZON,
                           gross,encode(dict(state='settled',gross_bps=str(gross)))))
            journal.recover(c,self.now)
            journal.atomic(c,'forward_outcome','already-settled-fixture',seed,self.now)
        self.now = target-SPAN
        prepared = self.observation(cohort,target)
        current = {symbol: [1.2 if i==0 else .87 for _ in FEATURES] for i,symbol in enumerate(SYMBOLS)}
        with patch.object(forward, '_features', return_value=current):
            forecast = forward.predict(self.site,self.signers,self.witness,*prepared)
        self.assertGreaterEqual(forecast['new_hypotheses'], 20)
        self.assertGreaterEqual(forecast['sealed_candidates'], 2)
        self.assertLess(forecast['witnessed_at'], target)
        self.now = target+forward.alpha.HORIZON
        for symbol in SYMBOLS:
            packet = self.outcome(cohort,target,symbol)
            self.assertEqual(forward.settle(self.site,self.signers,self.witness,*packet)['state'], 'settled')
            self.assertEqual(forward.settle(self.site,self.signers,self.witness,*packet)['state'], 'outcome_already_recorded')
        result = forward.report(self.site,self.witness)
        self.assertEqual(result['batch']['result_rows'], 2*forecast['sealed_candidates'])
        self.assertEqual(result['batch']['by_source'][0]['market_clocks'], 1)
        selected = next(iter(result['recent'][0]['candidates']))
        details = forward.report(self.site,self.witness,selected)['batch']
        self.assertEqual(details['result_rows'], 2)
        self.assertGreater(details['by_source'][0]['rmse_bps'], 0)
        with forward._store(read_only=True) as c:
            self.assertEqual(len(forward._own_rows(c, self.manifest(self.start,31),target-forward.LEAD)), len(rows))

    def test_capture_requires_canonical_owner_release_and_delivers_signed_receipt_after_restart(self):
        self.now = self.start-60
        m = forward.manifest(self.start,1,capture.SOURCE,self.pin,'capturer',sha256(self.signers).hexdigest())
        cohort = forward.register(self.site,self.signers,self.witness,*self.signed('forward-register',manifest=m),self.rights)
        release = forward.capture_release(self.site,self.witness,cohort)
        body, signature = self.signed('forward-capture', **{k: release[k] for k in ('cohort','manifest','registered_at','checkpoint')})
        journal, outbox = self.root/'journal', self.root/'outbox'
        journal.mkdir(mode=0o700)
        outbox.mkdir(mode=0o700)
        def cycle():
            return capture.tick(body,signature,self.signers,self.rights,journal,outbox,self.key,self.signers)
        with patch.object(capture.request,'build_opener') as provider:
            with self.assertRaisesRegex(ValueError, 'signature'):
                capture.tick(dict(body, checkpoint='9'*64),signature,self.signers,self.rights,journal,outbox,self.key,self.signers)
            cycle()
            provider.assert_not_called()
        entry = self.start+forward.alpha.HORIZON+forward.OFFSET
        cutoff = entry-forward.LEAD
        class FakeResponse:
            status = 200
            def __init__(self,url):
                self.url = url
            def read(self, count):
                options = capture.urlparse.parse_qs(capture.urlparse.urlparse(self.url).query)
                lower, upper = int(options['startTime'][0]), int(options['endTime'][0])+1
                return encode([[t,'101','102','100','101.9','50',t+SPAN*1000-1,'0',73,'24','0','0']
                               for t in range(lower, upper, SPAN*1000)]).encode()
            def geturl(self):
                return self.url
        class FakeOpener:
            def open(self, req, *, timeout):
                return nullcontext(FakeResponse(req.full_url))
        with patch.object(capture.request,'build_opener',return_value=FakeOpener()):
            for stamp in range(cutoff-25*SPAN,cutoff+1,SPAN):
                self.now = stamp
                cycle()
            observe = next(outbox.glob(f'observe-{entry}.*.receipt'))
            self.assertTrue(observe.exists())
            self.assertEqual(cycle()['published_receipts'],0)
            document, signed = forward.receipts.read(observe)
            self.assertTrue(all(bar is not None for row in document['observations'] for bar in row['warmup']))
            self.assertEqual(forward.predict(self.site,self.signers,self.witness,document,signed)['state'],'forecast_sealed')
            for stamp in range(entry,entry+forward.alpha.HORIZON+1,SPAN):
                self.now = stamp
                cycle()
            for symbol in SYMBOLS:
                packet = next(outbox.glob(f'outcome-{entry}-{symbol}.*.receipt'))
                self.assertEqual(forward.settle(self.site,self.signers,self.witness,*forward.receipts.read(packet))['state'],'settled')
            self.assertEqual(cycle()['published_receipts'],0)
