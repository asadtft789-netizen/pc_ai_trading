"""A separate, preregistered, research-only prospective BTC/ETH event study."""
import argparse
from collections import defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass
import fcntl
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

import history_diagnosis as diagnosis
import history_forecast as stats
from history_features import DAY, np
from history_inputs import SPAN, SYMBOLS, digest, encode
import history_quality as quality

VERSION = 'fresh-alpha-event-study-v1'
APP_ID = 0x50484134
HORIZON = 4 * 3600
FIT = 56 * DAY
TEST = 196 * DAY
EMBARGO = DAY
WARMUP = 24
SHRINKAGE = 32
MIN_CELL = 12
HEX = re.compile(r'[a-f0-9]{64}')
NAME = re.compile(r'[A-Za-z0-9_.:/-]{1,150}')
RECEIPT_FIELDS = {'decision', 'symbol', 'bar_source', 'book_source', 'bar_receipt', 'book_receipt',
                  'warmup', 'quote', 'target'}
MAX_ATTEMPTS = 3
SCHEMA = '''
CREATE TABLE IF NOT EXISTS registrations(id TEXT PRIMARY KEY, start INTEGER NOT NULL, stop INTEGER NOT NULL,
    registered INTEGER NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inspections(id TEXT PRIMARY KEY REFERENCES registrations(id), packet_sha TEXT NOT NULL,
    approved INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attempts(id TEXT NOT NULL REFERENCES inspections(id), number INTEGER NOT NULL,
    started INTEGER NOT NULL, PRIMARY KEY(id, number));
CREATE TABLE IF NOT EXISTS findings(id TEXT PRIMARY KEY REFERENCES inspections(id), body TEXT NOT NULL);
'''


def _implementation():
    root = Path(__file__).resolve().parent
    files = ('history_alpha.py', 'history_forecast.py', 'history_features.py', 'history_quality.py', 'history_inputs.py')
    return digest([[name, sha256((root / name).read_bytes()).hexdigest()] for name in files])


def plan(start, bar_source, book_source, review_reference):
    if (type(start) is not int or start < 1798761600 or start % DAY or
            not all(isinstance(value, str) and NAME.fullmatch(value)
                    for value in (bar_source, book_source, review_reference)) or bar_source == book_source):
        raise ValueError('fresh research requires a 2027-or-later UTC day after the December campaign, two source identities and a review reference')
    fit_stop = start + FIT
    test_start = fit_stop + EMBARGO
    return dict(version=VERSION, implementation=_implementation(), notes=diagnosis.REPORTED_ID,
                bar_source=bar_source, book_source=book_source, review_reference=review_reference,
                universe=list(SYMBOLS), start=start, fit_stop=fit_stop, test_start=test_start,
                stop=test_start + TEST, horizon_seconds=HORIZON, warmup_bars=WARMUP,
                variants=['price', 'price_flow', 'price_flow_book'], costs_bps=list(quality.SCENARIOS),
                closed_sample_policy='single_approved_packet_after_window', family_size=4,
                preregistered_event_tests=['flow_vs_price_mse', 'flow_vs_price_stress_brier',
                                           'book_vs_flow_mse', 'book_vs_flow_stress_brier'],
                scope='research_only_unvalidated', policy=quality.policy())


@contextmanager
def store(path, create=False):
    resolved = path.resolve()
    if path.is_symlink() or any(resolved.is_relative_to(root) for root in (
            '/srv', '/var/lib/phoenix', '/var/lib/phoenix-future', '/var/lib/phoenix-paper-supervisor',
            '/var/lib/phoenix-dist-fetch')):
        raise ValueError('use a separate non-symlink alpha registry')
    mode = 'rwc' if create else 'rw'
    with closing(sqlite3.connect(resolved.as_uri() + '?mode=' + mode, uri=True, timeout=10)) as connection:
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.execute('PRAGMA foreign_keys=ON')
        current = connection.execute('PRAGMA application_id').fetchone()[0]
        if create and current == 0 and not connection.execute('SELECT 1 FROM sqlite_master').fetchone():
            connection.executescript(SCHEMA)
            for table in ('registrations', 'inspections', 'attempts', 'findings'):
                for verb in ('UPDATE', 'DELETE'):
                    connection.execute(f'''CREATE TRIGGER IF NOT EXISTS {table}_no_{verb.lower()} BEFORE {verb}
                        ON {table} BEGIN SELECT RAISE(ABORT,'alpha evidence is immutable'); END''')
            connection.execute(f'PRAGMA application_id={APP_ID}')
        elif current != APP_ID:
            raise ValueError('use a physically separate alpha registry')
        yield connection


