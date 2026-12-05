"""Measure receipt clocks and structural readiness on an unadmitted collector snapshot."""
import argparse
from contextlib import closing
from datetime import date, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import resource
import sqlite3
import stat
import tarfile
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

import numpy as np
import pandas as pd

from distributed_research import ALLOWED
from distributed_transfer import HEX, JOURNAL, JOURNAL_LIMIT, SOURCE, require
from hourly_features import MIN_PRIOR_BARS
from market_data_collector import verify_journal
from market_time import equity_sessions, minute_cuts
from research_receipt import HORIZONS, LOOKBACK, MAX_AGE, MINUTE, _windows


COHORT = list(ALLOWED)
TRADING_SYMBOLS = [symbol for symbol in COHORT if symbol != 'SPY']
SQLITE_SUFFIXES = {'.sqlite', '.sqlite3', '.db'}
ARCHIVE_LIMIT = 2 * JOURNAL_LIMIT


def _copy(source, to, limit):
    digest = sha256()
    size = 0
    with to.open('xb') as target:
        for block in iter(lambda: source.read(1024**2), b''):
            size += len(block)
            require(size <= limit, 'snapshot or archive exceeds its size budget')
            digest.update(block)
            target.write(block)
    require(size > 0, 'empty snapshot or archive')
    return digest.hexdigest()


def _pinned_copy(source, to, pin, limit):
    info = source.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit and HEX.fullmatch(pin),
            'expected a regular input file and its SHA-256 pin')
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), 'input changed type while opening')
        require(_copy(stream, to, limit) == pin, 'input SHA-256 does not match its pin')


def _database_entry(name):
    return PurePosixPath(name).suffix.lower() in SQLITE_SUFFIXES


def _extract(archive, snapshot):
    """Copy only the database bytes into a private path; archive entry names are never written."""
    digest = None
    total = 0
    with tarfile.open(archive, mode='r|*') as source:
        for index, item in enumerate(source):
            total += item.size
            require(index < 256 and total <= ARCHIVE_LIMIT, 'archive unpacked size exceeds its budget')
            if not _database_entry(item.name):
                continue
            require(digest is None and item.isfile() and 0 < item.size <= JOURNAL_LIMIT,
                    'archive must contain exactly one bounded regular SQLite file')
            with source.extractfile(item) as raw:
                digest = _copy(raw, snapshot, JOURNAL_LIMIT)
    require(digest is not None, 'archive has no SQLite file')
    return digest


def _percentiles(values):
    values = np.asarray(values, dtype=float)
    return ({f'p{p}': round(float(np.percentile(values, p)), 6) for p in (50, 90, 95, 99, 100)}
            if len(values) else {})


def _longest(mask):
    edges = np.flatnonzero(np.diff(np.r_[False, np.asarray(mask, dtype=bool), False]))
    return int(np.max(edges[1::2] - edges[::2], initial=0))


def _clock_rows(connection, day):
    binding = connection.execute("SELECT body FROM journal_state WHERE key='binding'").fetchone()
    require(binding is not None, 'missing collector identity')
    binding = json.loads(binding[0])
    require(binding['version'] == JOURNAL and binding['source'] == SOURCE
            and set(COHORT) <= set(binding['symbols']), 'unexpected collector feed or cohort')
    start, end = day.opened * 10**9, day.cuts[-1] * 10**9
    keys = ','.join('?' for _ in COHORT)
    return connection.execute(f"""SELECT o.symbol,o.event,r.id AS receipt,r.acquired,
        json_extract(r.envelope,'$.requested_at') AS requested,
        EXISTS(SELECT 1 FROM observations revision WHERE revision.revision_of=o.sequence) AS disputed
        FROM observations o JOIN receipts r ON o.receipt=r.id
        WHERE o.lane='bars' AND o.revision_of IS NULL AND o.event>=? AND o.event<? AND o.symbol IN ({keys})
        ORDER BY o.event,o.symbol""", (start, end, *COHORT)).fetchall(), binding['origin']


