"""Read-only recovery of original exposure and holdout facts from retained records."""
from contextlib import closing
from collections import Counter
import csv
from datetime import date, datetime, timezone
from hashlib import file_digest, sha256
from io import StringIO
import json
from pathlib import Path
import sqlite3

from history_inputs import digest
from history_discovery_inputs import _regular
from history_owner_integrity import Hold

RECOVERY = 'phoenix-original-research-exposure-v2'
ORIGINAL_COUNT = 44
INVENTORY_METADATA_SHA256 = '6d6bf0f751bf586070c557706d4dce8763c2697866b179e4240d1931def33552'
INVENTORY_BOUNDS = ('1990-01-02', '2026-11-16')


def recovered_inventory():
    return dict(sha256=INVENTORY_METADATA_SHA256, authority='operator_inventory_bounds_only', instruments=44,
                reported_observations=299081, first=INVENTORY_BOUNDS[0], last_inclusive=INVENTORY_BOUNDS[1])


def inventory_overlap(start, stop):
    first, last = map(_session, INVENTORY_BOUNDS)
    return first < stop and start < last + 86400


REPORT_NAME = 'v1_3_4_zero_baseline_robustness.csv'
REPORT_SHA256 = 'a886262218e4b315e8e9905997050b172fc324789ceb2674349114a35b577a71'
DAY = 86400

# Exact distinct (instrument, first day, last day, evaluations) from the pinned report.
# The source file stays in private custody. No scores or strategy outcomes are copied.
REPORT_RANGES = (
    ('AGG', '2022-03-28', '2026-10-30', 2),
    ('BTC_USD', '2024-06-11', '2026-11-06', 1),
    ('ETH_USD', '2025-01-27', '2026-11-06', 3),
    ('ETH_USD', '2025-01-27', '2026-11-11', 1),
    ('HYG', '2022-12-08', '2026-10-30', 1),
    ('IEF', '2021-12-31', '2026-10-30', 1),
    ('INDEX_VIX', '2019-07-01', '2026-11-02', 9),
    ('INDEX_VIX', '2019-07-01', '2026-11-09', 10),
    ('INDEX_VIX', '2019-07-01', '2026-11-13', 2),
    ('LQD', '2021-12-31', '2026-10-30', 1),
    ('LTC_USD', '2024-06-11', '2026-11-06', 4),
    ('LTC_USD', '2024-06-11', '2026-11-11', 1),
    ('SHY', '2021-12-31', '2026-10-30', 10),
    ('SHY', '2021-12-31', '2026-11-06', 8),
    ('SHY', '2021-12-31', '2026-11-12', 3),
    ('SOL_USD', '2025-07-22', '2026-11-06', 11),
    ('SOL_USD', '2025-07-22', '2026-11-11', 7),
    ('SOL_USD', '2025-07-22', '2026-11-15', 3),
    ('USO', '2022-09-28', '2026-10-30', 3),
    ('USO', '2022-09-28', '2026-11-06', 2),
    ('UUP', '2022-12-01', '2026-10-30', 1),
    ('VWO', '2022-07-12', '2026-11-12', 1),
    ('XLB', '2021-04-15', '2026-10-30', 1),
    ('XLK', '2021-04-15', '2026-10-30', 1),
    ('XLRE', '2024-08-23', '2026-10-30', 3),
    ('XLV', '2021-04-15', '2026-10-30', 4),
    ('XRP_USD', '2025-01-27', '2026-11-06', 4),
    ('XRP_USD', '2025-01-27', '2026-11-11', 2),
)
LEGACY_EXPOSURE_ROLES = ('reported_holdout', 'consumed_holdout', 'protected', 'development_inspected_or_reserved')


def _session(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise Hold('invalid original research calendar date')
    return int(datetime.combine(day, datetime.min.time(), timezone.utc).timestamp())


def _verify_report(path):
    with _regular(path) as source:
        raw = source.read(128 * 1024)
    if sha256(raw).hexdigest() != REPORT_SHA256:
        raise Hold('original holdout report does not match its pinned SHA-256')
    rows = csv.DictReader(StringIO(raw.decode('utf-8-sig'), newline=''))
    counts = Counter((row['instrument'], row['test_start'], row['test_end']) for row in rows)
    if tuple((*key, count) for key, count in sorted(counts.items())) != REPORT_RANGES:
        raise Hold('original holdout report differs from its retained exposure ranges')


def report_exposures():
    # Preserve the final recorded test day as protected within the half-open calendar.
    return {(instrument, _session(first), _session(last) + DAY, 'reported_holdout', REPORT_SHA256)
            for instrument, first, last, _ in REPORT_RANGES}


def reject_report_overlap(start, stop):
    conflicts = sorted({symbol for symbol, left, right, _, _ in report_exposures() if left < stop and start < right})
    if conflicts:
        raise Hold(f'calendar overlaps {REPORT_NAME} holdouts for {", ".join(conflicts)}')


def _scope_day(identity):
    if not isinstance(identity, str) or identity.count('/') != 1:
        raise Hold('invalid original partition identity')
    scope, day = identity.split('/')
    if scope not in ('equity', 'crypto'):
        raise Hold('unknown original market scope')
    return scope, day


def _read(path):
    if path.is_symlink() or not path.is_file() or path.with_name(path.name + '-wal').exists():
        raise Hold('use a closed, immutable original SQLite export with its WAL reconciled')
    with path.open('rb') as source:
        sha = file_digest(source, 'sha256').hexdigest()
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)) as connection:
        connection.execute('PRAGMA trusted_schema=OFF')
        tables = {item[0] for item in connection.execute('SELECT name FROM sqlite_master WHERE type="table"')}
        old = None
        if 'development_batches' in tables:
            old = connection.execute('SELECT max(cut) FROM development_batches').fetchone()[0]
        if 'experiment_records' not in tables:
            return sha, old, None
        rows = []
        for kind, identity, raw, fingerprint in connection.execute("""SELECT kind,id,body,sha256 FROM experiment_records
            WHERE kind IN ('dataset','partition','consumption') ORDER BY kind,id"""):
            body = json.loads(raw)
            if not isinstance(body, dict) or digest([kind, identity, body]) != fingerprint:
                raise Hold('retained legacy experiment record digest mismatch')
            rows.append((kind, identity, body, fingerprint))
    with path.open('rb') as source:
        if file_digest(source, 'sha256').hexdigest() != sha:
            raise Hold('original source changed during exposure recovery')
    return sha, old, rows


