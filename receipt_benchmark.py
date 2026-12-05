"""Measure the receipt-aware endpoint from a pinned, admitted ledger snapshot in disposable state."""
import argparse
from dataclasses import replace
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import stat
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

import numpy as np
import pandas as pd

from config import Settings, UniverseConfig, require_research_environment
from distributed_research import ALLOWED, LIMIT_BYTES, _assert_bound, eligible_panel
from distributed_transfer import HEX, policy, require
from experiment_store import append
from paper_store import db, init
from research_director import direct


def _copy_pinned(source, target, expected):
    info = source.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= LIMIT_BYTES and HEX.fullmatch(expected)
            and not any(Path(str(source) + extension).exists() for extension in ('-wal', '-shm', '-journal')),
            'use a bounded, sealed research backup and its independent SHA-256')
    digest = sha256()
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as incoming, target.open('xb') as outgoing:
        require(stat.S_ISREG(os.fstat(incoming.fileno()).st_mode), 'research backup changed while opening')
        for chunk in iter(lambda: incoming.read(1024**2), b''):
            require(outgoing.tell() + len(chunk) <= info.st_size, 'research backup changed while reading')
            digest.update(chunk)
            outgoing.write(chunk)
    require(digest.hexdigest() == expected, 'research backup pin mismatch')


def _longest(timestamps):
    if not len(timestamps):
        return 0
    stamps = timestamps.sort_values().as_unit('s').asi8
    return int(np.diff(np.r_[0, np.flatnonzero(np.diff(stamps) != 60) + 1, len(stamps)]).max())


def latency(panel):
    """Report the original receipt delay, including the old V2.2.1 cutoff and run length."""
    if panel.empty:
        return {'observed': 0, 'timely_before_60s': 0}
    close = panel.index.get_level_values('timestamp')
    lag = (pd.DatetimeIndex(pd.to_datetime(panel.received_at, utc=True, format='ISO8601')) - close).total_seconds()
    timely = panel.loc[lag < 60]
    runs = {symbol: _longest(group.index.get_level_values('timestamp'))
            for symbol, group in timely.groupby(level='symbol')}
    joint = timely.groupby(level='timestamp').size()
    summary = {f'p{p}': round(float(np.percentile(lag, p)), 3) for p in (50, 90, 95, 99, 100)}
    return dict(observed=len(panel), timely_before_60s=len(timely), at_or_after_60s=len(panel) - len(timely),
                delay_seconds=summary, longest_timely_by_symbol={symbol: runs.get(symbol, 0) for symbol in ALLOWED},
                longest_timely_common=_longest(joint.index[joint.eq(len(ALLOWED))]))


def benchmark(source, snapshot_pin, approval_root, approval_pin, session, *, approval_owner=0):
    require_research_environment()
    start, cpu = perf_counter(), process_time()
    approval = policy(approval_root, approval_pin, owner=approval_owner)
    session = session.isoformat()
    require(session in approval['development'], 'session is outside independently approved development data')
    settings = replace(Settings.load(), universe=UniverseConfig(list(ALLOWED)))
    with TemporaryDirectory(prefix='phoenix-receipt-bench-') as root:
        source_copy, scratch = (Path(root) / name for name in ('input.sqlite', 'scratch.sqlite'))
        _copy_pinned(source, source_copy, snapshot_pin)
        with db(source_copy) as c:
            require(c.execute('PRAGMA quick_check').fetchone()[0] == 'ok', 'research backup failed SQLite verification')
            _assert_bound(c, approval)
            frame, _, coverage = eligible_panel(c, dict(approval, development=[session]), datetime.now(timezone.utc))
        require(not frame.empty, 'approved session has no retained originals in the sealed ledger')
        init(scratch, role='research')
        with db(scratch, True) as c:
            append(c, 'partition', 'equity/' + session, {'role': 'development'})
        result = direct(scratch, settings, frame, {}, origin='historical', adaptive=True, receipt_aware=True)
        by_horizon = {}
        with db(scratch) as c:
            for row in c.execute("""SELECT j.state,j.request,j.result,r.job AS receipt FROM research_jobs j
                                    LEFT JOIN director_receipts r ON r.job=j.id ORDER BY j.rowid"""):
                request = json.loads(row['request'])
                horizon = str(request['protocol']['endpoint']['horizon_minutes'])
                measured = json.loads(row['result'] or '{}')
                by_horizon.setdefault(horizon, []).append(dict(action=request['experiment'], state=row['state'],
                    outcome=measured.get('outcome'), reason=measured.get('reason'),
                    eligible_decisions=measured.get('coverage', {}).get('eligible_decisions', 0),
                    receipt_committed=row['receipt'] is not None))
    return dict(session=session, snapshot_sha256=snapshot_pin, input='pinned_admitted_research_ledger',
                source_coverage=coverage, acquisition_latency=latency(frame), director=result, jobs_by_horizon=by_horizon,
                resources=dict(seconds=round(perf_counter() - start, 3), cpu_seconds=round(process_time() - cpu, 3),
                               peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--snapshot-sha256', required=True)
    parser.add_argument('--approvals', type=Path, required=True)
    parser.add_argument('--development-sha256', required=True)
    parser.add_argument('--session', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    try:
        report = benchmark(args.snapshot, args.snapshot_sha256, args.approvals, args.development_sha256, args.session)
    except (ValueError, OSError) as error:
        parser.exit(2, f'Receipt benchmark blocked: {error}\n')
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
