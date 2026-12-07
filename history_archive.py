"""Review-gated acquisition and normalization of historical bar-only development data."""
import argparse
import csv
from datetime import date, datetime, timedelta, timezone
from hashlib import file_digest, sha256
import io
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib import request
import zipfile

import history_discovery_inputs as development
from history_inputs import SPAN, SYMBOLS, digest, encode

SOURCE = 'binance-vision-spot-5m-v1'
HOST = 'https://data.binance.vision'
TERMS_URL = 'https://raw.githubusercontent.com/binance/binance-public-data/master/TERMS_AND_CONDITIONS.md'
PLAN = 'historical-bar-acquisition-v1'
REVIEW = 'historical-bar-review-v1'
CLOCK = 'exchange_close_proxy_one_completed_bar_delay_v1'
FAMILY = 'spot_bar_only_v1'
TRUST = Path('/etc/phoenix-history-review/allowed_signers')
ACQUIRE_NAMESPACE = 'phoenix-historical-acquire-v1'
REVIEW_NAMESPACE = 'phoenix-historical-ingest-v1'
MAX_ZIP, MAX_CSV, MAX_DOC = 16 << 20, 12 << 20, 64 << 10
DAY = development.DAY
PLAN_FIELDS = {'version', 'source', 'scope', 'start', 'stop', 'validation_registry', 'protected_partitions',
               'rights_reviewer', 'rights_basis', 'rights_evidence_sha256', 'terms_sha256'}
REVIEW_FIELDS = {'version', 'plan', 'receipt_reviewer', 'clock', 'family', 'packet_sha256', 'coverage', 'catalog'}


def _day(value):
    parsed = date.fromisoformat(value)
    if str(parsed) != value:
        raise ValueError('use an ISO UTC date')
    return int(datetime.combine(parsed, datetime.min.time(), timezone.utc).timestamp())


EXCLUDED = ((_day('2025-01-01'), _day('2026-01-01')), (_day('2026-12-14'), _day('2026-12-17')))


def proposed(start, registry, exclusions, reviewer, basis, rights_digest, terms_digest):
    return dict(version=PLAN, source=SOURCE, scope='development_only', start=start,
                stop=development.calendar(start)['assessment'][1], validation_registry=str(registry),
                protected_partitions=exclusions, rights_reviewer=reviewer, rights_basis=basis,
                rights_evidence_sha256=rights_digest, terms_sha256=terms_digest)


def validate_plan(plan, *, now=None):
    from history_owner_recovery import reject_report_overlap

    if (not isinstance(plan, dict) or set(plan) != PLAN_FIELDS or plan['version'] != PLAN
            or plan['source'] != SOURCE or plan['scope'] != 'development_only'
            or plan['rights_basis'] not in ('personal_noncommercial_nonproduction', 'written_data_grant')
            or not development._name(plan['rights_reviewer'])
            or not all(development._pin(plan[key]) for key in ('rights_evidence_sha256', 'terms_sha256'))):
        raise ValueError('expected a reviewed development-only archive plan with a rights basis')
    start, stop = plan['start'], plan['stop']
    if (type(start) is not int or not _day('2018-01-01') <= start < 4_000_000_000 or start % DAY
            or type(stop) is not int or stop != development.calendar(start)['assessment'][1]
            or stop > development.EARLIEST or stop + DAY > (time.time() if now is None else now)):
        raise ValueError('historical development needs a fully settled 338-day UTC window')
    registry = plan['validation_registry']
    if not isinstance(registry, str) or not Path(registry).is_absolute() or Path(registry).resolve() != Path(registry):
        raise ValueError('declare the canonical prospective registry')
    protected = plan['protected_partitions']
    if not isinstance(protected, list) or len(protected) > 256:
        raise ValueError('invalid independently reviewed protected calendar')
    for interval in protected:
        if (not isinstance(interval, dict) or set(interval) != {'start', 'stop', 'ref'}
                or not development._name(interval['ref']) or type(interval['start']) is not int
                or type(interval['stop']) is not int or not 0 <= interval['start'] < interval['stop']):
            raise ValueError('invalid protected interval')
    if any(start < right and stop > left
           for left, right in (*EXCLUDED, *((window['start'], window['stop']) for window in protected))):
        raise ValueError('archive window overlaps frozen or protected data')
    reject_report_overlap(start, stop)


def _bytes(path, limit=MAX_DOC):
    with development._regular(path) as handle:
        payload = handle.read(limit + 1)
    if len(payload) > limit:
        raise ValueError('archive document exceeds its bound')
    return payload


