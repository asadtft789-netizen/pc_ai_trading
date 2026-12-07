"""Regression cases for the PR #52 forward activation blockers."""
from hashlib import sha256
import os
import sqlite3
from unittest import TestCase
from unittest.mock import patch

import history_forward as forward
import history_forward_batch as batch
import history_forward_receipts as receipts
import history_owner_integrity as integrity
from history_inputs import SYMBOLS, digest, encode
import test_history_forward as fixtures
from test_history_forward_batch import planted


class ActivationCases(TestCase):
    setUp = fixtures.ForwardResearchTests.setUp
    signed = fixtures.ForwardResearchTests.signed
    enroll = fixtures.ForwardResearchTests.enroll
    manifest = fixtures.ForwardResearchTests.manifest
    bar = fixtures.ForwardResearchTests.bar
    observation = fixtures.ForwardResearchTests.observation
    outcome = fixtures.ForwardResearchTests.outcome

    def packet(self, stem, record):
        document, signature = record
        return receipts.publish(self.root/'forward-inbox',stem,(encode(document)+'\n').encode('ascii'),signature)

    def tick(self):
        return forward.tick(self.site,self.signers,self.witness)

    def test_receipt_in_pre_midnight_window_and_after_first_timer_poll(self):
        cohort = self.enroll()
        entry = self.start+forward.DAY+forward.OFFSET
        self.now = entry-14*60
        self.assertEqual(self.tick()['state'],'missed_opportunities')  # Older absent slots are durably closed.
        self.now = entry-12*60  # 23:58 UTC, before the old floor-aligned lookup could see this entry.
        self.packet(f'observe-{entry}',self.observation(cohort,entry))
        self.assertEqual(self.tick()['witnessed_at'],self.now)
        next_entry = entry+forward.alpha.HORIZON
        self.now = next_entry-forward.OFFSET
        self.assertEqual(self.tick()['state'],'awaiting_approved_receipts')
        self.now = next_entry-2*60  # Receipt lands after the old :00 tick and before its :15 tick.
        self.packet(f'observe-{next_entry}',self.observation(cohort,next_entry))
        result = self.tick()
        self.assertEqual(result['state'],'forecast_sealed')
        self.assertEqual(result['witnessed_at'],self.now)
        self.assertEqual(self.tick()['processed'],[])

    def test_abandoned_seal_cannot_be_backdated_after_entry(self):
        cohort = self.enroll()
        entry = self.start+forward.alpha.HORIZON+forward.OFFSET
        self.now = entry-1
        self.packet(f'observe-{entry}',self.observation(cohort,entry))
        original = integrity.Witness._append
        def interrupt(witness, sequence, kind, **payload):
            record = original(witness,sequence,kind,**payload)
            if payload.get('operation') == 'forward_seal':
                raise OSError('killed after durable seal intent')
            return record
        with patch.object(integrity.Witness,'_append',interrupt):
            with self.assertRaisesRegex(OSError,'durable seal intent'):
                self.tick()
        self.now = entry+1
        result = self.tick()
        self.assertEqual(result['missed'],1)
        self.assertEqual(self.tick()['missed'],0)
        with forward._store(read_only=True) as c:
            self.assertFalse(c.execute('SELECT 1 FROM seals WHERE entry=?',(entry,)).fetchone())
            self.assertEqual(c.execute('SELECT reason FROM misses WHERE entry=?',(entry,)).fetchone()[0],
                             'verification_not_completed_before_entry')
        with self.assertRaisesRegex(ValueError,'witnessed prior forecast'):
            self.now = entry+forward.alpha.HORIZON
            forward.settle(self.site,self.signers,self.witness,*self.outcome(cohort,entry,SYMBOLS[0]))
        self.assertTrue(forward._witness(self.site,self.witness).audit())

    def test_daily_limit_is_processing_date_and_counts_cross_boundary_forecasts(self):
        cohort = self.enroll()
        tomorrow = self.start+forward.DAY
        entry = tomorrow+forward.OFFSET
        history = planted(self.start-160*forward.alpha.HORIZON)
        current = {symbol:[.8]*len(batch.FEATURES) for symbol in SYMBOLS}
        with forward._store() as c, c:
            previous_entries = [entry-k*forward.alpha.HORIZON for k in (3,2,1)]
            for old in previous_entries:
                c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)',(old,cohort,None,old-60,encode(dict(screens=[{}]*32))))
            before, stats = batch.calculate(c,self.manifest(self.start,9),entry,current,tomorrow-60,
                                            entry-forward.LEAD,history,lambda requests:{})
            self.assertEqual((len(before),stats['processing_day'],stats['daily_new_before']),(4,self.start,96))
            c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)',(entry,cohort,None,tomorrow-60,encode(stats)))
            self.assertEqual(batch.calculate(c,self.manifest(self.start,9),entry,current,tomorrow-1,
                entry-forward.LEAD,history,lambda requests:{})[1]['daily_new_before'],100)
            after, other = batch.calculate(c,self.manifest(self.start,9),entry,current,tomorrow+30,
                                            entry-forward.LEAD,history,lambda requests:{})
            self.assertEqual((len(after),other['processing_day'],other['daily_new_before']),(32,tomorrow,0))

    def test_clock_rollover_rolls_back_preparation_then_retries_the_new_day(self):
        cohort = self.enroll()
        midnight = self.start+forward.DAY
        entry = midnight+forward.OFFSET
        self.now = midnight-1
        self.packet(f'observe-{entry}',self.observation(cohort,entry))
        original = integrity.Witness._append
        def roll(witness, sequence, kind, **payload):
            record = original(witness,sequence,kind,**payload)
            if payload.get('operation') == 'forward_forecast':
                self.now = midnight
            return record
        with patch.object(integrity.Witness,'_append',roll):
            result = self.tick()
        self.assertEqual(result['state'],'retry_pending')
        self.assertIn('date rolled over',result['retry'])
        self.now = midnight+60
        self.assertEqual(self.tick()['state'],'forecast_sealed')
        with forward._store(read_only=True) as c:
            submitted, raw = c.execute('SELECT submitted,body FROM forecasts WHERE entry=?',(entry,)).fetchone()
            self.assertEqual(submitted,self.now)
            self.assertEqual(forward.inputs.parse(raw)['processing_day'],midnight)

    def test_stale_database_and_matching_journal_cannot_replay_freshness(self):
        cohort = self.enroll()
        current = forward._path()
        journal = self.witness.journal/forward.VERSION
        old_db = current.read_bytes()
        old_journal = {path.name:path.read_bytes() for path in journal.glob('*.json')}
        entry = self.start+forward.alpha.HORIZON+forward.OFFSET
        self.now = entry-60
        self.packet(f'observe-{entry}',self.observation(cohort,entry))
        self.assertEqual(self.tick()['state'],'forecast_sealed')
        current_db = current.read_bytes()
        current_journal = {path.name:path.read_bytes() for path in journal.glob('*.json')}
        witness = forward._witness(self.site,self.witness)
        latest = digest(witness.head())
        current.write_bytes(old_db)  # Same inode, real joint rollback of the DB and journal.
        for path in journal.glob('*.json'):
            if path.name not in old_journal:
                path.unlink()
        with self.assertRaisesRegex(ValueError,'older than the independently retained'):
            self.tick()
        for name, raw in current_journal.items():
            if not (journal/name).exists():
                (journal/name).write_bytes(raw)
        replacement = self.root/'restore.sqlite'
        replacement.write_bytes(current_db)
        os.replace(replacement,current)
        with self.assertRaisesRegex(ValueError,'explicit restore admission'):
            self.tick()
        verified = forward.verify_restore(self.site,self.witness,current,latest)
        forged = self.signed('forward-resume-restored',freshness='b'*64,file_identity=verified['file_identity'])
        with self.assertRaisesRegex(ValueError,'restore approval differs'):
            forward.resume_restored(self.site,self.signers,self.witness,*forged)
        admission = self.signed('forward-resume-restored',freshness=verified['freshness'],file_identity=verified['file_identity'])
        self.assertEqual(forward.resume_restored(self.site,self.signers,self.witness,*admission)['state'],
                         'forward_restore_admitted')
        self.assertEqual(self.tick()['state'],'awaiting_approved_receipts')
        with self.assertRaisesRegex(ValueError,'restore approval differs'):
            forward.resume_restored(self.site,self.signers,self.witness,*admission)

    def test_restore_requires_complete_authenticated_checkpoint_prefix(self):
        cohort = self.enroll()
        entry = self.start+forward.alpha.HORIZON+forward.OFFSET
        self.now = entry-60
        self.packet(f'observe-{entry}',self.observation(cohort,entry))
        self.assertEqual(self.tick()['state'],'forecast_sealed')
        current = forward._path()
        witness = forward._witness(self.site,self.witness)
        latest = digest(witness.head())
        replacement = self.root/'restore-prefix.sqlite'
        replacement.write_bytes(current.read_bytes())
        os.replace(replacement,current)
        verified = forward.verify_restore(self.site,self.witness,current,latest)
        approval = self.signed('forward-resume-restored',freshness=verified['freshness'],
                               file_identity=verified['file_identity'])
        anchor = witness.path.read_bytes()
        missing = witness._path(1,'intent')
        original = missing.read_bytes()
        missing.unlink()
        with self.assertRaisesRegex(ValueError,'checkpoint history is incomplete'):
            forward.verify_restore(self.site,self.witness,current,latest)
        with self.assertRaisesRegex(ValueError,'checkpoint history is incomplete'):
            forward.resume_restored(self.site,self.signers,self.witness,*approval)
        self.assertEqual(witness.path.read_bytes(),anchor)
        with self.assertRaisesRegex(ValueError,'explicit restore admission'):
            self.tick()
        missing.write_bytes(original.replace(b'"mac":"',b'"mac":"0',1))
        with self.assertRaisesRegex(ValueError,'checkpoint authentication failed'):
            forward.resume_restored(self.site,self.signers,self.witness,*approval)
        self.assertEqual(witness.path.read_bytes(),anchor)
        missing.write_bytes(original)
        self.now += 1
        self.assertEqual(forward.resume_restored(self.site,self.signers,self.witness,*approval)['state'],
                         'forward_restore_admitted')
        self.assertEqual(self.tick()['state'],'awaiting_approved_receipts')
        self.assertEqual(witness.audit(),latest)

    def test_malformed_atomic_pairs_do_not_block_the_same_or_next_outcome(self):
        cohort = self.enroll()
        entry = self.start+forward.alpha.HORIZON+forward.OFFSET
        self.now = entry-60
        self.packet(f'observe-{entry}',self.observation(cohort,entry))
        self.assertEqual(self.tick()['state'],'forecast_sealed')
        self.now = entry+forward.alpha.HORIZON
        fixture = self.root/'forward-inbox'
        malformed = b'{"document":"e30="}\n'
        name = fixture/f'outcome-{entry}-{SYMBOLS[0]}.{sha256(malformed).hexdigest()}.receipt'
        name.write_bytes(malformed)
        linked = fixture/f'outcome-{entry}-{SYMBOLS[0]}.{("0"*64)}.receipt'
        linked.symlink_to(self.rights)
        wrong_doc, wrong_sig = self.outcome(cohort,entry,SYMBOLS[0])
        self.packet(f'outcome-{entry}-{SYMBOLS[0]}',(dict(wrong_doc,receipt='f'*64),wrong_sig))
        second = self.packet(f'outcome-{entry}-{SYMBOLS[1]}',self.outcome(cohort,entry,SYMBOLS[1]))
        self.assertEqual(receipts.read(second)[0]['symbol'],SYMBOLS[1])
        result = self.tick()
        self.assertEqual(len(result['quarantined']),3)
        self.assertEqual([(r['symbol'],r['state']) for r in result['processed']],[(SYMBOLS[1],'settled')])
        self.assertFalse(name.exists())
        self.assertTrue((self.root/'forward-quarantine'/name.name).exists())
        # A valid retransmission for the rejected symbol has a different content identity.
        self.packet(f'outcome-{entry}-{SYMBOLS[0]}',self.outcome(cohort,entry,SYMBOLS[0]))
        self.assertEqual(self.tick()['symbol'],SYMBOLS[0])
        self.assertEqual(self.tick()['processed'],[])
        with forward._store(read_only=True) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM outcomes').fetchone()[0],2)