def _measure(day, rows):
    cuts = pd.to_datetime(minute_cuts(day), unit='s', utc=True).as_unit('ns')
    arrivals = pd.DataFrame(pd.NaT, index=cuts, columns=COHORT, dtype='datetime64[ns, UTC]')
    original, disputed = {symbol: 0 for symbol in COHORT}, {symbol: 0 for symbol in COHORT}
    overall_delay, until_request, transport = [], [], {}
    late_when_requested = crossed_during_request = 0
    seen = set()
    for row in rows:
        cut = pd.Timestamp(row['event'], unit='ns', tz='UTC') + MINUTE
        symbol = row['symbol']
        require(cut in cuts and (symbol, cut) not in seen, 'invalid original minute clock')
        seen.add((symbol, cut))
        original[symbol] += 1
        if row['disputed']:
            disputed[symbol] += 1
            continue
        requested = pd.Timestamp(row['requested'])
        acquired = pd.Timestamp(row['acquired'])
        require(requested.tzinfo is not None and acquired.tzinfo is not None
                and requested <= acquired and cut <= acquired, 'invalid original receipt chronology')
        arrivals.at[cut, symbol] = acquired
        ready = acquired - cut
        before = requested - cut
        overall_delay.append(ready.total_seconds())
        until_request.append(before.total_seconds())
        transport[row['receipt']] = (acquired - requested).total_seconds()
        if ready >= MINUTE:
            late_when_requested += before >= MINUTE
            crossed_during_request += before < MINUTE

    known = arrivals.notna()
    timely = known & arrivals.lt(pd.Series(cuts + MINUTE, index=cuts), axis=0)
    by_symbol = {symbol: dict(missing=len(cuts) - original[symbol], disputed=disputed[symbol],
                              undisputed=int(known[symbol].sum()), before_60s=int(timely[symbol].sum()),
                              longest_timely_run=_longest(timely[symbol])) for symbol in COHORT}
    shared_run = _longest(timely.all(axis=1))
    selected, _ = _windows(cuts, arrivals)
    path_present = known[TRADING_SYMBOLS].all(axis=1)
    late_in_lookback = (known & ~timely).any(axis=1).rolling(LOOKBACK).sum().fillna(0).to_numpy() > 0
    horizons = {}
    for horizon in HORIZONS:
        scheduled = np.arange(horizon - 1, len(cuts) - horizon, horizon)
        ready = selected[scheduled] >= 0
        complete = path_present.rolling(horizon).sum().to_numpy()[scheduled + horizon] == horizon
        horizons[str(horizon)] = dict(scheduled=int(len(scheduled)), receipt_ready=int(ready.sum()),
                                     complete_observed_paths=int(complete.sum()),
                                     receipt_ready_with_complete_path=int((ready & complete).sum()),
                                     recovered_late_with_complete_path=int(
                                         late_in_lookback[selected[scheduled[ready & complete]]].sum()))
    return dict(coverage=dict(required=len(cuts) * len(COHORT), undisputed=len(overall_delay),
                              missing=len(cuts) * len(COHORT) - sum(original.values()),
                              disputed=sum(disputed.values()), by_symbol=by_symbol),
                timing=dict(before_60s=int(timely.to_numpy().sum()), at_or_after_60s=late_when_requested + crossed_during_request,
                            longest_common_timely_run=shared_run, bar_close_to_acquisition_seconds=_percentiles(overall_delay),
                            bar_close_to_request_seconds=_percentiles(until_request),
                            distinct_source_requests=len(transport),
                            request_to_acquisition_seconds=_percentiles(list(transport.values())),
                            late_at_request=late_when_requested, crossed_cutoff_during_request=crossed_during_request),
                preprocessing=dict(window_minutes=LOOKBACK, maximum_feature_age_minutes=MAX_AGE,
                                   legacy_required_prior_bars=MIN_PRIOR_BARS,
                                   legacy_common_warmup_possible=shared_run > MIN_PRIOR_BARS, horizons=horizons))


def diagnose(path, sqlite_pin, session, *, archive_pin=None):
    elapsed, cpu = perf_counter(), process_time()
    sessions = equity_sessions(session, session + timedelta(days=1))
    require(len(sessions) == 1, 'session must be an XNYS trading day')
    with TemporaryDirectory(prefix='phoenix-collector-diagnostics-') as folder:
        snapshot = Path(folder) / 'sealed.sqlite'
        if archive_pin is None:
            require(not any(Path(str(path) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')),
                    'use a sealed SQLite snapshot')
            _pinned_copy(path, snapshot, sqlite_pin, JOURNAL_LIMIT)
        else:
            archive = Path(folder) / 'sealed.archive'
            _pinned_copy(path, archive, archive_pin, ARCHIVE_LIMIT)
            require(HEX.fullmatch(sqlite_pin) and _extract(archive, snapshot) == sqlite_pin,
                    'extracted SQLite SHA-256 does not match its pin')
        verification = verify_journal(snapshot, sqlite_pin)
        with closing(sqlite3.connect(snapshot.as_uri() + '?immutable=1&mode=ro', uri=True)) as c:
            c.row_factory = sqlite3.Row
            c.execute('PRAGMA trusted_schema=OFF')
            c.execute('PRAGMA query_only=ON')
            rows, origin = _clock_rows(c, sessions[0])
        result = _measure(sessions[0], rows)
    return dict(mode='offline_collector_timing_diagnostics', development_admission='not_requested',
                session=session.isoformat(), input_origin=origin, sqlite_sha256=sqlite_pin, archive_sha256=archive_pin,
                journal_verification=verification, experiments_completed=0, learning_receipts_written=0,
                resources=dict(seconds=round(perf_counter() - elapsed, 3), cpu_seconds=round(process_time() - cpu, 3),
                               peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss), **result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='sealed SQLite file or a pinned tar archive')
    parser.add_argument('--sqlite-sha256', required=True)
    parser.add_argument('--archive-sha256')
    parser.add_argument('--session', required=True, type=date.fromisoformat)
    args = parser.parse_args()
    try:
        report = diagnose(args.input, args.sqlite_sha256, args.session, archive_pin=args.archive_sha256)
    except (OSError, ValueError, sqlite3.Error, tarfile.TarError, EOFError) as error:
        parser.exit(2, f'Collector diagnostics blocked: {error}\n')
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
