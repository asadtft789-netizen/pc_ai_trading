"""Bar-only historical discovery with a separate signed review and immutable ledger."""
import argparse
from bisect import bisect_right
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess

import history_alpha as prospective
import history_archive as archive
import history_discovery as engine
import history_discovery_inputs as inputs
import history_discovery_search as search
from history_inputs import SPAN, SYMBOLS, digest, encode

VERSION = 'historical-development-discovery-v1'
DB_NAME = 'alpha-historical.sqlite'
NAMES = tuple(name for name in inputs.FEATURES if inputs.MECHANISMS[name] != 'liquidity')


def implementation():
    return digest([VERSION, engine.implementation(),
                   sha256(Path(__file__).read_bytes()).hexdigest(),
                   sha256(Path(archive.__file__).read_bytes()).hexdigest()])


def _review(review, plan_signature, receipt_signature):
    if (not isinstance(review, dict) or set(review) != archive.REVIEW_FIELDS or review['version'] != archive.REVIEW
            or review['family'] != archive.FAMILY or review['clock'] != archive.CLOCK
            or not inputs._name(review['receipt_reviewer']) or not inputs._pin(review['packet_sha256'])):
        raise ValueError('expected an independently reviewed historical bar-only packet')
    plan = review['plan']
    rights = archive.approve_plan(plan, plan_signature)
    provenance = archive.verify_signature(review, receipt_signature, review['receipt_reviewer'], archive.REVIEW_NAMESPACE)
    archive._catalog(review['catalog'], plan)
    windows = {'all': (plan['start'], plan['stop']), **inputs.calendar(plan['start'])}
    counts = review['coverage']
    if not isinstance(counts, dict) or set(counts) != set(windows):
        raise ValueError('independent review lacks coverage for all partitions')
    for phase, (start, stop) in windows.items():
        items = counts[phase]
        if not isinstance(items, dict) or set(items) != set(SYMBOLS):
            raise ValueError('independent review lacks both spot markets')
        for item in items.values():
            if (not isinstance(item, dict) or set(item) != {'expected', 'present'}
                    or item['expected'] != (stop - start) // SPAN or type(item['present']) is not int
                    or not 0 <= item['present'] <= item['expected']):
                raise ValueError('invalid historical coverage review')
    return dict(version=VERSION, review=review, review_id=digest(review),
                signatures=dict(acquisition=plan_signature.decode('ascii'), receipt=receipt_signature.decode('ascii'),
                                acquisition_trust_sha256=rights, receipt_trust_sha256=provenance),
                provenance=dict(origin='historical_reviewed', availability=archive.CLOCK))


def register(path, review, acquisition_signature, receipt_signature):
    body = _review(review, acquisition_signature, receipt_signature)
    plan = review['plan']
    identity = digest(body)
    with inputs.protection(plan, plan['stop']) as binding, engine.store(path, create=True) as connection, connection:
        connection.execute('BEGIN IMMEDIATE')
        prior = connection.execute('''SELECT id,review,protected_device,protected_inode FROM datasets
            WHERE json_extract(review,'$.review_id')=?''', (body['review_id'],)).fetchone()
        if prior:
            if json.loads(prior[1])['review'] != review or prior[2:] != binding:
                raise ValueError('existing historical registration differs from the protected review')
            return prior[0]
        for stored, in connection.execute('SELECT review FROM datasets'):
            if json.loads(stored).get('version') != VERSION:
                raise ValueError('use a dedicated historical development registry')
        if connection.execute('SELECT 1 FROM datasets WHERE start<? AND stop>?', (plan['stop'], plan['start'])).fetchone():
            raise ValueError('historical window overlaps an already registered development window')
        connection.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?)',
                           (identity, plan['start'], plan['stop'], encode(body), *binding))
    return identity


def _dataset(connection, identity):
    body, _, binding = engine._dataset(connection, identity)
    if body.get('version') != VERSION or digest(body['review']) != body['review_id']:
        raise ValueError('historical dataset identity changed')
    review = body['review']
    return review, review['plan'], binding


