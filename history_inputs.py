"""Reader for the completed BTCUSDT and ETHUSDT historical labs on Server 2."""
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import file_digest, sha256
from io import TextIOWrapper
import json
from math import isfinite
import os
from pathlib import Path
import re
import stat
import zipfile


LABS = {
    'V1': '/var/tmp/phoenix-history-lab.GhWgff6Z',
    'V2': '/var/tmp/phoenix-cost-lab.pCqkeCa5',
    'V3': '/var/tmp/phoenix-fixed-lab.NV8RRRy2',
}
SYMBOLS = ('BTCUSDT', 'ETHUSDT')
MONTHS = tuple(f'2025-{month:02}' for month in range(1, 13))
BOUNDARY = int(datetime(2025, 7, 1, tzinfo=timezone.utc).timestamp())
SPAN = 300
FILE_MAX = 12 * 1024**2
HEX = re.compile(r'[a-f0-9]{64}')
ARCHIVE = re.compile(r'(BTCUSDT|ETHUSDT)-5m-(2025-(?:0[1-9]|1[0-2]))\.zip')
DOCS = {
    'V1': ('manifest.json', 'report.json'),
    'V2': ('plan.json', 'report.json'),
    'V3': ('manifest.json', 'plan.json', 'report.json'),
}
SCRIPTS = {'V1': 'lab.py', 'V2': 'cost_lab.py', 'V3': 'fixed_lab.py'}


def encode(value):
    return json.dumps(value, allow_nan=False, separators=(',', ':'), sort_keys=True)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def valid_rule(values):
    return isinstance(values, list) and bool(values) and all(
        type(value) in (int, str) or (type(value) is float and isfinite(value)) for value in values)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _info(path, limit=FILE_MAX):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, f'invalid data export {path.name}')
    return info


def hash_file(path):
    _info(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
        _require(stat.S_ISREG(os.fstat(source.fileno()).st_mode), f'changed input type {path.name}')
        return file_digest(source, 'sha256').hexdigest()


def _document(path):
    _info(path, 128 * 1024)
    with path.open('rb') as stream:
        raw = stream.read(128 * 1024 + 1)
    _require(len(raw) <= 128 * 1024, f'document exceeds memory budget {path.name}')
    return json.loads(raw), sha256(raw).hexdigest()


def layout(roots):
    """Validate original manifests and freeze the exact 24 inputs and phase boundary."""
    documents, seen = {}, {}
    for version in LABS:
        root = roots[version]
        _require(root.is_dir() and not root.is_symlink(), f'lab directory unavailable: {root}')
        for name in DOCS[version]:
            doc, pin = _document(root / name)
            _require(isinstance(doc, dict), f'invalid {version} {name}')
            documents[version, name], seen[version, name] = doc, pin
    early = documents['V1', 'manifest.json'].get('archive_sha256')
    later = documents['V3', 'manifest.json'].get('archives')
    plan = documents['V2', 'plan.json']
    fixed = documents['V3', 'plan.json']
    archives = {}
    for labels, pins, version in ((MONTHS[:6], early, 'V1'), (MONTHS[6:], later, 'V3')):
        expected = {f'{symbol}-5m-{period}.zip' for symbol in SYMBOLS for period in labels}
        _require(isinstance(pins, dict) and set(pins) == expected and
                 all(isinstance(pin, str) and HEX.fullmatch(pin) for pin in pins.values()),
                 f'{version} archive manifest does not match the inventoried 5-minute data')
        archives[version] = pins
    _require(plan.get('archives') == early, 'V2 plan disagrees with the V1 archive pins')
    _require(fixed.get('months') == list(MONTHS[6:]) and
             isinstance(fixed.get('rules'), dict) and set(fixed['rules']) == set(SYMBOLS)
             and all(valid_rule(rule) for rule in fixed['rules'].values()),
             'V3 plan does not identify both fixed rules on the July–December extension')
    for version, name, field, target_version, target_name in (
        ('V2', 'plan.json', 'prior_manifest_sha256', 'V1', 'manifest.json'),
        ('V2', 'plan.json', 'prior_trials_sha256', 'V1', 'trials.jsonl'),
        ('V3', 'manifest.json', 'plan_sha256', 'V3', 'plan.json'),
        ('V3', 'manifest.json', 'prior_report_sha256', 'V2', 'report.json'),
    ):
        expected = documents[version, name].get(field)
        actual = seen.get((target_version, target_name)) or hash_file(roots[target_version] / target_name)
        _require(expected == actual, f'{version} {field} does not match its retained input')
    for version, name, field in (('V1', 'manifest.json', 'code_sha256'), ('V2', 'plan.json', 'code_sha256'),
                                 ('V3', 'manifest.json', 'extension_code_sha256')):
        expected = documents[version, name].get(field)
        if expected is not None:
            _require(expected == hash_file(roots[version] / SCRIPTS[version]),
                     f'{version} {field} does not match its archived script')
    return documents, seen, archives


def _checksum(zip_path, expected):
    sidecar = zip_path.with_name(zip_path.name + '.CHECKSUM')
    _info(sidecar, 512)
    fields = sidecar.read_text(encoding='ascii').split()
    _require(len(fields) == 2 and fields[0] == expected and fields[1].removeprefix('*') == zip_path.name,
             f'archive checksum sidecar mismatch {zip_path.name}')
    _require(hash_file(zip_path) == expected, f'archive digest mismatch {zip_path.name}')


def _month_bounds(period):
    year, month = (int(value) for value in period.split('-'))
    start = datetime(year, month, 1, tzinfo=timezone.utc)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc)
    return int(start.timestamp()), int(end.timestamp())