def read(path):
    return development.parse(_bytes(path))


def _save(path, body):
    path.write_text(encode(body) + '\n', encoding='ascii')


def allowed_signers():
    if TRUST.resolve() != TRUST:
        raise ValueError('unsafe historical review authority path')
    for directory in (TRUST.parent, *TRUST.parent.parents):
        mode = directory.lstat()
        if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != 0 or mode.st_mode & 0o022:
            raise ValueError('historical review authority directory is not administrator controlled')
    info = TRUST.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_nlink != 1:
        raise ValueError('unsafe historical review trust file')
    return _bytes(TRUST)


def verify_signature(body, signature, principal, namespace):
    """Accept only an independent SSH signature rooted in the installed allowlist."""
    return verify_with_signers(body, signature, principal, namespace, allowed_signers())


def verify_with_signers(body, signature, principal, namespace, signers):
    if not development._name(principal):
        raise ValueError('unsafe historical review principal')
    with TemporaryDirectory(prefix='phoenix-archive-sign-') as directory:
        allowed, signed = (Path(directory) / file for file in ('allowed', 'review.sig'))
        allowed.write_bytes(signers)
        signed.write_bytes(signature)
        result = subprocess.run(['/usr/bin/ssh-keygen', '-Y', 'verify', '-f', str(allowed), '-I', principal,
                                 '-n', namespace, '-s', str(signed)], input=(encode(body) + '\n').encode(),
                                capture_output=True, timeout=5, check=False)
    if result.returncode:
        raise ValueError('independent historical review signature could not be verified')
    return sha256(signers).hexdigest()


def approve_plan(plan, signature):
    validate_plan(plan)
    return verify_signature(plan, signature, plan['rights_reviewer'], ACQUIRE_NAMESPACE)


def objects(plan):
    """Tile the exact window with whole months and edge days, without extra dates."""
    clock, stop = plan['start'], plan['stop']
    while clock < stop:
        current = datetime.fromtimestamp(clock, timezone.utc).date()
        next_month = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
        monthly_stop = _day(str(next_month))
        if current.day == 1 and monthly_stop <= stop:
            end, cadence, key = monthly_stop, 'monthly', str(current)[:7]
        else:
            end, cadence, key = clock + DAY, 'daily', str(current)
        for symbol in SYMBOLS:
            name = f'{symbol}-5m-{key}.zip'
            url = f'{HOST}/data/spot/{cadence}/klines/{symbol}/5m/{name}'
            yield dict(symbol=symbol, start=clock, stop=end, name=name, url=url)
        clock = end


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _checksum(raw, name):
    fields = raw.decode('ascii').split()
    if len(fields) != 2 or fields[1].lstrip('*') != name or not development._pin(fields[0]):
        raise ValueError('publisher checksum is malformed or covers a different archive')
    return fields[0]


def acquire(plan, signature, rights_evidence, destination):
    approve_plan(plan, signature)
    download_authorized(plan, rights_evidence, destination)


def download_authorized(plan, rights_evidence, destination, *, acquisition=None):
    from history_owner_research import download_admission

    validate_plan(plan)
    if sha256(_bytes(rights_evidence, 1 << 20)).hexdigest() != plan['rights_evidence_sha256']:
        raise ValueError('retained rights evidence differs from the signed acquisition plan')
    with download_admission(plan, destination, acquisition):
        opener = request.build_opener(_NoRedirect)

        def fetch(url, path, limit):
            hasher, length = sha256(), 0
            with opener.open(url, timeout=20) as response, path.open('xb') as output:
                if response.status != 200:
                    raise ValueError('unexpected archive response')
                while chunk := response.read(64 * 1024):
                    length += len(chunk)
                    if length > limit:
                        raise ValueError('archive download exceeds its bound')
                    hasher.update(chunk)
                    output.write(chunk)
            if not length:
                raise ValueError('empty archive response')
            return hasher.hexdigest(), length

        # Publish only a complete custody directory. No model scoring has happened.
        if destination.exists() or destination.is_symlink():
            raise ValueError('choose a fresh private archive destination')
        with TemporaryDirectory(prefix='.archive-stage-', dir=destination.parent) as staging:
            stage = Path(staging) / 'data'
            stage.mkdir(mode=0o700)
            terms, _ = fetch(TERMS_URL, stage / 'TERMS_AND_CONDITIONS.md', MAX_DOC)
            if terms != plan['terms_sha256']:
                raise ValueError('publisher terms changed since the signed rights authorization')
            catalog = []
            for item in objects(plan):
                name = item['name']
                checksum_path = stage / (name + '.CHECKSUM')
                checksum, _ = fetch(item['url'] + '.CHECKSUM', checksum_path, 512)
                published = _checksum(_bytes(checksum_path, 512), name)
                received, size = fetch(item['url'], stage / name, MAX_ZIP)
                if received != published:
                    raise ValueError('download differs from the publisher checksum')
                catalog.append(dict(item, sha256=received, checksum_sha256=checksum,
                                    retrieved_at=int(time.time()), bytes=size))
            _save(stage / 'catalog.json', dict(plan_sha256=digest(plan), archives=catalog))
            stage.rename(destination)