def _validate_manifest(manifest):
    if not isinstance(manifest, dict) or not {'start', 'bar_source', 'book_source', 'review_reference'} <= manifest.keys():
        raise ValueError('incomplete alpha manifest')
    canonical = plan(*(manifest[key] for key in ('start', 'bar_source', 'book_source', 'review_reference')))
    if encode(manifest) != encode(canonical):
        raise ValueError('alpha manifest differs from the fixed study or evaluator')


def register(registry, manifest, approved_sha, *, now):
    _validate_manifest(manifest)
    identity = digest(manifest)
    if identity != approved_sha:
        raise ValueError('manifest does not match the separately approved SHA-256')
    with store(registry, create=True) as connection, connection:
        connection.execute('BEGIN IMMEDIATE')
        if connection.execute('SELECT 1 FROM registrations WHERE id=?', (identity,)).fetchone():
            return identity
        if now >= manifest['start']:
            raise ValueError('prospective registration must precede fitting data')
        if connection.execute('SELECT 1 FROM registrations WHERE start<? AND stop>?',
                              (manifest['stop'], manifest['start'])).fetchone():
            raise ValueError('fresh registration overlaps a reserved period')
        connection.execute('INSERT INTO registrations VALUES(?,?,?,?,?)',
                           (identity, manifest['start'], manifest['stop'], now, encode(manifest)))
    return identity


def _number(value):
    return type(value) in (int, float) and abs(value) <= 10**15 and isfinite(value)


def _clock(value):
    return type(value) is int and value >= 0


def _bar(row, expected):
    if (not isinstance(row, list) or len(row) != 10 or not all(_number(value) for value in row)
            or not _clock(row[0]) or row[0] != expected or not _clock(row[1])
            or row[1] < expected + SPAN):
        raise ValueError('invalid or misaligned source bar clock')
    _, _, opening, high, low, close, volume, trades, bought, disputed = row
    if not (0 < low <= min(opening, close) <= max(opening, close) <= high
            and 0 <= bought <= volume and type(trades) is int and trades >= 0 and disputed == 0):
        raise ValueError('invalid source OHLCV or disputed row')


@dataclass(frozen=True, slots=True)
class Episode:
    symbol: str
    decision: int
    entry: int
    settled: int
    momentum: int | None
    flow: int | None
    book: int | None
    path: tuple
    actual: float | None
    bar_receipt: str
    book_receipt: str | None


def _episode(row, manifest):
    if not isinstance(row, dict) or set(row) != RECEIPT_FIELDS:
        raise ValueError('unexpected episode fields')
    decision, symbol = row['decision'], row['symbol']
    if (not _clock(decision) or symbol not in SYMBOLS
            or not manifest['start'] <= decision < manifest['stop']
            or (decision + SPAN) % HORIZON):
        raise ValueError('episode lies outside the approved decision lattice')
    if (row['bar_source'] != manifest['bar_source'] or row['book_source'] != manifest['book_source']
            or not isinstance(row['bar_receipt'], str) or not HEX.fullmatch(row['bar_receipt'])):
        raise ValueError('episode source or bar receipt is outside the approved contract')
    entry = decision + SPAN
    settled = entry + HORIZON
    momentum = flow = book = None
    history = row['warmup']
    if not isinstance(history, list) or len(history) != WARMUP:
        raise ValueError('warm-up requires explicitly located bar slots')
    # A completed bar gets one more five-minute slot to arrive before the decision.
    for i, bar in enumerate(history):
        if bar is not None:
            stamp = decision - (WARMUP + 1 - i) * SPAN
            if stamp < manifest['start']:
                raise ValueError('warm-up bar crosses the approved data boundary')
            _bar(bar, stamp)
    if all(bar is not None and bar[1] <= decision for bar in history):
        recent = history[-12:]
        change = 10_000 * (recent[-1][5] / recent[0][2] - 1)
        momentum = 1 if change >= 25 else -1 if change <= -25 else 0
        total = sum(bar[6] for bar in recent)
        before = sum(bar[7] for bar in history[:12])
        activity = sum(bar[7] for bar in recent)
        if total > 0 and before > 0:
            share = sum(bar[8] for bar in recent) / total
            flow = (1 if share >= .63 else -1 if share <= .37 else 0) if activity >= 1.25 * before else 0
    quote = row['quote']
    if quote is None:
        if row['book_receipt'] is not None:
            raise ValueError('quote receipt supplied without a quote')
    else:
        if (not isinstance(row['book_receipt'], str) or not HEX.fullmatch(row['book_receipt'])
                or not isinstance(quote, list) or len(quote) != 6 or not all(_number(value) for value in quote)):
            raise ValueError('invalid quote or receipt')
        event, received, bid, ask, bids, asks = quote
        if not (_clock(event) and _clock(received) and event <= received and 0 < bid <= ask and min(bids, asks) > 0):
            raise ValueError('invalid quote clock or book')
        if decision - SPAN <= event <= received <= decision and 20_000 * (ask - bid) / (ask + bid) <= 20:
            tilt = bids / (bids + asks)
            book = 1 if tilt >= .65 else -1 if tilt <= .35 else 0
    target = row['target']
    if not isinstance(target, list) or len(target) != HORIZON // SPAN:
        raise ValueError('target requires explicitly located bar slots')
    for i, bar in enumerate(target):
        if bar is not None:
            stamp = entry + i * SPAN
            if stamp >= manifest['stop']:
                raise ValueError('target bar crosses the approved data boundary')
            _bar(bar, stamp)
    path = tuple((bar[0], bar[2], bar[5]) for bar in target) if (
        settled < manifest['stop'] and all(bar is not None and bar[1] <= settled + EMBARGO for bar in target)) else ()
    actual = 10_000 * (path[-1][2] / path[0][1] - 1) if path else None
    return Episode(symbol, decision, entry, settled, momentum, flow, book, path, actual,
                   row['bar_receipt'], row['book_receipt'])