def recover(paths, *, holdout_report=None):
    """Extract facts only. A missing calendar is never interpreted as unused data."""
    if holdout_report is not None:
        _verify_report(holdout_report)
    sources, facts, unknown = {}, {}, set()
    symbols, spans, protected = set(), report_exposures(), {}
    dates, consumed, registered_calendar = {}, {}, set()
    for path in sorted(set(paths)):
        source, old, records = _read(path)
        if old:
            unknown.add('legacy development cutoff lacks its lower bound and instrument coverage')
        if records is None:
            sources[source] = dict(records=0, kind='unrecognized_snapshot')
            unknown.add('a supplied source does not contain the authoritative experiment registry')
            continue
        sources[source] = dict(records=len(records), kind='experiment_records')
        for kind, key, value, record in records:
            identity = kind, key
            old_fact = facts.get(identity)
            if old_fact is not None and old_fact != (value, record):
                raise Hold('conflicting original exposure records across retained sources')
            facts[identity] = (value, record)
    for (kind, identity), (body, record) in sorted(facts.items()):
        if kind == 'dataset':
            universe = body.get('provenance', {}).get('universe')
            days, reserved, scope = body.get('sessions'), body.get('reserve'), body.get('scope')
            if (not isinstance(universe, list) or not universe or not all(isinstance(x, str) and x for x in universe)
                    or len(set(universe)) != len(universe) or scope not in ('equity', 'crypto')
                    or not isinstance(days, list) or not days or not isinstance(reserved, list)
                    or not set(reserved) <= set(days) or days != sorted(set(days))):
                raise Hold('malformed original dataset calendar')
            symbols.update(universe)
            for day in days:
                stamp = _session(day)
                registered_calendar.add((scope, day))
                dates[scope, day] = stamp
                role = 'protected' if day in reserved else 'development_inspected_or_reserved'
                for instrument in universe:
                    # Preserve exact sessions and original instrument identities.
                    spans.add((instrument, stamp, stamp + 86400, role, record))
                if day in reserved:
                    protected[scope, day] = record
        else:
            scope, day = _scope_day(identity)
            stamp = _session(day)
            dates[scope, day] = stamp
            if kind == 'consumption':
                consumed[scope, day] = record
                spans.add((f'{scope}/*', stamp, stamp + 86400, 'consumed_holdout', record))
            elif body.get('role') == 'reserved':
                protected[scope, day] = record
                spans.add((f'{scope}/*', stamp, stamp + 86400, 'protected', record))
            elif body.get('role') == 'development':
                spans.add((f'{scope}/*', stamp, stamp + 86400, 'development_inspected_or_reserved', record))
            else:
                raise Hold('unknown original partition role')
    if len(symbols) != ORIGINAL_COUNT:
        unknown.add(f'only {len(symbols)} of the original {ORIGINAL_COUNT} instruments have authoritative registry identities')
    if not protected or not consumed:
        unknown.add('protected partitions and consumed holdouts are not both evidenced')
    if set(dates) - registered_calendar:
        unknown.add('original scope days remain unmapped to registered instrument calendars')
    if set(consumed) - set(protected):
        unknown.add('some consumed holdouts lack their protected partition records')
    if not sources or not facts:
        unknown.add('original authoritative experiment ledger records were not recovered')
    return dict(version=RECOVERY, coverage='unknown' if unknown else 'reconstructed_pending_owner_seal',
                unknown=sorted(unknown), instruments=sorted(symbols),
                recovered_inventory_metadata=recovered_inventory(),
                holdout_report=dict(name=REPORT_NAME, sha256=REPORT_SHA256, authority='partial_report_only',
                    evaluations=sum(count for _, _, _, count in REPORT_RANGES),
                    instruments=len({instrument for instrument, _, _, _ in REPORT_RANGES}),
                    ranges=[dict(instrument=instrument, first=first, last_inclusive=last, evaluations=count)
                            for instrument, first, last, count in REPORT_RANGES]),
                sources={key: sources[key] for key in sorted(sources)},
                records=[[kind, identity, record] for (kind, identity), (_, record) in sorted(facts.items())],
                protected=[dict(scope=scope, day=day, evidence=record)
                           for (scope, day), record in sorted(protected.items())],
                consumed=[dict(scope=scope, day=day, evidence=record)
                          for (scope, day), record in sorted(consumed.items())],
                exposures=[list(row) for row in sorted(spans)])


def register(connection, inventory, authorization):
    identity = digest(inventory)
    if not connection.execute('SELECT 1 FROM legacy_recovery WHERE id=?', (identity,)).fetchone():
        from history_inputs import encode

        connection.execute('INSERT INTO legacy_recovery VALUES(?,?,?)',
                           (identity, encode(inventory), encode(authorization)))
        for row in inventory['exposures']:
            if not connection.execute('''SELECT 1 FROM exposures WHERE instrument=? AND start=? AND stop=?
                AND role=? AND source=?''', row).fetchone():
                connection.execute('INSERT INTO exposures VALUES(?,?,?,?,?)', tuple(row))
    return identity
