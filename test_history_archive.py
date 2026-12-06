"""Development archive workflow with synthetic bars and real detached test signatures."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
import zipfile

import history_alpha as prospective
import history_archive as archive
import history_archive_campaign as historical
import history_discovery as engine
import history_discovery_inputs as inputs
from history_inputs import SPAN, digest, encode

START = archive._day('2018-07-01')
TERMS = b'synthetic fixture terms'
GRANT = b'synthetic fixture rights decision'


class HistoricalArchiveTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.validation = self.root / 'validation.sqlite'
        with prospective.store(self.validation, create=True):
            pass
        self.plan = archive.proposed(START, self.validation, [], 'test-legal', 'written_data_grant',
                                     sha256(GRANT).hexdigest(), sha256(TERMS).hexdigest())
        self.registry = self.root / historical.DB_NAME
        self.key = self.root / 'test-review-key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.key)], check=True,
                       capture_output=True)
        allowed = b'test-legal,test-review ' + self.key.with_suffix('.pub').read_bytes()
        mock = patch('history_archive.allowed_signers', return_value=allowed)
        mock.start()
        self.addCleanup(mock.stop)

    def sign(self, body, namespace):
        path = self.root / 'statement'
        path.write_text(encode(body) + '\n', encoding='ascii')
        sig = path.with_suffix('.sig')
        if sig.exists():
            sig.unlink()
        subprocess.run(['ssh-keygen', '-Y', 'sign', '-f', str(self.key), '-n', namespace, str(path)],
                       check=True, capture_output=True)
        return sig.read_bytes()

    def fixture(self, directory):
        directory.mkdir()
        (directory / 'TERMS_AND_CONDITIONS.md').write_bytes(TERMS)
        rng = prospective.np.random.default_rng(7485)
        count = (self.plan['stop'] - START) // prospective.HORIZON
        signals = {symbol: rng.uniform(-1, 1, count + 1) for symbol in ('BTCUSDT', 'ETHUSDT')}
        last_price = {'BTCUSDT': 100.0, 'ETHUSDT': 120.0}
        missed = inputs.calendar(START)['assessment'][0] + 61 * SPAN
        receipts = []
        for item in archive.objects(self.plan):
            symbol = item['symbol']
            archive_path = directory / item['name']
            with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED) as output:
                with output.open(item['name'].removesuffix('.zip') + '.csv', 'w') as data:
                    for stamp in range(item['start'], item['stop'], SPAN):
                        index = (stamp - START) // prospective.HORIZON
                        tail = 34 <= (stamp - START) % prospective.HORIZON // SPAN < 46
                        prior = last_price[symbol]
                        close = prior * (1 + signals[symbol][index] * .00055)
                        last_price[symbol] = close
                        if symbol == 'BTCUSDT' and stamp == missed:
                            continue
                        volume, trades = (40, 25) if tail else (20, 10)
                        taker = volume * (.50 + .42 * signals[symbol][index + 1] if tail else .50)
                        row = (stamp * 1000, prior, max(prior, close), min(prior, close), close, volume,
                               (stamp + SPAN) * 1000 - 1, 0, trades, taker, 0, 0)
                        data.write((','.join(map(str, row)) + '\n').encode())
            raw = archive_path.read_bytes()
            pin = sha256(raw).hexdigest()
            side = f"{pin}  {item['name']}\n".encode()
            (directory / (item['name'] + '.CHECKSUM')).write_bytes(side)
            receipts.append(dict(item, sha256=pin, checksum_sha256=sha256(side).hexdigest(),
                                 retrieved_at=int(time.time()), bytes=len(raw)))
        (directory / 'catalog.json').write_text(encode(dict(plan_sha256=digest(self.plan), archives=receipts)),
                                                encoding='ascii')

    def test_plan_excludes_2025_protected_windows_and_mismatched_signatures(self):
        signature = self.sign(self.plan, archive.ACQUIRE_NAMESPACE)
        items = list(archive.objects(self.plan))
        self.assertEqual(len(items), 28)
        self.assertEqual(items[-1]['name'], 'ETHUSDT-5m-2019-06-03.zip')
        self.assertEqual(items[-1]['stop'], archive._day('2019-06-04'))
        old = archive.proposed(archive._day('2024-08-01'), self.validation, [], 'test-legal',
                               'written_data_grant', sha256(GRANT).hexdigest(), sha256(TERMS).hexdigest())
        with self.assertRaisesRegex(ValueError, 'overlaps frozen'):
            archive.validate_plan(old)
        with patch('history_archive.request.build_opener') as fetch:
            grant = self.root / 'grant'
            grant.write_bytes(GRANT)
            with self.assertRaisesRegex(ValueError, 'signature'):
                archive.acquire(dict(self.plan, rights_basis='personal_noncommercial_nonproduction'),
                                signature, grant, self.root / 'denied')
            fetch.assert_not_called()
            # This synthetic official V2.4 reservation is separated by the existing 2027 floor.
            with self.assertRaisesRegex(ValueError, '2027'):
                prospective.plan(START, 'fixture-bar', 'fixture-book', 'reserved')
            bad = dict(self.plan, protected_partitions=[dict(start=START, stop=START + archive.DAY, ref='reserved')])
            with self.assertRaisesRegex(ValueError, 'protected'):
                archive.acquire(bad, self.sign(bad, archive.ACQUIRE_NAMESPACE), grant, self.root / 'overlap')
            fetch.assert_not_called()
            with prospective.store(self.validation) as connection, connection:
                connection.execute('INSERT INTO registrations VALUES(?,?,?,?,?)',
                                   ('protected-fixture', START + archive.DAY, START + 2 * archive.DAY, 0, '{}'))
            with self.assertRaisesRegex(ValueError, 'on HOLD without a canonical'):
                archive.acquire(self.plan, signature, grant, self.root / 'reserved')
            fetch.assert_not_called()

    def test_signed_acquisition_and_bar_only_campaign_preserve_gaps_and_provenance(self):
        fixture = self.root / 'publisher'
        self.fixture(fixture)
        source, output = self.root / 'archive', self.root / 'normalized'
        signature = self.sign(self.plan, archive.ACQUIRE_NAMESPACE)
        grant = self.root / 'grant'
        grant.write_bytes(GRANT)

        def fetch(url, timeout):
            content = TERMS if url == archive.TERMS_URL else (fixture / url.rsplit('/', 1)[1]).read_bytes()
            response = BytesIO(content)
            response.status = 200
            return response

        with patch('history_archive.request.build_opener') as opener, patch(
                'history_owner_research.download_admission', side_effect=lambda plan, path, identity:
                inputs.protection(plan, plan['stop'])):
            opener.return_value.open.side_effect = fetch
            archive.download_authorized(self.plan, grant, source, acquisition='a' * 64)
        review = archive.normalize(self.plan, signature, source, output, 'test-review')
        self.assertEqual(review['coverage']['all']['BTCUSDT'], {'expected': 97344, 'present': 97343})
        self.assertEqual(review['coverage']['all']['ETHUSDT'], {'expected': 97344, 'present': 97344})
        self.assertEqual(review['clock'], archive.CLOCK)
        with self.assertRaisesRegex(ValueError, 'signature'):
            historical.register(self.registry, review, signature, signature)
        verified = self.sign(review, archive.REVIEW_NAMESPACE)
        dataset = historical.register(self.registry, review, signature, verified)
        packet = output / 'bars.jsonl'
        tampered = output / 'tampered.jsonl'
        with packet.open('rb') as incoming, tampered.open('wb') as outgoing:
            first = json.loads(incoming.readline())
            first[6] += 1
            outgoing.write((encode(first) + '\n').encode())
            shutil.copyfileobj(incoming, outgoing)
        with self.assertRaisesRegex(ValueError, 'packet bytes'):
            historical.ingest(self.registry, dataset, tampered)
        with engine.store(self.registry, read_only=True) as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM observations').fetchone()[0], 0)
        ingested = historical.ingest(self.registry, dataset, output / 'bars.jsonl')
        self.assertGreater(ingested['assessment'], 2300)
        self.assertEqual(historical.ingest(self.registry, dataset, output / 'bars.jsonl'), ingested)
        campaign = historical.start(self.registry, dataset, 96, 3)
        for _ in range(12):
            if historical.work(self.registry)['state'] == 'idle':
                break
        result = historical.report(self.registry, campaign)
        self.assertEqual(result['scope'], 'historical_development_exploratory')
        self.assertEqual(result['receipt_clock'], 'unavailable')
        self.assertEqual(result['family'], 'spot_bar_only_v1')
        self.assertGreater(result['hypotheses'], 24)
        self.assertGreater(result['predictions'], 0)
        self.assertEqual(result['mechanisms']['liquidity'], {})
        with engine.store(self.registry, read_only=True) as connection:
            self.assertFalse(connection.execute('SELECT 1 FROM observations WHERE book_receipt IS NOT NULL').fetchone())
            missing, path = connection.execute('SELECT actual,path FROM observations WHERE actual IS NULL LIMIT 1').fetchone()
            self.assertIsNone(missing)
            self.assertEqual(path, '[]')
            self.assertTrue(all(row['authority'] == 'none' for row in result['experiments'].values()))
        # Corrupted provider evidence is detected before any normalized packet publishes.
        old = next(archive.objects(self.plan))['name']
        with (source / old).open('ab') as corrupt:
            corrupt.write(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'archive bytes'):
            archive.normalize(self.plan, signature, source, self.root / 'bad-normalization', 'test-review')
        self.assertFalse((self.root / 'bad-normalization').exists())