def _catalog(catalog, plan):
    if (not isinstance(catalog, dict) or set(catalog) != {'plan_sha256', 'archives'}
            or catalog['plan_sha256'] != digest(plan) or not isinstance(catalog['archives'], list)):
        raise ValueError('archive catalog does not match the signed plan')
    expected = list(objects(plan))
    if len(catalog['archives']) != len(expected):
        raise ValueError('archive catalog does not cover the exact approved window')
    for item, base in zip(catalog['archives'], expected, strict=True):
        if (not isinstance(item, dict) or set(item) != {*base, 'sha256', 'checksum_sha256', 'retrieved_at', 'bytes'}
                or any(item[key] != value for key, value in base.items())
                or not all(development._pin(item[key]) for key in ('sha256', 'checksum_sha256'))
                or type(item['retrieved_at']) is not int or not plan['stop'] <= item['retrieved_at'] <= time.time() + 60
                or type(item['bytes']) is not int or not 0 < item['bytes'] <= MAX_ZIP):
            raise ValueError('archive catalog has an invalid provider or custody receipt')
    return catalog['archives']


def validate_bar(values):
    """Validate numeric OHLCV fields without asserting an acquisition timestamp."""
    if len(values) != 7:
        raise ValueError('normalized bar has wrong width')
    o, h, low, c, volume, trades, taker = values
    if (not all(type(value) in (int, float) and 0 <= value <= 10**18 for value in values)
            or not 0 < low <= min(o, c) <= max(o, c) <= h or not 0 <= taker <= volume
            or type(trades) is not int):
        raise ValueError('invalid historical OHLCV or trade count')


def _read_zip(directory, item):
    name = item['name']
    side = _bytes(directory / (name + '.CHECKSUM'), 512)
    if sha256(side).hexdigest() != item['checksum_sha256'] or _checksum(side, name) != item['sha256']:
        raise ValueError('retained publisher checksum differs from the catalog')
    # Validate and parse the same file descriptor.
    with development._regular(directory / name) as data:
        if os.fstat(data.fileno()).st_size != item['bytes'] or file_digest(data, 'sha256').hexdigest() != item['sha256']:
            raise ValueError('retained archive bytes differ from the catalog')
        data.seek(0)
        with zipfile.ZipFile(data) as zipped:
            members = zipped.infolist()
            if (len(members) != 1 or members[0].filename != name.removesuffix('.zip') + '.csv'
                    or not 0 < members[0].file_size <= MAX_CSV):
                raise ValueError('unexpected Binance Spot ZIP members')
            last = -1
            with zipped.open(members[0]) as opened:
                for raw in iter(lambda: opened.readline(513), b''):
                    if len(raw) > 512:
                        raise ValueError('kline record exceeds its bound')
                    row = next(csv.reader([raw.decode('ascii')], strict=True))
                    if len(row) != 12 or not (row[0].isdigit() and row[6].isdigit() and row[8].isdigit()):
                        raise ValueError('unexpected Binance Spot kline schema')
                    stamp_raw, closed = int(row[0]), int(row[6])
                    divisor = 1_000_000 if stamp_raw >= 10**14 else 1_000
                    stamp, remainder = divmod(stamp_raw, divisor)
                    if (remainder or stamp % SPAN or stamp <= last or not item['start'] <= stamp < item['stop']
                            or closed != (stamp + SPAN) * divisor - 1):
                        raise ValueError('kline time is malformed, duplicate or outside the approved object')
                    values = (*map(float, row[1:6]), int(row[8]), float(row[9]))
                    validate_bar(values)
                    yield (item['symbol'], stamp, *values, item['sha256'])
                    last = stamp
            if last < 0:
                raise ValueError('empty Binance Spot kline archive')


