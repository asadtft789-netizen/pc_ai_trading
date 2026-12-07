"""Forward intake, paired settlement and calendar fences in disposable registries."""
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import history_alpha as alpha
import history_forward as forward
import history_forward_receipts as receipts
import history_owner_integrity as integrity
import history_owner_research as owner
import history_sandbox as sandbox
from history_features import DAY
from history_inputs import SPAN, SYMBOLS, digest, encode


class ForwardResearchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        self.now = self.start = forward.inputs.EARLIEST
        self.source = 'fixture-capture'
        self.rights = root/'rights.txt'
        self.rights.write_bytes(b'synthetic source grant fixture')
        self.pin = sha256(self.rights.read_bytes()).hexdigest()
        self.calendar = root/'prospective.sqlite'
        with alpha.store(self.calendar, create=True):
            pass
        lab = root/'lab.sqlite'
        with sandbox.storage(lab, write=True, create=True) as c, c:
            sandbox.diagnosis.record(c)
        local, retained = root/'local-witness', root/'retained-witness'
        local.mkdir()
        retained.mkdir()
        (retained/forward.VERSION).mkdir()
        (local/forward.VERSION).mkdir()
        for name in ('forward-inbox','forward-quarantine'):
            (root/name).mkdir(mode=0o700)
        self.witness = integrity.Witness(local, 'a'*64, b'k'*32, retained=retained)
        inode = self.calendar.stat()
        self.site = dict(registry_id='a'*64, owner='capturer', prospective_registry=str(self.calendar),
                         prospective_identity=[inode.st_dev, inode.st_ino])
        self.key = root/'fixture'
        subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(self.key)], check=True)
        self.signers = b'capturer ' + self.key.with_suffix('.pub').read_bytes()
        for target in (patch.multiple(owner, STATE=root, LAB=lab, REGISTRY=root/'historical.sqlite'),
                       patch.object(forward, '_clock', side_effect=lambda: self.now),
                       patch.object(owner, '_controlled', return_value=self.signers)):
            target.start()
            self.addCleanup(target.stop)
        forward.provision(self.site, self.witness)

    def signed(self, purpose, **fields):
        if purpose in ('forward-register','forward-capture','forward-resume-restored'):
            body = dict(profile=owner.PROFILE, registry_id=self.site['registry_id'], owner='capturer',
                        decision='authorize', purpose=purpose, **fields)
            namespace = owner.NAMESPACE+'-'+purpose
        else:
            body = dict(profile=forward.VERSION, registry_id=self.site['registry_id'], purpose=purpose, **fields)
            namespace = forward.VERSION+'-'+purpose
        path = self.root/'request'
        signature = path.with_suffix('.sig')
        signature.unlink(missing_ok=True)
        path.write_text(encode(body)+'\n', encoding='ascii')
        subprocess.run(['ssh-keygen','-Y','sign','-f',str(self.key),'-n',namespace,str(path)],
                       check=True,capture_output=True)
        return body, signature.read_bytes()

    def enroll(self, days=9):
        self.now = self.start-60
        m = self.manifest(self.start, days)
        request = self.signed('forward-register', manifest=m)
        return forward.register(self.site, self.signers, self.witness, *request, self.rights)

    def manifest(self, start, days):
        return forward.manifest(start, days, self.source, self.pin, 'capturer', sha256(self.signers).hexdigest(), 'synthetic')

    def bar(self, stamp, symbol):
        i = (stamp-self.start)//SPAN
        scale = 1 if symbol == SYMBOLS[0] else 2

        def price(index):
            return scale*(100 + .014*index + .000008*index**2)
        opening, close = price(i), price(i+1)
        return [stamp,stamp+SPAN,opening,close,opening,close,40+i%10,24+i%7,20+i%8,0]

    def observation(self, cohort, entry):
        cut = entry-forward.LEAD
        rows = [dict(symbol=symbol, receipt=digest([entry,symbol]), warmup=[
            self.bar(cut-(alpha.WARMUP+1-i)*SPAN, symbol) for i in range(alpha.WARMUP)]) for symbol in SYMBOLS]
        return self.signed('observe', cohort=cohort, source=self.source, entry=entry, observations=rows)

    def outcome(self, cohort, entry, symbol):
        target = [self.bar(entry+i*SPAN, symbol) for i in range(alpha.HORIZON//SPAN)]
        return self.signed('outcome', cohort=cohort, source=self.source, entry=entry, symbol=symbol,
                           receipt=digest(target), target=target)

    def test_cold_start_retains_market_labels_before_screening_support(self):
        cohort = self.enroll()
        first_entry = self.start + alpha.HORIZON + forward.OFFSET
        for tick in range(43):
            entry = first_entry + tick * alpha.HORIZON
            self.now = entry-forward.SPAN
            request = self.observation(cohort, entry)
            if tick == 0:
                snapshot = self.root/'prior.sqlite'
                with forward._store(read_only=True) as c, sqlite3.connect(snapshot) as backup:
                    c.backup(backup)
                self.assertEqual(forward.report(self.site,self.witness)['counts']['outcomes'], 0)
            forecast = forward.predict(self.site, self.signers, self.witness, *request)
            self.assertLess(forecast['witnessed_at'], entry)
            if tick == 0:
                self.assertEqual(forward.predict(self.site,self.signers,self.witness,*request)['state'], 'forecast_already_sealed')
                with self.assertRaisesRegex(ValueError, 'settled horizon'):
                    forward.settle(self.site,self.signers,self.witness,*self.outcome(cohort,entry,SYMBOLS[0]))
            # Deliver the preceding horizon only after its scheduled settlement, with real receipt clocks.
            if tick:
                previous = entry - alpha.HORIZON
                self.now = entry
                for symbol in SYMBOLS:
                    self.assertEqual(forward.settle(self.site,self.signers,self.witness,
                                                     *self.outcome(cohort,previous,symbol))['state'], 'settled')
        report = forward.report(self.site,self.witness)
        self.assertEqual(report['counts']['forecasts'], 43)
        self.assertEqual(report['counts']['outcomes'], 84)
        self.assertEqual(report['counts']['hypotheses'], 0)
        self.assertTrue(any(row['training_rows'] >= 24 for row in report['recent']))
        self.assertEqual(report['outcomes'], {'settled': 84})
        self.assertEqual(report['batch']['result_rows'], 0)  # Market observations are learning before a screen has support.
        self.assertEqual(report['authority'], 'none')
        with self.assertRaisesRegex(ValueError, 'externally retained'):
            forward.verify_restore(self.site,self.witness,snapshot,report['checkpoint'])
        with forward._store() as c:
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("INSERT OR REPLACE INTO seals VALUES(?,?,?)", (first_entry, 0, 'forged'))

    def test_forward_and_independent_calendars_exclude_each_other(self):
        cohort = self.enroll()
        prospect = alpha.plan(self.start,'bars','quotes','test')
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            alpha.register(self.calendar, prospect, digest(prospect), now=self.now)
        with self.assertRaisesRegex(ValueError, 'incomplete alpha manifest'):
            alpha.run(self.calendar, cohort, self.root/'no-packet', 'a'*64, now=self.start+365*DAY)
        other = alpha.plan(self.start+40*DAY, 'bars', 'quotes', 'independently-reserved')
        alpha.register(self.calendar, other, digest(other), now=self.now)
        manifest = self.manifest(other['start'], 1)
        with self.assertRaisesRegex(ValueError, 'protected calendar'):
            forward.register(self.site,self.signers,self.witness,*self.signed('forward-register', manifest=manifest),self.rights)
        with self.assertRaisesRegex(ValueError, 'invalid forward cohort'):
            self.manifest(self.start-20*DAY, 1)

    def test_after_entry_restart_does_not_seal_an_unwitnessed_forecast(self):
        cohort = self.enroll()
        entry = self.start + alpha.HORIZON + forward.OFFSET
        self.now = entry - SPAN
        request = self.observation(cohort,entry)
        original = integrity.Witness._append
        journal = self.witness.journal / forward.VERSION

        def interrupt(witness, sequence, kind, **payload):
            if witness.journal == journal and kind == 'head':
                raise OSError('forecast publication interrupted')
            return original(witness,sequence,kind,**payload)
        with patch.object(integrity.Witness,'_append',interrupt):
            with self.assertRaisesRegex(OSError, 'publication interrupted'):
                forward.predict(self.site,self.signers,self.witness,*request)
        self.now = entry + alpha.HORIZON
        retry = forward.predict(self.site,self.signers,self.witness,*request)
        self.assertEqual(retry['state'], 'unsealed_deadline_missed')
        with self.assertRaisesRegex(ValueError, 'witnessed prior forecast'):
            forward.settle(self.site,self.signers,self.witness,*self.outcome(cohort,entry,SYMBOLS[0]))

    def test_signed_receipts_and_missing_outcome_expiry(self):
        cohort = self.enroll()
        entry = self.start + alpha.HORIZON + forward.OFFSET
        self.now = entry - SPAN
        doc, sig = self.observation(cohort,entry)
        with self.assertRaisesRegex(ValueError, 'signature'):
            forward.predict(self.site,self.signers,self.witness,dict(doc, source='other'),sig)
        inbox = self.root/'forward-inbox'
        receipts.publish(inbox,f'observe-{entry}',(encode(doc)+'\n').encode('ascii'),sig)
        self.assertEqual(forward.tick(self.site,self.signers,self.witness)['state'], 'forecast_sealed')
        self.now = entry + alpha.HORIZON + forward.GRACE + 1
        self.assertEqual(forward.tick(self.site,self.signers,self.witness)['state'], 'unresolved')
        with self.assertRaisesRegex(ValueError, 'conflicting forward settlement'):
            forward.settle(self.site,self.signers,self.witness,*self.outcome(cohort,entry,SYMBOLS[0]))

    def test_lifetime_hypothesis_ceiling_cannot_reset_or_replace(self):
        with forward._store() as c, c:
            c.executemany('INSERT INTO hypotheses VALUES(?,?,?,?)',
                          ((str(n), n, encode([n]), 'fixture') for n in range(1, 10_001)))
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("INSERT INTO hypotheses VALUES('beyond',10001,'[]','fixture')")
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("INSERT OR REPLACE INTO hypotheses VALUES('replace',1,'[]','fixture')")

    def test_risk_replay_only_uses_settled_observations_available_at_decision(self):
        cohort = self.enroll()
        first = self.start + alpha.HORIZON + forward.OFFSET
        current = first + alpha.HORIZON
        key, symbol = 'fixture-risk', SYMBOLS[0]
        with forward._store() as c, c:
            c.execute('INSERT INTO hypotheses VALUES(?,?,?,?)', (key, 1, '[]', 'synthetic shock'))
            c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)', (first, cohort, key, first-SPAN,
                                                                 encode(dict(candidates={key: dict(shadow_symbol=symbol)}))))
            c.execute('INSERT INTO seals VALUES(?,?,?)', (first, first-SPAN, 'fixture'))
            c.execute('INSERT INTO outcomes VALUES(?,?,?,?,?)', (first, symbol, current, -8800.,
                                                                  encode(dict(gross_bps='-8800'))))
            before = forward._batch_positions(c, self.manifest(self.start, 9), {key: symbol}, current, current-SPAN)[key]
            self.assertEqual(before['pre_decision'], 'active')
            self.assertEqual(before['reason'], 'previous_outcome_not_available')
            self.assertFalse(before['adaptive_taken'])
        with forward._store(read_only=True) as c:
            later = current + alpha.HORIZON
            after = forward._batch_positions(c, self.manifest(self.start, 9), {key: symbol}, later, later-SPAN)[key]
            self.assertEqual(after['pre_decision'], 'halted')
            self.assertEqual(after['shadow_count_before_decision'], 1)
            self.assertFalse(after['adaptive_taken'])

    def test_legacy_same_hypothesis_drawdown_cannot_reset_when_batched(self):
        cohort = self.enroll()
        first = self.start + alpha.HORIZON + forward.OFFSET
        current = first + 2*alpha.HORIZON
        key, symbol = 'legacy-shock', SYMBOLS[0]
        with forward._store() as c, c:
            c.execute('INSERT INTO hypotheses VALUES(?,?,?,?)', (key, 1, '[]', 'frozen V1'))
            c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)', (first,cohort,key,first-SPAN,
                                                                 encode(dict(shadow_symbol=symbol))))
            c.execute('INSERT INTO seals VALUES(?,?,?)', (first,first-SPAN,'legacy fixture'))
            c.execute('INSERT INTO outcomes VALUES(?,?,?,?,?)', (first,symbol,first+alpha.HORIZON,-8800.,
                                                                  encode(dict(gross_bps='-8800'))))
            decision = forward._batch_positions(c,self.manifest(self.start,9),{key:symbol},current,current-SPAN)[key]
            self.assertEqual(decision['pre_decision'], 'halted')
            self.assertFalse(decision['adaptive_taken'])
