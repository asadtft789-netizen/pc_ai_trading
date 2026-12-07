"""Reproducible integrity counterexamples, held production and owner-only fixtures."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import history_archive as archive
import history_archive_campaign as legacy
import history_alpha as prospective
import history_discovery as engine
import history_discovery_inputs as inputs
import history_discovery_search as search
import history_owner_baselines as baselines
import history_owner_integrity as integrity
import history_owner_recovery as recovery
import history_owner_research as owner
import history_sandbox as sandbox
from history_features import DAY, np
from history_inputs import digest, encode
import test_history_archive as archive_fixtures

REGISTRY_ID = 'a' * 64
START, GRANT, TERMS = archive_fixtures.START, archive_fixtures.GRANT, archive_fixtures.TERMS
REPO = Path(__file__).resolve().parent


def owner_store(path):
    with engine.store(path, create=True) as connection:
        integrity.install(connection, REGISTRY_ID)


class WitnessCases(unittest.TestCase):
    def test_database_replace_and_conflicting_inserts_are_rejected_without_recursive_triggers(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'canonical.sqlite'
            owner_store(path)
            with sqlite3.connect(path) as c:
                c.execute('PRAGMA recursive_triggers=OFF')
                c.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?)', ('data', 1, 2, '{}', 1, 1))
                c.execute('INSERT INTO imports VALUES(?,?)', ('data', '{}'))
                c.execute('INSERT INTO campaigns VALUES(?,?,?,?,?)', ('campaign', 'data', 10000, 2, 'code'))
                c.execute('INSERT INTO batches VALUES(?,?)', ('campaign', 1))
                c.execute('INSERT INTO hypotheses VALUES(?,?,?,?,?,?,?)', ('h1','campaign',1,1,'[]','seed',None))
                c.execute('INSERT INTO hypotheses VALUES(?,?,?,?,?,?,?)', ('h2','campaign',1,2,'[1]','seed',None))
                c.execute('INSERT INTO screens VALUES(?,?,?,?,?,?,?)', ('h1','campaign','mask',None,'weak',0,'{}'))
                for statement, params in (
                    ('INSERT OR REPLACE INTO datasets VALUES(?,?,?,?,?,?)', ('data', 1, 2, '{"changed":true}', 1, 1)),
                    ('INSERT OR REPLACE INTO campaigns VALUES(?,?,?,?,?)', ('alt', 'data', 1, 2, 'code')),
                    ('INSERT OR REPLACE INTO hypotheses VALUES(?,?,?,?,?,?,?)', ('alt','campaign',1,1,'[2]','seed',None)),
                    ('INSERT OR REPLACE INTO hypotheses VALUES(?,?,?,?,?,?,?)', ('alt','campaign',1,3,'[1]','seed',None)),
                    ('INSERT OR REPLACE INTO screens VALUES(?,?,?,?,?,?,?)', ('h2','campaign','mask',None,'weak',0,'{}')),
                    ('INSERT OR IGNORE INTO datasets VALUES(?,?,?,?,?,?)', ('data',1,2,'{"conflict":true}',1,1)),
                    ('INSERT INTO datasets VALUES(?,?,?,?,?,?)', (None,1,2,'{}',1,1)),
                ):
                    with self.subTest(statement=statement, params=params), self.assertRaisesRegex(sqlite3.IntegrityError, 'immutable'):
                        c.execute(statement, params)
                self.assertEqual(c.execute("SELECT review FROM datasets WHERE id='data'").fetchone(), ('{}',))

    def test_external_head_rejects_old_restore_tampering_and_unresolved_intent(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path, old, archive_dir = root/'state.sqlite', root/'old.sqlite', root/'witness'
            archive_dir.mkdir()
            owner_store(path)
            witness = integrity.Witness(archive_dir, REGISTRY_ID, b'x'*32)
            with engine.store(path) as c, sqlite3.connect(old) as copy:
                genesis = witness.genesis(integrity.projection(c, check=True))
                c.backup(copy)
                def append():
                    with c:
                        c.execute('INSERT INTO legacy_recovery VALUES(?,?,?)', ('new', '{}', '{}'))
                witness.change(c, 'exposure', 'new', append)
            with engine.store(old, read_only=True) as backup:
                with self.assertRaisesRegex(integrity.Hold, 'externally retained'):
                    witness.verify(integrity.projection(backup))
            latest = witness.head()
            self.assertNotEqual(digest(latest), digest(genesis))
            with engine.store(path) as c:
                with self.assertRaises(OSError):
                    witness.change(c, 'interrupted', 'tx', lambda: (_ for _ in ()).throw(OSError('fixture crash')))
            with self.assertRaisesRegex(integrity.Hold, 'unresolved'):
                witness.head()
            record = archive_dir/'000000000001.head.json'
            original = record.read_bytes()
            record.write_bytes(original.replace(b'"state":', b'"altered":'))
            with self.assertRaisesRegex(integrity.Hold, 'authentication'):
                # Remove only the synthetic interrupted intent so the tamper is the next condition checked.
                (archive_dir/'000000000002.intent.json').unlink()
                witness.head()


class RecoveryAndBaselineCases(unittest.TestCase):
    def test_recovered_report_blocks_binance_without_claiming_clearance(self):
        inventory = recovery.recover([])
        self.assertEqual(inventory['coverage'], 'unknown')
        self.assertEqual(inventory['instruments'], [])
        self.assertEqual(inventory['holdout_report']['evaluations'], 100)
        self.assertEqual(inventory['holdout_report']['instruments'], 18)
        self.assertEqual(len(inventory['exposures']), 28)
        rejected = owner.screen_calendar('2024-01-01', [], None)
        self.assertEqual(rejected['state'], 'REJECTED')
        self.assertIn(dict(instrument='BTC_USD', start='2024-06-11', stop_exclusive='2026-11-07',
                           role='reported_holdout', source=recovery.REPORT_SHA256), rejected['conflicts'])
        self.assertIn('INDEX_VIX', {row.get('instrument') for row in owner.screen_calendar('2023-01-01', [], None)['conflicts']})
        rejected_inventory = owner.screen_calendar('2018-07-01', [], None)
        self.assertEqual((rejected_inventory['state'], rejected_inventory['authority']), ('REJECTED', 'none'))
        self.assertIn('recovered_original_inventory_overlap', {row['role'] for row in rejected_inventory['conflicts']})

    def test_report_end_day_and_half_open_calendar_boundaries(self):
        start = archive._day('2019-07-01')
        recovery.reject_report_overlap(start - DAY, start)
        with self.assertRaisesRegex(integrity.Hold, 'INDEX_VIX'):
            recovery.reject_report_overlap(start, start + DAY)
        end = archive._day('2026-11-15')
        with self.assertRaisesRegex(integrity.Hold, 'SOL_USD'):
            recovery.reject_report_overlap(end, end + DAY)
        recovery.reject_report_overlap(end + DAY, end + 2 * DAY)

    def test_new_canonical_exposure_rejects_a_previously_screened_calendar(self):
        with TemporaryDirectory() as temp:
            registry, prospective = Path(temp)/'owner.sqlite', Path(temp)/'prospective.sqlite'
            owner_store(registry)
            plan = archive.proposed(START, prospective, [], 'fixture-owner', 'written_data_grant', 'a'*64, 'b'*64)
            site = dict(prospective_registry=str(prospective), owner='fixture-owner')
            with engine.store(registry) as connection, connection:
                owner._plan(site, plan, connection)
                connection.execute('INSERT INTO exposures VALUES(?,?,?,?,?)',
                                   ('equity/*', plan['stop'], plan['stop']+DAY, 'protected', 'outside_fixture'))
                owner._plan(site, plan, connection)
                connection.execute('INSERT INTO exposures VALUES(?,?,?,?,?)',
                                   ('equity/*', plan['start'], plan['start']+DAY, 'protected', 'inside_fixture'))
                with self.assertRaisesRegex(integrity.Hold, 'canonical original research exposure'):
                    owner._plan(site, plan, connection)

    def test_attachment_verification_checks_bytes_and_projection(self):
        with TemporaryDirectory() as temp:
            report = Path(temp) / 'report.csv'
            raw = b'instrument,test_start,test_end,excluded_metric\nBTC_USD,2024-06-11,2026-11-06,0.1\n'
            report.write_bytes(raw)
            with patch.object(recovery, 'REPORT_SHA256', sha256(raw).hexdigest()):
                with self.assertRaisesRegex(integrity.Hold, 'retained exposure ranges'):
                    recovery.recover([], holdout_report=report)
                with patch.object(recovery, 'REPORT_RANGES', (('BTC_USD', '2024-06-11', '2026-11-06', 1),)):
                    self.assertEqual(recovery.recover([], holdout_report=report), recovery.recover([]))
                    report.write_bytes(raw.replace(b'0.1', b'0.2'))
                    with self.assertRaisesRegex(integrity.Hold, 'pinned SHA-256'):
                        recovery.recover([], holdout_report=report)

    def test_legacy_source_recovers_scope_days_without_inventing_the_original_44(self):
        with TemporaryDirectory() as temp:
            database = Path(temp)/'legacy.sqlite'
            with sqlite3.connect(database) as c:
                c.execute('CREATE TABLE experiment_records(kind,id,body,sha256)')
                for kind, identity, body in (
                    ('dataset', 'd', dict(scope='equity', provenance=dict(universe=['TSLA', 'SPY']),
                                          sessions=['2024-01-01', '2024-01-02'], reserve=['2024-01-02'])),
                    ('partition', 'equity/2024-01-02', dict(role='reserved')),
                    ('consumption', 'equity/2024-01-02', dict(dataset='d')),
                ):
                    c.execute('INSERT INTO experiment_records VALUES(?,?,?,?)',
                              (kind, identity, encode(body), digest([kind, identity, body])))
            record = recovery.recover([database])
            self.assertEqual(record['coverage'], 'unknown')
            self.assertEqual(record['instruments'], ['SPY', 'TSLA'])
            self.assertEqual(record['consumed'][0]['day'], '2024-01-02')
            self.assertTrue(any(row[0]=='equity/*' and row[3]=='consumed_holdout' for row in record['exposures']))
            self.assertTrue(any('2 of the original 44' in value for value in record['unknown']))

    def test_appreciating_tape_fails_predictive_and_exposure_matched_controls(self):
        with sqlite3.connect(':memory:') as c:
            c.execute('CREATE TABLE observations(dataset,phase,decision,symbol,entry,settled,actual,path,bar_receipt,book_receipt)')
            start, stop = START, START + 196 * DAY
            dates, symbols, labels, features = [], [], [], []
            for slot in range(196*6):
                clock = start + slot * 4 * 3600 + 1
                entry = clock + 300
                actual = 170 + (slot % 9) * 3
                for symbol in ('BTCUSDT','ETHUSDT'):
                    vector = [None]*len(inputs.FEATURES)
                    vector[0] = 1
                    dates.append(clock)
                    symbols.append(symbol)
                    labels.append(actual)
                    features.append(vector)
                    c.execute('INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?)',
                              ('d','assessment',clock,symbol,entry,entry+300,actual,
                               encode([[entry,100,100+actual/100]]),'receipt',None))
            observed = search.Panel(np.asarray(dates), tuple(symbols), np.asarray(labels), np.asarray(features,dtype=float))
            # A constant training return is identical for the conditional and unconditional models.
            training = search.Panel(observed.clocks[:300], observed.symbols[:300], np.full(300, 182.),
                                    observed.features[:300])
            result, predictions, receipts = baselines.assess(c, 'd', [('momentum','high',60)], training, observed,
                 {'momentum': {60: 0}}, (start, stop), 5)
            self.assertTrue(result['cash_gate']['passed'])
            self.assertTrue(result['beats_zero'])
            self.assertEqual(result['status'], 'rejected')
            self.assertEqual(result['primary']['matched_spot_basket']['adjusted_p'], 1)
            self.assertEqual(result['primary']['training_only_unconditional']['adjusted_p'], 1)
            self.assertEqual(result['comparison_family'], 20)
            self.assertEqual(len(predictions), len(receipts))

    def test_learning_snapshot_uses_only_prior_fit_and_screen(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/'registry.sqlite'
            owner_store(path)
            with engine.store(path) as c, c:
                c.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?)', ('d', 10, 30, '{}', 1, 1))
                c.execute('INSERT INTO imports VALUES(?,?)', ('d','{}'))
                c.execute('INSERT INTO campaigns VALUES(?,?,?,?,?)', ('old','d',3,1,'code'))
                body = dict(scope='fit_and_screen_only', mechanisms={'volume': {'predictive_support': 16},
                                                                      'volatility': {'risk_deterioration': 17}})
                c.execute('INSERT INTO learning VALUES(?,?,?)', ('old', 30, encode(body)))
                prior = owner._learning_for(c, 30)
                self.assertEqual(prior['priority'][0], 'volume')
                self.assertEqual(prior['priority'][-1], 'volatility')
                self.assertEqual(owner._learning_for(c, 29)['prior_campaigns'], [])
                proposals = legacy._plans(set(), [], [], 2, prior['priority'])
                self.assertTrue(all(inputs.MECHANISMS[spec[0][0]] == 'volume' for spec, _, _ in proposals))


class AuthenticatedOwnerCases(unittest.TestCase):
    def test_owner_signatures_both_gates_canonical_replay_and_exploratory_run(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            registry, lab = root/'alpha-owner-v242.sqlite', root/'lab.sqlite'
            prospective_db, witness_dir = root/'prospective.sqlite', root/'external'
            retained_dir = root/'independently-retained'
            witness_dir.mkdir()
            retained_dir.mkdir()
            with prospective.store(prospective_db, create=True):
                pass
            with sandbox.storage(lab, write=True, create=True) as c, c:
                sandbox.diagnosis.record(c)
            key = root/'owner-fixture-key'
            subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)], check=True, capture_output=True)
            signers = b'fixture-owner ' + key.with_suffix('.pub').read_bytes()
            info = prospective_db.stat()
            site = dict(registry_id=REGISTRY_ID, owner='fixture-owner', prospective_registry=str(prospective_db),
                        prospective_identity=[info.st_dev, info.st_ino])
            witness = integrity.Witness(witness_dir, REGISTRY_ID, b'w'*32, retained=retained_dir)
            plan = archive.proposed(START, prospective_db, [], 'fixture-owner', 'written_data_grant',
                                    sha256(GRANT).hexdigest(), sha256(TERMS).hexdigest())
            (root/'grant').write_bytes(GRANT)

            def auth(purpose, **fields):
                return dict(fields, profile=integrity.PROFILE, purpose=purpose, registry_id=REGISTRY_ID,
                            owner='fixture-owner', decision='authorize')

            def sign(document, purpose):
                message = root/'message'
                message.write_text(encode(document)+'\n', encoding='ascii')
                signature = message.with_suffix('.sig')
                signature.unlink(missing_ok=True)
                subprocess.run(['ssh-keygen','-Y','sign','-f',str(key),'-n',owner.NAMESPACE+'-'+purpose,str(message)],
                               check=True,capture_output=True)
                return signature.read_bytes()

            doc = auth('acquire', plan=plan)
            sig = sign(doc,'acquire')
            direct_download = archive.download_authorized
            with patch.multiple(owner, STATE=root, REGISTRY=registry, LAB=lab), patch(
                    'history_archive.download_authorized') as transfer:
                owner.provision(site, witness)
                with patch.object(owner, '_site', return_value=(site, signers, witness)), patch(
                        'history_archive.request.build_opener') as provider:
                    with self.assertRaisesRegex(integrity.Hold, 'canonical exposure reservation'):
                        direct_download(plan, root/'grant', root/'source')
                    with self.assertRaisesRegex(integrity.Hold, 'audit.*unknown'):
                        direct_download(plan, root/'grant', root/'source', acquisition='c'*64)
                    with patch.object(owner, '_open_release'):
                        with self.assertRaisesRegex(integrity.Hold, 'not reserved'):
                            direct_download(plan, root/'grant', root/'source', acquisition='c'*64)
                    provider.assert_not_called()
                rejected = auth('acquire', plan=archive.proposed(archive._day('2024-01-01'), prospective_db, [], 'fixture-owner',
                    'written_data_grant', sha256(GRANT).hexdigest(), sha256(TERMS).hexdigest()))
                with self.assertRaisesRegex(integrity.Hold, 'holdouts for .*BTC_USD'):
                    owner.acquire(site, signers, witness, rejected, sign(rejected, 'acquire'), root/'grant')
                with self.assertRaisesRegex(integrity.Hold, 'audit.*unknown'):
                    owner.acquire(site, signers, witness, doc, sig, root/'grant')
                transfer.assert_not_called()
                sources = [REPO/'example-hourly.sqlite']
                inventory = recovery.recover(sources)
                exposure = auth('record-exposure', inventory=digest(inventory))
                exposure_sig = sign(exposure, 'record-exposure')
                self.assertEqual(owner._record_recovery(site, signers, witness, exposure, exposure_sig, sources)['coverage'],
                                 'unknown')
                sequence = witness.head()['sequence']
                owner._record_recovery(site, signers, witness, exposure, exposure_sig, sources)
                self.assertEqual(witness.head()['sequence'], sequence)
            # Synthetic-only exercise of both cryptographic approvals, not a live release bypass.
            vendor = root/'synthetic-source'
            fixture = archive_fixtures.HistoricalArchiveTests()
            fixture.plan = plan
            fixture.fixture(vendor)
            with patch.multiple(owner, STATE=root, REGISTRY=registry, LAB=lab), patch(
                    'history_owner_research._open_release'), patch(
                    'history_archive.download_authorized',
                    side_effect=lambda plan, rights, destination, **kwargs: shutil.copytree(vendor, destination)) as transfer:
                with self.assertRaisesRegex(ValueError, 'signature'):
                    owner.acquire(site, signers, witness, doc, b'forged', root/'grant')
                transfer.assert_not_called()
                acquired = owner.acquire(site, signers, witness, doc, sig, root/'grant')['acquisition']
                owner.acquire(site, signers, witness, doc, sig, root/'grant')
                self.assertEqual(transfer.call_count, 1)
                with patch.object(owner, '_site', return_value=(site, signers, witness)), patch(
                        'history_archive.request.build_opener') as provider:
                    with self.assertRaisesRegex(integrity.Hold, 'canonical acquisition and custody'):
                        direct_download(plan, root/'grant', root/'alternate', acquisition=acquired)
                    with owner.download_admission(plan, owner._custody(acquired)/'source', acquired) as binding:
                        self.assertEqual(binding, tuple(site['prospective_identity']))
                    provider.assert_not_called()
                with self.assertRaisesRegex(integrity.Hold, 'overlaps'):
                    modified = auth('acquire', plan=dict(plan, rights_basis='personal_noncommercial_nonproduction'))
                    owner.acquire(site, signers, witness, modified, sign(modified,'acquire'), root/'grant')
                owner._normalize(site, signers, witness, acquired)
                review = archive.read(root/'owner-custody'/acquired/'normalized'/'review.json')
                authorization = auth('register', acquisition=acquired, review=review, budget=31, family=2)
                with self.assertRaisesRegex(ValueError, 'signature'):
                    owner._receipt(site, signers, witness, authorization, sig)
                receipt = sign(authorization,'register')
                result = owner._receipt(site, signers, witness, authorization, receipt)
                campaign = result['campaign']
                self.assertEqual(owner._receipt(site, signers, witness, authorization, receipt)['state'], 'already_registered')
                replacement = root/'replacement.sqlite'
                shutil.copyfile(prospective_db, replacement)
                prospective_db.rename(root/'original-prospective.sqlite')
                replacement.rename(prospective_db)
                with self.assertRaisesRegex(ValueError, 'file identity changed'):
                    owner.work(site, signers, witness)
                (root/'original-prospective.sqlite').replace(prospective_db)
                append = witness._append

                def fail_after_screen_commit(seq, kind, **payload):
                    if kind == 'head' and witness._record(seq, 'intent')['operation'] == 'campaign_screen_commit':
                        raise OSError('screen checkpoint link interrupted')
                    return append(seq, kind, **payload)

                with patch.object(witness, '_append', side_effect=fail_after_screen_commit):
                    with self.assertRaisesRegex(OSError, 'screen checkpoint link interrupted'):
                        owner.work(site, signers, witness)
                with engine.store(registry, read_only=True) as c:
                    first_screen, = c.execute('SELECT count(*) FROM screens WHERE campaign=?', (campaign,)).fetchone()
                    self.assertGreater(first_screen, 0)
                for _ in range(6):
                    if owner.work(site, signers, witness)['state'] == 'assessment_slate_frozen':
                        break
                else:
                    self.fail('synthetic campaign did not freeze its assessment')
                with patch('history_owner_baselines.assess', side_effect=OSError('synthetic worker interruption')):
                    with self.assertRaisesRegex(OSError, 'worker interruption'):
                        owner.work(site, signers, witness)
                with engine.store(registry, read_only=True) as c:
                    self.assertEqual(c.execute('SELECT count(*) FROM assessment_attempts').fetchone()[0], 1)
                    self.assertEqual(c.execute('SELECT count(*) FROM experiments').fetchone()[0], 0)
                    self.assertEqual(c.execute('SELECT count(*) FROM comparisons').fetchone()[0], 0)
                for _ in range(8):
                    if owner.work(site, signers, witness)['state'] == 'idle':
                        break
                with engine.store(registry, read_only=True) as c:
                    self.assertEqual(c.execute('SELECT count(*) FROM campaigns').fetchone()[0], 1)
                    self.assertEqual(c.execute('SELECT count(*) FROM acquisitions').fetchone()[0], 1)
                    self.assertEqual(c.execute('SELECT count(*) FROM learning').fetchone()[0], 1)
                    self.assertEqual(c.execute('SELECT count(*) FROM screen_attempts WHERE batch=1').fetchone()[0], 1)
                    self.assertEqual(dict(c.execute('SELECT role,count(*) FROM exposures GROUP BY role')), {
                        'authorized_acquisition_spent': 2, 'development_fit': 2, 'development_screen': 2,
                        'development_assessment_reserved': 2, 'development_assessment_consumed': 2,
                        'reported_holdout': 28})
                    self.assertGreater(c.execute('SELECT count(*) FROM comparisons').fetchone()[0], 0)
                    self.assertGreater(c.execute("SELECT count(*) FROM comparisons WHERE json_type(body,'$.risk_replay') IS NOT NULL").fetchone()[0], 0)
                    self.assertGreaterEqual(c.execute('SELECT max(attempt) FROM assessment_attempts').fetchone()[0], 2)
                    learning = json.loads(c.execute('SELECT body FROM learning').fetchone()[0])
                    self.assertEqual(learning['scope'], 'fit_and_screen_only')
                    self.assertIn('screen_risk', learning)
                    result = json.loads(c.execute('SELECT authorization FROM receipts').fetchone()[0])
                    self.assertEqual(result['approval'], 'owner_authorized')
                    self.assertEqual(result['document']['registry_id'], REGISTRY_ID)
                self.assertEqual(owner.report(site, witness, campaign)['comparison_family'], 8)
                candidate = root/'restore.sqlite'
                with engine.store(registry, read_only=True) as original, sqlite3.connect(candidate) as backup:
                    original.backup(backup)
                head = digest(witness.head())
                self.assertEqual(owner.verify_restore(site, witness, candidate, head)['state'], 'verified_research_snapshot')
                with self.assertRaisesRegex(integrity.Hold, 'independently retained'):
                    owner.verify_restore(site, witness, candidate, '0'*64)

    def test_shipped_legacy_interfaces_hold(self):
        for command in ([sys.executable,'history_archive.py','acquire','plan','signature','rights','destination'],
                        [sys.executable,'history_archive_campaign.py','start','candidate.sqlite','dataset'],
                        [sys.executable,'history_discovery.py','register','candidate.sqlite','review','digest'],
                        [sys.executable,'history_discovery.py','tick','candidate.sqlite','lab.sqlite']):
            response = subprocess.run(command,cwd=REPO,capture_output=True,text=True)
            self.assertEqual(response.returncode, 2)
            self.assertIn('HOLD', response.stderr)