def _bars(packet, review):
    source = {symbol: [] for symbol in SYMBOLS}
    for item in archive._catalog(review['catalog'], review['plan']):
        source[item['symbol']].append(item)
    first = {symbol: [item['start'] for item in items] for symbol, items in source.items()}
    hasher = sha256()
    previous = None
    with inputs._regular(packet) as handle:
        for raw in iter(lambda: handle.readline(1025), b''):
            if len(raw) > 1024:
                raise ValueError('historical bar exceeds packet row bound')
            hasher.update(raw)
            row = inputs.parse(raw)
            if not isinstance(row, list) or len(row) != 10 or row[0] not in SYMBOLS or type(row[1]) is not int:
                raise ValueError('expected historical bar-only packet with no receipt-time or book fields')
            symbol, stamp, *fields, receipt = row
            position = bisect_right(first[symbol], stamp) - 1
            item = source[symbol][position] if position >= 0 else None
            key = symbol, stamp
            if (not item or stamp >= item['stop'] or stamp % SPAN or receipt != item['sha256']
                    or (previous is not None and key <= previous)):
                raise ValueError('historical bar belongs to an unapproved object or is duplicated')
            archive.validate_bar(fields)
            previous = key
            yield row
    if previous is None or hasher.hexdigest() != review['packet_sha256']:
        raise ValueError('historical packet bytes differ from the signed receipt review')


def _episode(connection, symbol, decision):
    entry = decision + SPAN
    first = decision - (prospective.WARMUP + 1) * SPAN
    settled = entry + prospective.HORIZON
    rows = connection.execute('''SELECT stamp,o,h,l,c,v,n,taker,archive_sha FROM bars
        WHERE symbol=? AND stamp>=? AND stamp<? ORDER BY stamp''', (symbol, first, settled)).fetchall()
    warmup, target, sources = [], [], set()
    for t, o, h, low, c, v, n, b, raw_pin in rows:
        sources.add(raw_pin)
        if t < decision - SPAN:
            # The venue interval ended before the embargo. Its receipt clock is unknown.
            warmup.append((t, None, o, h, low, c, v, n, b, 0))
        elif t >= entry:
            target.append((t, o, c))
    timely_proxy = len(warmup) == prospective.WARMUP
    path = tuple(target) if len(target) == prospective.HORIZON // SPAN else ()
    actual = 10_000 * (path[-1][2] / path[0][1] - 1) if path else None
    receipt = digest([archive.CLOCK, symbol, decision, sorted(sources)])
    event = prospective.Episode(symbol, decision, entry, settled, 0 if timely_proxy else None, None, None,
                                path, actual, receipt, None)
    return event, inputs._features({'warmup': warmup}, event)


def _observations(connection, plan):
    for phase, (start, stop) in inputs.calendar(plan['start']).items():
        for decision in range(start + prospective.HORIZON - SPAN, stop - prospective.HORIZON - SPAN,
                              prospective.HORIZON):
            batch = [_episode(connection, symbol, decision) for symbol in SYMBOLS]
            yield from inputs._observations(batch, {phase: (start, stop)})