def _packet(path, expected, manifest):
    # Read and hash the same byte stream. The independently reviewed export binds raw receipt IDs.
    rows, previous, hasher = [], None, sha256()
    last_paths = {}
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError('alpha input must be a regular, bounded packet')
        while raw := source.readline(24 * 1024 + 1):
            if len(raw) > 24 * 1024 or len(rows) >= (FIT + EMBARGO + TEST) * len(SYMBOLS) // HORIZON:
                raise ValueError('alpha input exceeds the frozen packet bound')
            hasher.update(raw)
            raw_item = json.loads(raw)
            item = _episode(raw_item, manifest)
            key = item.decision, item.symbol
            if previous is not None and key <= previous:
                raise ValueError('unordered or duplicate alpha decision')
            past_entry, past_path = last_paths.get(item.symbol, (0, ()))
            for i, bar in enumerate(raw_item['warmup']):
                stamp = item.decision - (WARMUP + 1 - i) * SPAN
                relative = (stamp - past_entry) // SPAN
                if 0 <= relative < len(past_path) and past_path[relative] != bar:
                    raise ValueError('reused warm-up bar conflicts with an earlier target receipt')
            last_paths[item.symbol] = item.entry, raw_item['target']
            previous = key
            rows.append(item)
    if not rows or hasher.hexdigest() != expected:
        raise ValueError('alpha input does not match the independently pinned packet')
    return rows


def _forecast_table(fitting):
    """Empirical means and cost-cover frequencies, partially pooled toward matched controls."""
    groups = defaultdict(list)
    for row in fitting:
        keys = [('asset', row.symbol), ('price', row.symbol, row.momentum)]
        if row.flow:
            keys.append(('flow', row.symbol, row.momentum, row.flow))
        if row.book:
            keys.append(('book', row.symbol, row.momentum, row.flow, row.book))
        for key in keys:
            groups[key].append(row.actual)
    estimates = {}
    for key, returns in groups.items():
        gross = np.asarray(returns)
        estimates[key] = (len(gross), np.array([gross.sum(), (stats.net(gross, 20) > 0).sum(),
                                              (stats.net(gross, 40) > 0).sum()]))
    return estimates


def _predictions(row, table):
    default = np.array([0.0, .5, .5])

    def shrink(key, prior):
        count, totals = table.get(key, (0, None))
        return (totals + SHRINKAGE * prior) / (count + SHRINKAGE) if count >= MIN_CELL else prior

    historical = shrink(('asset', row.symbol), default)
    price = shrink(('price', row.symbol, row.momentum), historical)
    flow = shrink(('flow', row.symbol, row.momentum, row.flow), price) if row.flow else price
    book = shrink(('book', row.symbol, row.momentum, row.flow, row.book), flow) if row.book else flow
    return price, flow, book


def _replay(rows, predictions, candidates, boundary):
    by_symbol = {symbol: [] for symbol in SYMBOLS}
    chosen = {}
    for i, (row, forecast) in enumerate(zip(rows, predictions, strict=True)):
        value = stats.net(forecast[0], 40)
        if candidates[i] and value > 0 and forecast[2] >= .60:
            score = value * forecast[2]
            incumbent = chosen.get(row.entry)
            if incumbent is None or score > incumbent[1]:
                chosen[row.entry] = i, score
    selected, missing = {i for i, _ in chosen.values()}, 0
    for i, row in enumerate(rows):
        if row.actual is None:
            missing += i in selected
        elif not row.decision < boundary <= row.settled:
            half = 'earlier' if row.entry < boundary else 'later'
            by_symbol[row.symbol].append((row.entry, '', half, '', i in selected, False, row.actual, row.path, SPAN))
    return quality.assess(by_symbol, quality.policy(), 'alpha'), missing