def bars(zip_path, expected):
    match = ARCHIVE.fullmatch(zip_path.name)
    _require(match is not None, 'unexpected market archive name')
    symbol, period = match.groups()
    start, stop = _month_bounds(period)
    _checksum(zip_path, expected)
    with zipfile.ZipFile(zip_path) as archive:
        members = archive.infolist()
        _require(len(members) == 1, f'expected one CSV member in {zip_path.name}')
        item = members[0]
        _require(item.filename == zip_path.with_suffix('.csv').name and not item.is_dir()
                 and not stat.S_ISLNK(item.external_attr >> 16) and 0 < item.file_size <= 8 * 1024**2,
                 f'invalid CSV member {zip_path.name}')
        previous = start - SPAN
        with archive.open(item) as raw, TextIOWrapper(raw, encoding='ascii', newline='') as stream:
            for row in csv.reader(stream):
                _require(len(row) == 12 and all(len(value) <= 80 for value in row)
                         and re.fullmatch(r'\d{16}', row[0]) and re.fullmatch(r'\d{16}', row[6]),
                         f'invalid headerless Binance row in {zip_path.name}')
                opened, closed = int(row[0]), int(row[6])
                stamp, remainder = divmod(opened, 10**6)
                _require(not remainder and stamp % SPAN == 0 and start <= stamp < stop and stamp > previous
                         and (stamp + SPAN) * 10**6 - closed in (1, 1000),
                         f'invalid 5-minute clock in {zip_path.name}')
                try:
                    opening, high, low, close, volume, quote, trades, taker, taker_quote, extra = (
                        Decimal(row[index]) for index in (1, 2, 3, 4, 5, 7, 8, 9, 10, 11))
                except InvalidOperation as error:
                    raise ValueError(f'invalid numeric bar in {zip_path.name}') from error
                numbers = (opening, high, low, close, volume, quote, trades, taker, taker_quote, extra)
                _require(all(value.is_finite() for value in numbers)
                         and 0 < low <= min(opening, close) <= max(opening, close) <= high
                         and min(volume, quote, trades, taker, taker_quote) >= 0 and trades == int(trades)
                         and all(isfinite(float(value)) and float(value) > 0 for value in (opening, close)),
                         f'invalid OHLCV in {zip_path.name}')
                previous = stamp
                yield symbol, stamp, float(opening), float(close), row
    _require(hash_file(zip_path) == expected, f'archive changed during import {zip_path.name}')


def monthly(path, version):
    _info(path)
    allowed = MONTHS[6:] if version == 'V3' else MONTHS[:6]
    with path.open(encoding='utf-8') as source:
        for number, text in enumerate(source, start=1):
            _require(len(text) <= 32 * 1024, f'trial row exceeds its byte limit at {version}/{number}')
            row = json.loads(text)
            _require(isinstance(row, dict) and row.get('symbol') in SYMBOLS and row.get('month') in allowed
                     and valid_rule(row.get('rule'))
                     and all(key in row and (row[key] is None or (type(row[key]) in (int, float) and isfinite(row[key])))
                             for key in ('gross_sum', 'net_sum', 'stressed_sum')),
                     f'invalid monthly trial at {version}/{number}')
            yield row


def summaries(path):
    rows, _ = _document(path)
    _require(isinstance(rows, list) and all(isinstance(row, dict) and valid_rule(row.get('rule'))
                                            for row in rows), f'invalid aggregate rule export {path.name}')
    yield from rows


def inventory(roots):
    return {version: sorted(path.name for path in root.iterdir()) for version, root in roots.items()}
