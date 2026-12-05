from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from collector_alpaca import AlpacaData, DataKeys
from distributed_research import BINDING, CURSOR, PAGE, admit_next, publish_next_report, tick
from distributed_transfer import checksum, export, name
from experiment_store import DEVELOPMENT_EXPOSURE, OVERLAP_QUARANTINE, append, needed, read, require_unquarantined
from future_authority import Authority, EXPLORATION, OWNER_EXPLORATION, OWNER_MODE, OWNER_PRINCIPAL, PRINCIPAL, VERSION
from future_collector import FutureCollector, next_bar_slot
from future_research import FutureInputs, initialize_empty
from future_transfer import probe_ssh, verified_batch
from market_data_collector import _get, _regular
from paper_store import db, get
from research_report import owner_audit
from review_future_provider import run as review_provider
from sqlite_snapshot import copy_verified
from test_market_data_collector import Fixture, SOURCE
from test_replay_scheduler import ADMITTED


DAY = date(2026, 12, 7)
ADMISSION = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
OPEN = datetime.fromtimestamp(_regular(DAY).opened, timezone.utc)


class FutureResearchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.root / 'authority'
        self.store.mkdir(mode=0o750)
        self.key = self.root / 'test-review-key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.key)], check=True)
        public = self.key.with_suffix('.pub').read_text().split()
        self.signers = self.root / 'signers'
        self.signers.write_text(' '.join([PRINCIPAL, *public[:2]]) + '\n')
        self.pin = checksum(self.signers.read_bytes())
        self.authority = Authority(self.store, self.signers, self.pin, owner=os.geteuid())

    def sign(self, blob, *, key=None, namespace=VERSION):
        record = self.root / 'record'
        record.write_bytes(blob)
        signature = record.with_suffix('.sig')
        signature.unlink(missing_ok=True)
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-f', str(key or self.key), '-n', namespace, str(record)],
                       check=True, capture_output=True)
        return signature.read_bytes()

    def add(self, kind, body, now=ADMISSION):
        blob = self.authority.draft(kind, body, now)
        return self.authority.append(json.loads(blob), self.sign(blob), now)

    def boundary(self, generation='b' * 32):
        self.add('boundary', {'generation': generation, 'source': SOURCE, 'first_session': DAY.isoformat(),
                              'commitments': 'a' * 64, 'decision': 'reviewed_future_non_overlap'})

    def approve(self):
        self.add('development', {'session': DAY.isoformat(), 'opens_at': OPEN.isoformat(), 'review': 'c' * 64})

    def test_historical_and_late_approvals_are_refused_and_no_unsigned_admission(self):
        without = self.authority.load(ADMISSION)
        self.assertFalse(without.eligible())
        self.boundary()
        old = {'session': '2026-12-04', 'opens_at': '2026-12-04T14:30:00+00:00', 'review': 'c' * 64}
        with self.assertRaisesRegex(ValueError, 'historical'):
            self.authority.draft('development', old, ADMISSION)
        body = {'session': DAY.isoformat(), 'opens_at': OPEN.isoformat(), 'review': 'c' * 64}
        proposed = self.authority.draft('development', body, ADMISSION)
        with self.assertRaisesRegex(ValueError, 'signature'):
            self.authority.append(json.loads(proposed), b'not a signature', ADMISSION)
        with self.assertRaisesRegex(ValueError, 'actual market open'):
            self.authority.append(json.loads(proposed), self.sign(proposed), OPEN)
        self.approve()
        copied = self.root / 'replica'
        copied.mkdir()
        mirror = Authority(copied, self.signers, self.pin, owner=os.geteuid())
        first = (self.store / '00000001.json').read_bytes()
        second = (self.store / '00000002.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'predecessor'):
            mirror.mirror_record(second, ADMISSION)
        mirror.mirror_record(first, ADMISSION)
        head = mirror.mirror_record(second, ADMISSION)
        self.assertEqual(mirror.mirror_record(first, ADMISSION), head)
        self.assertEqual(mirror.load(ADMISSION).eligible(), [DAY.isoformat()])
        (self.store / '00000002.json').unlink()  # Disposable test of a truncated source.
        with self.assertRaisesRegex(ValueError, 'truncated'):
            mirror.mirror(self.store, ADMISSION)
        self.assertEqual(mirror.load(ADMISSION).head, head)

    def test_minute_schedule_has_no_cumulative_drift(self):
        first = int(OPEN.timestamp())
        for offset in (15.1, 16, 20, 41, 74.999):
            self.assertEqual(next_bar_slot(first + offset), first + 75)
        self.assertEqual(next_bar_slot(first + 77), first + 135)

    def exploration(self, generation='b' * 32):
        entries = []
        for index in range(3):
            session = DAY + timedelta(days=index)
            opens = datetime.fromtimestamp(_regular(session).opened, timezone.utc)
            entries.append({'session': session.isoformat(), 'opens_at': opens.isoformat()})
        return {'profile': EXPLORATION, 'generation': generation, 'source': SOURCE, 'commitments': 'c' * 64,
                'decision': 'accept_unresolved_historical_commitments', 'cohort': entries}

    def owner_trust(self, *, reuse_reviewer=False):
        key = self.key if reuse_reviewer else self.root / 'test-owner-key'
        if not reuse_reviewer:
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
        owner_signers = self.root / 'owner-signers'
        owner_signers.write_text(' '.join([OWNER_PRINCIPAL, *key.with_suffix('.pub').read_text().split()[:2]]) + '\n')
        self.authority.owner_signers = owner_signers
        self.authority.owner_pin = checksum(owner_signers.read_bytes())
        return key

    def test_exploration_needs_distinct_keys_and_cannot_extend_or_admit_historical(self):
        body = self.exploration()
        bad = dict(body, cohort=body['cohort'] + [body['cohort'][-1]])
        with self.assertRaisesRegex(ValueError, 'at most three'):
            self.authority.draft('exploration', bad, ADMISSION)
        bad['cohort'] = [{'session': '2026-12-04', 'opens_at': '2026-12-04T14:30:00+00:00'}]
        with self.assertRaisesRegex(ValueError, 'strictly future'):
            self.authority.draft('exploration', bad, ADMISSION)
        bad['cohort'] = [{'session': DAY.isoformat(), 'opens_at': (OPEN + timedelta(microseconds=1)).isoformat()}]
        with self.assertRaisesRegex(ValueError, 'does not match the XNYS open'):
            self.authority.draft('exploration', bad, ADMISSION)
        draft = self.authority.draft('exploration', body, ADMISSION)
        signature = self.sign(draft, namespace=EXPLORATION)
        with self.assertRaisesRegex(ValueError, 'signer set'):
            self.authority.append(json.loads(draft), signature, ADMISSION)
        self.owner_trust(reuse_reviewer=True)
        with self.assertRaisesRegex(ValueError, 'distinct authenticated'):
            self.authority.append(json.loads(draft), signature, ADMISSION, owner_signature=signature)
        owner = self.owner_trust()
        changed = self.authority.draft('exploration', dict(body, commitments='d' * 64), ADMISSION)
        with self.assertRaisesRegex(ValueError, 'phoenix-owner'):
            self.authority.append(json.loads(draft), signature, ADMISSION,
                                  owner_signature=self.sign(changed, key=owner, namespace=EXPLORATION))
        both = self.sign(draft, key=owner, namespace=EXPLORATION)
        with self.assertRaisesRegex(ValueError, 'must still be future'):
            self.authority.append(json.loads(draft), signature, OPEN, owner_signature=both)
        self.authority.append(json.loads(draft), signature, ADMISSION, owner_signature=both)
        with self.assertRaisesRegex(ValueError, 'cannot be extended'):
            self.approve()
        self.assertEqual(len(self.authority.load(ADMISSION).eligible()), 3)

    def test_owner_mode_requires_explicit_scope_key_and_namespace(self):
        key = self.owner_trust()
        original = self.authority
        owner = Authority(self.store, self.signers, OWNER_MODE, owner=os.geteuid(),
                          owner_signers=original.owner_signers, owner_pin=original.owner_pin)
        body = self.exploration() | {'profile': OWNER_EXPLORATION, 'ledger': 'd' * 32}
        with self.assertRaisesRegex(ValueError, 'outside the configured'):
            original.draft('owner_exploration', body, ADMISSION)
        with self.assertRaisesRegex(ValueError, 'outside the configured'):
            owner.draft('boundary', {}, ADMISSION)
        with self.assertRaisesRegex(ValueError, 'exactly three'):
            owner.draft('owner_exploration', body | {'cohort': body['cohort'][:2]}, ADMISSION)
        draft = owner.draft('owner_exploration', body, ADMISSION)
        for signer, namespace in ((key, EXPLORATION), (self.key, OWNER_EXPLORATION)):
            with self.assertRaisesRegex(ValueError, 'unauthenticated'):
                owner.append(json.loads(draft), self.sign(draft, key=signer, namespace=namespace), ADMISSION)
        with self.assertRaisesRegex(ValueError, 'must still be future'):
            owner.append(json.loads(draft), self.sign(draft, key=key, namespace=OWNER_EXPLORATION), OPEN)
        owner.append(json.loads(draft), self.sign(draft, key=key, namespace=OWNER_EXPLORATION), ADMISSION)
        with self.assertRaisesRegex(ValueError, 'outside the configured'):
            original.load(ADMISSION)

    def test_owner_daily_verification_terminal_ledger_and_advisory_audit(self):
        key = self.owner_trust()
        owner = Authority(self.store, self.signers, OWNER_MODE, owner=os.geteuid(),
                          owner_signers=self.authority.owner_signers, owner_pin=self.authority.owner_pin)
        private, inbox, spool, reports = [self.root / name for name in ('private', 'identity', 'spool', 'reports')]
        for path in (private, inbox, spool, reports):
            path.mkdir(mode=0o700)
        path = self.root / 'research.sqlite'
        initialize_empty(path)
        with db(path) as c:
            ledger = get(c, 'operational_store_id')
        source = Fixture()
        close = datetime.fromtimestamp(_regular(DAY).cuts[-1], timezone.utc)
        source.at = close + timedelta(minutes=30)
        journal = private / 'collector.sqlite'
        worker = FutureCollector(journal, inbox, AlpacaData(source, 'iex', clock=source.clock))
        missing = int(OPEN.timestamp()) + 60
        source.missing = {(symbol, t) for symbol in ('AAPL', 'MSFT', 'NVDA', 'QQQ', 'SPY', 'TSLA')
                          for t in range(missing, int(close.timestamp()), 60)}
        with worker.open() as (c, _):
            rows, _ = worker.provider.fetch('bars', ('AAPL', 'MSFT', 'NVDA', 'QQQ', 'SPY', 'TSLA'),
                                            lambda receipt: worker._retain(c, receipt), first=OPEN, stop=OPEN + timedelta(minutes=1))
            worker._bars(c, DAY, rows, int(OPEN.timestamp()), int(close.timestamp()),
                         {'session': DAY.isoformat(), 'stage': 'final', 'next': int(close.timestamp())})
        sealed = self.root / 'sealed.sqlite'
        copy_verified(journal, sealed)
        keys = DataKeys('fixture-verifier', 'fixture-secret')
        body = self.exploration(worker.generation) | {'profile': OWNER_EXPLORATION, 'ledger': ledger}
        disposition = self.root / 'disposition.json'
        disposition.write_text(json.dumps({'profile': OWNER_EXPLORATION, 'generation': worker.generation, 'ledger': ledger,
                                           'development': [entry['session'] for entry in body['cohort']],
                                           'collector_key_id_sha256': checksum(b'fixture-collector'),
                                           'verifier_key_id_sha256': checksum(keys.key_id.encode())}))
        draft = owner.draft('owner_exploration', body | {'commitments': checksum(disposition.read_bytes())}, ADMISSION)
        owner.append(json.loads(draft), self.sign(draft, key=key, namespace=OWNER_EXPLORATION), ADMISSION)
        export(journal, spool, worker.generation, 0)
        args = SimpleNamespace(authority=self.store, review_signers=self.signers, review_pin=OWNER_MODE,
                               owner_signers=owner.owner_signers, owner_pin=owner.owner_pin, disposition=disposition,
                               candidate_spool=spool, session=DAY, snapshot=sealed, journal_sha256=checksum(sealed.read_bytes()),
                               credentials=self.root / 'private-key-file', output=self.root / 'verification')
        verifying = Fixture()
        verifying.missing = source.missing.copy()
        real_load = owner.load

        class ReviewClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return source.at

        with patch.object(owner, 'load', side_effect=lambda now=None: real_load(now or source.at)), \
                patch('review_future_provider.Authority', return_value=owner), \
                patch('review_future_provider.credentials', return_value=keys), \
                patch('review_future_provider.AlpacaHTTPS', return_value=verifying), \
                patch('review_future_provider.AlpacaData', side_effect=lambda get, feed: AlpacaData(get, feed, clock=source.clock)), \
                patch('review_future_provider.datetime', ReviewClock):
            with self.assertRaisesRegex(ValueError, 'automated provider review'):
                verified_batch(owner, sealed, args.journal_sha256, spool, 1, source.at)
            with self.assertRaisesRegex(ValueError, 'terminal cursor'):
                verified_batch(owner, sealed, args.journal_sha256, spool, 1, source.at,
                               provider_review={'sha256': 'a' * 64, 'session': DAY.isoformat(), 'terminal': 7})
            inputs = FutureInputs(spool, os.geteuid(), owner)
            other = self.root / 'wrong.sqlite'
            initialize_empty(other)
            with self.assertRaisesRegex(ValueError, 'owner-signed vacant store'):
                inputs.refresh(other)
            inputs.refresh(path)
            self.assertEqual(admit_next(path, inputs, ADMITTED, source.at)['reason'], 'independent_page_pin')
            result = review_provider(args)
            self.assertEqual((result['state'], result['expected_terminal']), ('corroborated', 6))
            coverage = (args.output / 'coverage-to-sign.json').read_bytes()
            record = json.loads(coverage)
            self.assertEqual(record['body']['provider_review']['sha256'], checksum((args.output / 'summary.json').read_bytes()))
            principal = self.sign(coverage, key=key, namespace=OWNER_EXPLORATION)
            owner.append(record, principal, source.at)
            inputs.refresh(path)
            with patch('equity_intake.os.geteuid', return_value=inputs.owner + 1):
                intake = admit_next(path, inputs, ADMITTED, source.at)
            with db(path, True) as c:
                self.assertEqual(json.loads(get(c, CURSOR)), {'sequence': 1, 'through': 6}, intake)
                self.assertFalse(owner_audit(c)['human_independent_validation'])
                self.assertEqual(needed(c, PAGE, '1')['exploration_profile'], OWNER_EXPLORATION)
                with self.assertRaisesRegex(ValueError, 'confirmatory'):
                    append(c, 'campaign', 'forbidden', {})
            quarantine = owner.draft('quarantine', {'session': DAY.isoformat(), 'reason': 'late_discovered_overlap',
                                                    'evidence': 'b' * 64}, source.at)
            owner.append(json.loads(quarantine), self.sign(quarantine, key=key, namespace=OWNER_EXPLORATION), source.at)
            with self.assertRaisesRegex(ValueError, 'quarantined'):
                inputs.refresh(path)
            with db(path) as c:
                self.assertEqual(owner_audit(c)['disposition'], 'quarantined')

    def test_late_overlap_keeps_exposure_and_evidence_then_blocks_the_entire_cohort(self):
        body = self.exploration()
        key = self.owner_trust()
        draft = self.authority.draft('exploration', body, ADMISSION)
        self.authority.append(json.loads(draft), self.sign(draft, namespace=EXPLORATION), ADMISSION,
                              owner_signature=self.sign(draft, key=key, namespace=EXPLORATION))
        path = self.root / 'research.sqlite'
        initialize_empty(path)
        inputs = FutureInputs(self.root, os.geteuid(), self.authority)
        asof = OPEN + timedelta(minutes=5)
        load = self.authority.load
        with patch.object(self.authority, 'load', side_effect=lambda now=None: load(now or asof)):
            inputs.refresh(path)
            with db(path, True) as c:
                total = c.execute('SELECT count(*) FROM experiment_records WHERE kind=?', (DEVELOPMENT_EXPOSURE,)).fetchone()[0]
                self.assertEqual(total, 3)
                self.assertIsNone(read(c, PAGE, '1'))
                with self.assertRaisesRegex(ValueError, 'confirmatory'):
                    append(c, 'campaign', 'attempt', {})
                append(c, 'test_derived_evidence', 'immutable', {'source': DAY.isoformat()})
            overlap = {'session': DAY.isoformat(), 'evidence': 'e' * 64, 'reason': 'late_discovered_overlap'}
            observed = self.add('quarantine', overlap, asof)
            with self.assertRaisesRegex(ValueError, 'quarantined'):
                inputs.refresh(path)
            self.assertFalse(self.authority.load(asof).eligible())
            with self.assertRaisesRegex(ValueError, 'quarantined'):
                tick(path, inputs, ADMITTED, asof)
            with db(path) as c:
                record = needed(c, OVERLAP_QUARANTINE, 'equity/' + DAY.isoformat())
                self.assertEqual(len(record['quarantined_cohort']), 3)
                self.assertEqual(record['evidence'], overlap['evidence'])
                self.assertEqual(needed(c, 'test_derived_evidence', 'immutable')['source'], DAY.isoformat())
                self.assertFalse(needed(c, DEVELOPMENT_EXPOSURE, 'equity/' + DAY.isoformat())['confirmatory'])
                with self.assertRaisesRegex(ValueError, 'quarantined'):
                    require_unquarantined(c)
            (self.store / f'{observed[0]:08d}.json').unlink()
            with self.assertRaisesRegex(ValueError, 'truncated'):
                inputs.refresh(path)

    def test_ssh_probe_distinguishes_forced_refusal_from_sandbox_failure(self):
        config = self.root / 'ssh_config'
        refused = subprocess.CompletedProcess([], 2, '', 'Future transfer blocked: only a numbered future research page can be requested')
        with patch('future_transfer.subprocess.run', return_value=refused) as process:
            self.assertEqual(probe_ssh(config)['state'], 'restricted_ssh_verified')
            command = process.call_args.args[0]
            self.assertEqual(command, ['/usr/bin/ssh', '-F', str(config), 'phoenix-collector-export', 'v223-forbidden-command'])
        with patch('future_transfer.subprocess.run', side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError, 'SSH child'):
                probe_ssh(config)

    def test_real_intake_pipeline_uses_one_signed_batch_and_persistent_receipts(self):
        self.exercise_intake_pipeline(exploratory=False)

    def test_exploratory_intake_retains_authorization_and_labels_the_report(self):
        self.exercise_intake_pipeline(exploratory=True)

    def exercise_intake_pipeline(self, *, exploratory):
        journal, inbox, spool, ledger_dir, reports = [
            self.root / sub for sub in ('journal', 'identity', 'outbox', 'research', 'reports')]
        for path in (journal, ledger_dir, reports):
            path.mkdir(mode=0o700)
        for path in (inbox, spool):
            path.mkdir(mode=0o750)
        fixture = Fixture()
        fixture.at = OPEN + timedelta(seconds=80)
        journal = journal / 'collector.sqlite'
        worker = FutureCollector(journal, inbox, AlpacaData(fixture, 'iex', clock=fixture.clock))
        with worker.open():
            if exploratory:
                owner = self.owner_trust()
                draft = self.authority.draft('exploration', self.exploration(worker.generation), ADMISSION)
                self.authority.append(json.loads(draft), self.sign(draft, namespace=EXPLORATION), ADMISSION,
                                      owner_signature=self.sign(draft, key=owner, namespace=EXPLORATION))
            else:
                self.boundary(worker.generation)
                self.approve()
        load = self.authority.load
        with patch.object(self.authority, 'load', side_effect=lambda now=None: load(now or fixture.at)), \
                patch('future_collector.available_mib', return_value=512):
            with worker.open() as (c, fd):
                first = worker.tick_future(c, fd, self.authority)
                self.assertEqual(first['bars']['state'], 'observed')
                self.assertEqual(_get(c, 'bars')['next_at'], OPEN.timestamp() + 135)
            one = export(journal, spool, worker.generation, 0, allowed_sessions=[DAY.isoformat()])
            self.assertEqual(one['sequence'], 1)
            fixture.at = OPEN + timedelta(seconds=140)
            with worker.open() as (c, fd):
                worker.tick_future(c, fd, self.authority)
            self.assertEqual(export(journal, spool, worker.generation, 0)['sequence'], 2)
            self.assertTrue(all(lane == 'bars' for lane, _ in fixture.requests))

            sealed = self.root / 'detached.sqlite'
            copy_verified(journal, sealed)
            now = fixture.at
            with self.assertRaisesRegex(ValueError, 'independent retained journal pin'):
                verified_batch(self.authority, sealed, 'f' * 64, spool, 64, now)
            record = verified_batch(self.authority, sealed, checksum(sealed.read_bytes()), spool, 64, now)
            self.assertEqual(len(json.loads(record)['body']['pages']), 2)
            path = ledger_dir / 'research.sqlite'
            initialize_empty(path)
            with db(path) as c:
                self.assertIsNone(read(c, BINDING, 'source'))
            inputs = FutureInputs(spool, os.geteuid(), self.authority)
            inputs.refresh(path)
            self.assertEqual(admit_next(path, inputs, ADMITTED, now)['reason'], 'independent_page_pin')

            self.authority.append(json.loads(record), self.sign(record), now)
            inputs.refresh(path)
            restarted = FutureInputs(spool, os.geteuid(), self.authority)
            # CI has one UID; production uses the installed fetch/research pair.
            with patch('equity_intake.os.geteuid', return_value=inputs.owner + 1):
                first = admit_next(path, inputs, ADMITTED, now)
                self.assertEqual(first['state'], 'accepted', first)
                restarted.refresh(path)
                second = admit_next(path, restarted, ADMITTED, now)
                self.assertEqual(second['state'], 'accepted', second)
            with db(path) as c:
                self.assertEqual(json.loads(get(c, CURSOR))['sequence'], 2)
                page = needed(c, PAGE, '2')
                self.assertEqual(page['sha256'], checksum((spool / name(2)).read_bytes()))
                if exploratory:
                    self.assertEqual(page['exploration'], self.authority.load(now).exploration)
            publish_next_report(path, reports, now.date() + timedelta(days=1), ADMITTED)
            report = (reports / (DAY.isoformat() + '.txt')).read_text()
            if exploratory:
                self.assertIn('Permanent development exposure; no holdout or confirmatory eligibility.', report)
                return

            hold_head = self.add('hold', {'session': DAY.isoformat(), 'review': 'd' * 64}, now)
            with self.assertRaisesRegex(ValueError, 'no independently signed development|placed on hold'):
                restarted.refresh(path)
            with worker.open() as (c, fd):
                self.assertEqual(worker.tick_future(c, fd, self.authority)['state'], 'awaiting_independent_development_approval')
                self.assertEqual(tuple(_get(c, 'future_authority_head/v1')), hold_head)
            with db(path) as c:
                self.assertEqual(json.loads(get(c, CURSOR))['sequence'], 2)
                self.assertEqual(tuple(json.loads(get(c, 'future_authority_head/v1'))), hold_head)
            (self.store / f'{hold_head[0]:08d}.json').unlink()  # Disposable, stale replica rehearsal.
            with self.assertRaisesRegex(ValueError, 'truncated'):
                restarted.refresh(path)


if __name__ == '__main__':
    unittest.main()