def ingest(path, identity, packet):
    with engine.store(path) as connection:
        review, plan, binding = _dataset(connection, identity)
        with inputs.protection(plan, plan['stop'], binding), connection:
            connection.execute('BEGIN IMMEDIATE')
            previous = connection.execute('SELECT counts FROM imports WHERE dataset=?', (identity,)).fetchone()
            if previous:
                return json.loads(previous[0])
            connection.execute(archive.BAR_TABLE)
            connection.executemany('INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?)', _bars(packet, review))
            actual = archive.coverage(connection, plan)
            if actual != review['coverage']:
                raise ValueError('observed bar coverage differs from independent review')
            connection.executemany('INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                                   ((identity, *row) for row in _observations(connection, plan)))
            settled = dict(connection.execute('SELECT phase,count(actual) FROM observations WHERE dataset=? GROUP BY phase',
                                              (identity,)))
            if set(settled) != {'fit', 'screen', 'assessment'} or min(settled.values()) < 48:
                raise ValueError('historical data lacks settled support in an isolated partition')
            connection.execute('INSERT INTO imports VALUES(?,?)', (identity, encode(settled)))
            return settled


def start(path, dataset, hypotheses=engine.MAX_HYPOTHESES, family=engine.MAX_FINALISTS):
    if not 1 <= hypotheses <= engine.MAX_HYPOTHESES or not 1 <= family <= engine.MAX_FINALISTS:
        raise ValueError('choose a bounded historical search and assessment family')
    code = implementation()
    campaign = digest([VERSION, dataset, hypotheses, family, code])
    with engine.store(path) as connection:
        _, plan, binding = _dataset(connection, dataset)
        with inputs.protection(plan, plan['stop'], binding), connection:
            connection.execute('BEGIN IMMEDIATE')
            existing = connection.execute('SELECT id FROM campaigns WHERE dataset=?', (dataset,)).fetchone()
            if existing and existing[0] != campaign:
                raise ValueError('the historical partition already has a search registration')
            connection.execute('INSERT OR IGNORE INTO campaigns VALUES(?,?,?,?,?)',
                               (campaign, dataset, hypotheses, family, code))
    return campaign


def _plans(seen, leaders, sparse, capacity):
    rows = []

    def add(terms, reason, parent=None):
        key = tuple(sorted(terms))
        if len(rows) < capacity and key not in seen:
            seen.add(key)
            rows.append((key, reason, parent))

    for name in NAMES:
        for side, rank in (('high', 60), ('low', 40)):
            add(((name, side, rank),), 'bar_mechanism_seed')
    if rows:
        return rows
    for row in sparse:
        name, side, rank = row['terms'][0]
        add(((name, side, 40 if side == 'high' else 60),), 'bar_support_repair', row['id'])
    for row in leaders:
        terms = row['terms']
        for index, (name, side, rank) in enumerate(terms):
            for candidate in sorted(search.Q, key=lambda value: abs(value - rank)):
                add((*terms[:index], (name, side, candidate), *terms[index + 1:]),
                    'bar_threshold_refinement', row['id'])
        if len(terms) < 3:
            used = {inputs.MECHANISMS[item[0]] for item in terms}
            for name in NAMES:
                if inputs.MECHANISMS[name] not in used:
                    for side in ('high', 'low'):
                        for rank in (40, 60, 20, 80, 10, 90, 30, 70, 50, 95):
                            add((*terms, (name, side, rank)), 'bar_mechanism_confirmation', row['id'])
        if len(rows) >= capacity:
            break
    return rows


def _reserve(connection, campaign, limit, family):
    with connection:
        connection.execute('BEGIN IMMEDIATE')
        waiting = connection.execute('''SELECT batch FROM hypotheses h WHERE campaign=? AND NOT EXISTS
            (SELECT 1 FROM screens WHERE hypothesis=h.id) ORDER BY slot LIMIT 1''', (campaign,)).fetchone()
        if waiting:
            return waiting[0]
        seen = {tuple(map(tuple, json.loads(value))) for value, in connection.execute(
            'SELECT terms FROM hypotheses WHERE campaign=?', (campaign,))}
        count = len(seen)
        recent = connection.execute('''SELECT max(s.status='screen_pass') FROM hypotheses h
            JOIN screens s ON s.hypothesis=h.id WHERE h.campaign=? GROUP BY h.batch
            ORDER BY h.batch DESC LIMIT ?''', (campaign, engine.PLATEAU_BATCHES)).fetchall()
        if count == limit or recent == [(0,)] * engine.PLATEAU_BATCHES:
            engine._freeze(connection, campaign, family,
                           'hypothesis_budget_exhausted' if count == limit else 'screen_evidence_plateau')
            return None
        sparse = engine._rank(connection, campaign, 'sparse', arity=1, limit=12)
        leaders = {item['id']: item for item in (
            *engine._rank(connection, campaign, 'screen_pass', arity=1, limit=100),
            *engine._rank(connection, campaign, 'screen_pass', arity=2, limit=48),
            *engine._rank(connection, campaign, 'screen_pass', limit=32))}
        plans = _plans(seen, list(leaders.values()), sparse, min(engine.SCREEN_BATCH, limit - count))
        if not plans:
            engine._freeze(connection, campaign, family, 'useful_bar_directions_exhausted')
            return None
        batch = 1 + engine._count(connection, 'SELECT count(*) FROM batches WHERE campaign=?', (campaign,))
        connection.execute('INSERT INTO batches VALUES(?,?)', (campaign, batch))
        connection.executemany('INSERT INTO hypotheses VALUES(?,?,?,?,?,?,?)',
                               ((search.identity(campaign, terms), campaign, batch, count + slot,
                                 encode(terms), reason, parent)
                                for slot, (terms, reason, parent) in enumerate(plans, 1)))
        return batch


def work(path):
    with engine.store(path) as connection:
        job = connection.execute('''SELECT id,dataset,hypothesis_limit,family,implementation FROM campaigns
            WHERE NOT EXISTS (SELECT 1 FROM stops WHERE campaign=campaigns.id) ORDER BY rowid LIMIT 1''').fetchone()
        if not job:
            return dict(state='idle')
        campaign, dataset, limit, family, code = job
        if implementation() != code:
            raise ValueError('release differs from the frozen historical bar-only evaluator')
        _, plan, binding = _dataset(connection, dataset)
        splits = inputs.calendar(plan['start'])
        with inputs.protection(plan, plan['stop'], binding):
            if connection.execute('SELECT 1 FROM slates WHERE campaign=?', (campaign,)).fetchone():
                state = engine._assess(connection, campaign, dataset, splits['assessment'], family)
            else:
                batch = _reserve(connection, campaign, limit, family)
                state = ('assessment_slate_frozen' if batch is None else
                         engine._screen(connection, campaign, dataset, batch, sum(splits['screen']) // 2))
        return dict(state=state, campaign=campaign)


def locked(historical_ledger, action, *args):
    from history_sandbox import diagnosis, storage

    with storage(historical_ledger) as connection:
        if diagnosis.benchmark(connection) is None:
            raise ValueError('freeze the examined 2025 sandbox before archive work')
    with historical_ledger.with_suffix('.worker.lock').open('a+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(state='worker_busy')
        return action(*args)


def report(path, campaign):
    result = engine.report(path, campaign)
    with engine.store(path, read_only=True) as connection:
        review, _, _ = _dataset(connection, result['dataset'])
    return dict(result, family=archive.FAMILY, clock=archive.CLOCK, receipt_clock='unavailable',
                scope='historical_development_exploratory', coverage=review['coverage'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    step = commands.add_parser('register')
    step.add_argument('registry', type=Path)
    step.add_argument('review', type=Path)
    step.add_argument('plan_signature', type=Path)
    step.add_argument('receipt_signature', type=Path)
    step = commands.add_parser('ingest')
    step.add_argument('registry', type=Path)
    step.add_argument('dataset')
    step.add_argument('packet', type=Path)
    step.add_argument('historical_ledger', type=Path)
    step = commands.add_parser('start')
    step.add_argument('registry', type=Path)
    step.add_argument('dataset')
    step.add_argument('--hypotheses', type=int, default=engine.MAX_HYPOTHESES)
    step.add_argument('--family', type=int, default=engine.MAX_FINALISTS)
    step = commands.add_parser('report')
    step.add_argument('registry', type=Path)
    step.add_argument('campaign')
    step = commands.add_parser('tick')
    step.add_argument('registry', type=Path)
    step.add_argument('historical_ledger', type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.command == 'register':
            result = dict(dataset=register(args.registry, archive.read(args.review),
                                           archive._bytes(args.plan_signature, 8192),
                                           archive._bytes(args.receipt_signature, 8192)))
        elif args.command == 'ingest':
            result = locked(args.historical_ledger, ingest, args.registry, args.dataset, args.packet)
        elif args.command == 'start':
            result = dict(campaign=start(args.registry, args.dataset, args.hypotheses, args.family))
        elif args.command == 'tick':
            result = locked(args.historical_ledger, work, args.registry)
        else:
            result = report(args.registry, args.campaign)
    except (OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        parser.exit(2, f'Historical development blocked: {error}\n')
    print(encode(result))


if __name__ == '__main__':
    main()