def _measure(rows, manifest):
    fit = [row for row in rows if row.settled < manifest['fit_stop'] and row.momentum is not None
           and row.flow is not None and row.book is not None and row.actual is not None]
    candidates = [row for row in rows if row.decision >= manifest['test_start'] and row.settled < manifest['stop']]
    test = [row for row in candidates if row.momentum is not None and row.flow is not None and row.book is not None]
    diagnostics = dict(fitting=len(fit), test_lattice=(TEST // HORIZON) * len(SYMBOLS),
                       received_test=len(candidates), matched_test=len(test),
                       matched_with_outcomes=sum(row.actual is not None for row in test),
                       unavailable_book=sum(row.book is None for row in candidates),
                       unavailable_flow=sum(row.flow is None for row in candidates))
    if not test or len(fit) < 4 * MIN_CELL:
        return dict(status='inconclusive', diagnostics=diagnostics,
                    next_question='Establish timely matched source and outcome coverage before testing predictive value.')
    table = _forecast_table(fit)
    predictions = np.array([_predictions(row, table) for row in test])
    observed = np.array([row.actual if row.actual is not None else np.nan for row in test])
    clock = np.array([row.decision for row in test], dtype=int)
    encoded = []
    calendar = manifest['test_start'], manifest['stop']
    midpoint = sum(calendar) // 2
    for method, event, model, control in (('flow', 'flow', 1, 0), ('book', 'book', 2, 1)):
        anchors = np.array([getattr(row, event) != 0 for row in test])
        paired = anchors & np.isfinite(observed)
        y = observed[paired]
        fitted = predictions[paired, model]
        matched = predictions[paired, control]
        stressed = stats.net(y, 40) > 0
        tests = dict(
            mse=stats.contrast(clock[paired], (matched[:, 0] - y)**2 - (fitted[:, 0] - y)**2,
                               calendar=calendar, family=manifest['family_size']),
            stress_brier=stats.contrast(clock[paired], (matched[:, 2] - stressed)**2 - (fitted[:, 2] - stressed)**2,
                                        calendar=calendar, family=manifest['family_size']),
        )
        gate, unknown_selected = _replay(test, predictions[:, model], anchors, midpoint)
        early_count = sum(clock[paired] < midpoint)
        half_support = min(early_count, len(y) - early_count)
        sufficient = all(item['adjusted_p'] is not None for item in tests.values()) and half_support >= 20
        improves = sufficient and all(item['adjusted_p'] <= .05 for item in tests.values())
        beats_zero = len(y) and ((fitted[:, 0] - y)**2).mean() < (y**2).mean()
        disposition = ('inconclusive' if not sufficient or unknown_selected else
                       'rejected' if not improves or not beats_zero or not gate['passed'] else 'exploratory_candidate')
        calibration = {str(cost): dict(n=len(y), mean_predicted=float(fitted[:, i].mean()),
                                       cover_rate=float((stats.net(y, cost) > 0).mean()),
                                       brier=float(((fitted[:, i] - (stats.net(y, cost) > 0))**2).mean()))
                       for i, cost in ((1, 20), (2, 40))} if len(y) else {}
        encoded.append(dict(event=method, eligible=int(anchors.sum()), settled=len(y),
                            baseline_zero_rmse_bps=float(np.sqrt((y**2).mean())) if len(y) else None,
                            forecast_rmse_bps=float(np.sqrt(((fitted[:, 0] - y)**2).mean())) if len(y) else None,
                            tests=tests, calibration=calibration, cash=gate, beats_zero=bool(beats_zero),
                            missing_selected_outcomes=unknown_selected,
                            status=disposition))
    status = ('exploratory_candidate' if any(row['status'] == 'exploratory_candidate' for row in encoded) else
              'rejected' if any(row['status'] == 'rejected' for row in encoded) else 'inconclusive')
    if any(row['status'] == 'exploratory_candidate' for row in encoded):
        question = 'Can the same frozen event survive a new independent window with measured execution frictions?'
    elif any(row['status'] == 'inconclusive' for row in encoded):
        question = 'Which source gaps or rare events prevented matched evaluation, and can collection improve before a new study?'
    elif any(row['tests']['mse']['adjusted_p'] <= .05 for row in encoded):
        question = 'Does incremental prediction survive actual executable costs on fresh evidence, including abstention?'
    else:
        question = 'Does a separately approved information source add evidence beyond price, flow and book pressure?'
    receipts = [
        dict(symbol=row.symbol, decision=row.decision, entry=row.entry, settlement=row.settled,
             price_bin=row.momentum, flow=row.flow, book=row.book, actual_gross_bps=row.actual,
             bar_receipt=row.bar_receipt, book_receipt=row.book_receipt,
             forecasts=dict(zip(('price', 'price_flow', 'price_flow_book'), predictions[i].tolist(), strict=True)))
        for i, row in enumerate(test)
    ]
    return dict(status=status, diagnostics=diagnostics, event_tests=encoded, next_question=question,
                receipt_columns=['gross_bps', 'cost_cover_p20', 'cost_cover_p40'], forecast_receipts=receipts)


def run(registry, registration, packet, packet_sha, *, now):
    if not isinstance(packet_sha, str) or not HEX.fullmatch(packet_sha):
        raise ValueError('an independently approved packet SHA-256 is required')
    with store(registry) as connection:
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            registered = connection.execute('SELECT body FROM registrations WHERE id=?', (registration,)).fetchone()
            if registered is None:
                raise ValueError('alpha study was not registered')
            manifest = json.loads(registered[0])
            _validate_manifest(manifest)
            if digest(manifest) != registration or now < manifest['stop'] + EMBARGO:
                raise ValueError('alpha study identity changed or its full test window has not settled')
            previous = connection.execute('SELECT packet_sha FROM inspections WHERE id=?', (registration,)).fetchone()
            if previous is not None and previous[0] != packet_sha:
                raise ValueError('this fresh partition was consumed against a different packet')
            terminal = connection.execute('SELECT body FROM findings WHERE id=?', (registration,)).fetchone()
            if terminal is not None:
                return json.loads(terminal[0])
            connection.execute('INSERT OR IGNORE INTO inspections VALUES(?,?,?)', (registration, packet_sha, now))
            attempt, = connection.execute('SELECT count(*) FROM attempts WHERE id=?', (registration,)).fetchone()
            if attempt >= MAX_ATTEMPTS:
                raise ValueError('alpha study attempt limit exhausted')
            connection.execute('INSERT INTO attempts VALUES(?,?,?)', (registration, attempt + 1, now))
        result = _measure(_packet(packet, packet_sha, manifest), manifest)
        result.update(registration=registration, input_sha256=packet_sha, evidence='fresh_research_unvalidated',
                      authorization='none', historical_benchmark_ref=diagnosis.REPORTED_ID)
        serialized = encode(result)
        with connection:
            connection.execute('INSERT INTO findings VALUES(?,?)', (registration, serialized))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    draft = commands.add_parser('draft')
    draft.add_argument('start', type=int, help='Unix UTC timestamp at midnight')
    draft.add_argument('bar_source')
    draft.add_argument('book_source')
    draft.add_argument('review_reference')
    approve = commands.add_parser('register')
    approve.add_argument('registry', type=Path)
    approve.add_argument('manifest', type=Path)
    approve.add_argument('approved_manifest_sha')
    evaluate = commands.add_parser('evaluate')
    evaluate.add_argument('registry', type=Path)
    evaluate.add_argument('registration')
    evaluate.add_argument('packet', type=Path)
    evaluate.add_argument('approved_packet_sha')
    evaluate.add_argument('historical_ledger', type=Path)
    args = parser.parse_args()
    try:
        os.umask(0o077)
        now = int(time.time())
        if args.operation == 'draft':
            manifest = plan(args.start, args.bar_source, args.book_source, args.review_reference)
            result = dict(manifest=manifest, review_digest=digest(manifest), state='draft_unregistered')
        elif args.operation == 'register':
            with args.manifest.open('rb') as file:
                raw = file.read(8192)
                if file.read(1):
                    raise ValueError('alpha manifest is oversized')
            identity = register(args.registry, json.loads(raw), args.approved_manifest_sha, now=now)
            result = dict(id=identity, state='research_registered')
        else:
            from history_sandbox import storage

            with storage(args.historical_ledger) as connection:
                if diagnosis.benchmark(connection) is None:
                    raise ValueError('freeze the examined sandbox before running fresh research')
            with args.historical_ledger.with_suffix('.worker.lock').open('a+b') as worker:
                fcntl.flock(worker, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = run(args.registry, args.registration, args.packet, args.approved_packet_sha, now=now)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f'Alpha study blocked: {error}\n')
    print(encode(result))


if __name__ == '__main__':
    main()