def coverage(connection, plan):
    windows = {'all': (plan['start'], plan['stop']), **development.calendar(plan['start'])}
    return {phase: {symbol: dict(expected=(stop - start) // SPAN,
                                 present=connection.execute('''SELECT count(*) FROM bars
                                     WHERE symbol=? AND stamp>=? AND stamp<?''', (symbol, start, stop)).fetchone()[0])
                    for symbol in SYMBOLS} for phase, (start, stop) in windows.items()}


BAR_TABLE = '''CREATE TEMP TABLE bars(symbol TEXT, stamp INTEGER, o REAL, h REAL, l REAL, c REAL, v REAL,
    n INTEGER, taker REAL, archive_sha TEXT, PRIMARY KEY(symbol,stamp)) WITHOUT ROWID'''


def normalize(plan, signature, archives, destination, reviewer):
    approve_plan(plan, signature)
    return normalize_authorized(plan, archives, destination, reviewer)


def normalize_authorized(plan, archives, destination, reviewer, *, binding=None):
    validate_plan(plan)
    if not development._name(reviewer):
        raise ValueError('identify the designated receipt signer')
    with development.protection(plan, plan['stop'], binding):
        catalog = read(archives / 'catalog.json')
        items = _catalog(catalog, plan)
        if sha256(_bytes(archives / 'TERMS_AND_CONDITIONS.md')).hexdigest() != plan['terms_sha256']:
            raise ValueError('retained terms bytes changed')
        if destination.exists() or destination.is_symlink():
            raise ValueError('choose a fresh normalization destination')
        with TemporaryDirectory(prefix='.normalize-stage-', dir=destination.parent) as scratch:
            directory = Path(scratch) / 'data'
            directory.mkdir(mode=0o700)
            with sqlite3.connect(':memory:') as connection:
                connection.execute('PRAGMA temp_store=FILE')
                connection.execute('PRAGMA cache_size=-4096')
                connection.execute(BAR_TABLE)
                connection.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?)',
                                       (row for item in items for row in _read_zip(archives, item)))
                with (directory / 'bars.jsonl').open('wb') as handle:
                    hasher = sha256()
                    for row in connection.execute('SELECT * FROM bars ORDER BY symbol,stamp'):
                        raw = (encode(row) + '\n').encode()
                        hasher.update(raw)
                        handle.write(raw)
                review = dict(version=REVIEW, plan=plan, receipt_reviewer=reviewer, clock=CLOCK, family=FAMILY,
                              packet_sha256=hasher.hexdigest(), coverage=coverage(connection, plan), catalog=catalog)
            _save(directory / 'review.json', review)
            directory.rename(destination)
            return review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    draft = commands.add_parser('draft')
    draft.add_argument('start')
    draft.add_argument('validation_registry', type=Path)
    draft.add_argument('exclusions', type=Path)
    draft.add_argument('rights_reviewer')
    draft.add_argument('rights_basis', choices=['personal_noncommercial_nonproduction', 'written_data_grant'])
    draft.add_argument('rights_evidence', type=Path)
    draft.add_argument('terms_snapshot', type=Path)
    for action in ('acquire', 'normalize'):
        command = commands.add_parser(action)
        command.add_argument('plan', type=Path)
        command.add_argument('signature', type=Path)
        command.add_argument('evidence', type=Path)
        command.add_argument('destination', type=Path)
        if action == 'normalize':
            command.add_argument('receipt_reviewer')
            command.add_argument('historical_ledger', type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == 'draft':
            import history_owner_recovery as recovered

            plan = proposed(_day(args.start), args.validation_registry, read(args.exclusions), args.rights_reviewer,
                            args.rights_basis, sha256(_bytes(args.rights_evidence, 1 << 20)).hexdigest(),
                            sha256(_bytes(args.terms_snapshot)).hexdigest())
            validate_plan(plan)
            if recovered.inventory_overlap(plan['start'], plan['stop']):
                raise ValueError('archive proposal overlaps the recovered original inventory')
            print(encode(plan))
        else:
            raise ValueError('legacy historical acquisition and normalization are on HOLD; use the owner profile status')
    except (OSError, ValueError, csv.Error, sqlite3.Error, subprocess.TimeoutExpired, zipfile.BadZipFile) as error:
        parser.exit(2, f'Historical archive blocked: {error}\n')


if __name__ == '__main__':
    main()
