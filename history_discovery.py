"""Durable, development-only Phoenix alpha discovery worker and registry."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from history_inputs import digest, encode

VERSION = 'scalable-alpha-discovery-v1'
APP_ID = 0x50484431
DB_NAME = 'alpha-discovery.sqlite'
MAX_HYPOTHESES, MAX_FINALISTS, SCREEN_BATCH, MAX_ATTEMPTS = 10_000, 32, 128, 3
PLATEAU_BATCHES = 4
SCHEMA = {
    'datasets': '''id TEXT PRIMARY KEY, start INTEGER NOT NULL, stop INTEGER NOT NULL, review TEXT NOT NULL,
        protected_device INTEGER NOT NULL, protected_inode INTEGER NOT NULL''',
    'imports': 'dataset TEXT PRIMARY KEY REFERENCES datasets(id), counts TEXT NOT NULL',
    'observations': '''dataset TEXT REFERENCES datasets(id), phase TEXT, decision INTEGER, symbol TEXT,
        entry INTEGER, settled INTEGER, actual REAL, features TEXT, path TEXT, bar_receipt TEXT, book_receipt TEXT,
        PRIMARY KEY(dataset,phase,decision,symbol)''',
    'campaigns': '''id TEXT PRIMARY KEY, dataset TEXT NOT NULL UNIQUE REFERENCES imports(dataset),
        hypothesis_limit INTEGER NOT NULL CHECK(hypothesis_limit BETWEEN 1 AND 10000),
        family INTEGER NOT NULL CHECK(family BETWEEN 1 AND 32), implementation TEXT NOT NULL''',
    'batches': 'campaign TEXT REFERENCES campaigns(id), batch INTEGER, PRIMARY KEY(campaign,batch)',
    'hypotheses': '''id TEXT PRIMARY KEY, campaign TEXT NOT NULL, batch INTEGER NOT NULL, slot INTEGER NOT NULL,
        terms TEXT NOT NULL, reason TEXT NOT NULL, parent TEXT REFERENCES hypotheses(id),
        UNIQUE(campaign,slot), UNIQUE(campaign,terms), FOREIGN KEY(campaign,batch) REFERENCES batches(campaign,batch)''',
    'screen_attempts': '''campaign TEXT, batch INTEGER, attempt INTEGER, PRIMARY KEY(campaign,batch,attempt),
        FOREIGN KEY(campaign,batch) REFERENCES batches(campaign,batch)''',
    'screens': '''hypothesis TEXT PRIMARY KEY REFERENCES hypotheses(id), campaign TEXT NOT NULL REFERENCES campaigns(id),
        signature TEXT NOT NULL, alias_of TEXT REFERENCES screens(hypothesis), status TEXT NOT NULL,
        score REAL, body TEXT NOT NULL''',
    'slates': 'campaign TEXT PRIMARY KEY REFERENCES campaigns(id), reason TEXT NOT NULL, slots INTEGER NOT NULL',
    'finalists': '''campaign TEXT REFERENCES slates(campaign), slot INTEGER, hypothesis TEXT NOT NULL UNIQUE REFERENCES screens(hypothesis),
        PRIMARY KEY(campaign,slot)''',
    'assessment_attempts': '''hypothesis TEXT REFERENCES finalists(hypothesis), attempt INTEGER,
        PRIMARY KEY(hypothesis,attempt)''',
    'experiments': '''hypothesis TEXT PRIMARY KEY REFERENCES finalists(hypothesis), campaign TEXT REFERENCES campaigns(id),
        status TEXT NOT NULL, signature TEXT, body TEXT NOT NULL''',
    'predictions': '''hypothesis TEXT REFERENCES experiments(hypothesis), decision INTEGER, symbol TEXT,
        entry INTEGER, settled INTEGER, signal INTEGER, selected INTEGER, gross_estimate REAL, probability_20 REAL,
        probability_40 REAL, actual REAL, bar_receipt TEXT, book_receipt TEXT, PRIMARY KEY(hypothesis,decision,symbol)''',
    'stops': 'campaign TEXT PRIMARY KEY REFERENCES campaigns(id), reason TEXT NOT NULL',
}


def implementation():
    base = Path(__file__).resolve().parent
    names = ('discovery', 'discovery_inputs', 'discovery_search', 'alpha', 'features', 'forecast', 'quality', 'inputs')
    return digest([[name, sha256((base / f'history_{name}.py').read_bytes()).hexdigest()] for name in names])


@contextmanager
def store(path, *, create=False, read_only=False):
    resolved = path.resolve()
    if path.is_symlink() or any(resolved.is_relative_to(root) for root in (
            '/srv', '/var/lib/phoenix', '/var/lib/phoenix-future', '/var/lib/phoenix-paper-supervisor',
            '/var/lib/phoenix-dist-fetch')):
        raise ValueError('choose a separate, non-symlink development registry')
    mode = 'rwc' if create else 'ro' if read_only else 'rw'
    with closing(sqlite3.connect(resolved.as_uri() + '?mode=' + mode, uri=True, timeout=5)) as connection:
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute('PRAGMA cache_size=-8192')
        connection.execute('PRAGMA temp_store=FILE')
        if create:
            connection.execute('BEGIN IMMEDIATE')
        current = connection.execute('PRAGMA application_id').fetchone()[0]
        if create and current == 0 and not connection.execute('SELECT 1 FROM sqlite_master').fetchone():
            for name, body in SCHEMA.items():
                connection.execute(f'CREATE TABLE {name}({body})')
                for operation in ('UPDATE', 'DELETE'):
                    connection.execute(f'''CREATE TRIGGER no_{operation.lower()}_{name} BEFORE {operation} ON {name}
                        BEGIN SELECT RAISE(ABORT,'discovery evidence is immutable'); END''')
            connection.execute('''CREATE UNIQUE INDEX unique_screen_behavior ON screens(campaign,signature)
                WHERE alias_of IS NULL''')
            connection.execute('CREATE INDEX screening_rank ON screens(campaign,status,score)')
            for child, bound in (('hypotheses', 'hypothesis_limit'), ('finalists', 'family')):
                connection.execute(f'''CREATE TRIGGER bounded_{child} BEFORE INSERT ON {child}
                    WHEN new.slot < 1 OR new.slot > (SELECT {bound} FROM campaigns WHERE id=new.campaign)
                    BEGIN SELECT RAISE(ABORT,'registered search budget exhausted'); END''')
            connection.execute(f'PRAGMA application_id={APP_ID}')
        elif current != APP_ID:
            raise ValueError('use a separate alpha discovery registry')
        if create:
            connection.commit()
        yield connection


def _dataset(connection, identity):
    row = connection.execute('SELECT review,stop,protected_device,protected_inode FROM datasets WHERE id=?',
                             (identity,)).fetchone()
    if row is None:
        raise ValueError('development dataset is not separately registered')
    manifest = json.loads(row[0])
    if digest(manifest) != identity:
        raise ValueError('development dataset identity changed')
    return manifest, row[1], row[2:]


def register(path, review, approval):
    import history_discovery_inputs as inputs

    stop = inputs.verify(review, approval)
    identity = digest(review)
    with inputs.protection(review, stop) as binding, store(path, create=True) as connection, connection:
        connection.execute('BEGIN IMMEDIATE')
        prior = connection.execute('SELECT protected_device,protected_inode FROM datasets WHERE id=?',
                                   (identity,)).fetchone()
        if prior:
            if prior != binding:
                raise ValueError('approved prospective registry file identity changed')
            return identity
        if connection.execute('SELECT 1 FROM datasets WHERE start<? AND stop>?', (stop, review['start'])).fetchone():
            raise ValueError('development dataset overlaps a registered search partition')
        connection.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?)',
                           (identity, review['start'], stop, encode(review), *binding))
    return identity


def ingest(path, identity, packet):
    import history_discovery_inputs as inputs

    with store(path) as connection:
        review, stop, binding = _dataset(connection, identity)
        with inputs.protection(review, stop, binding), connection:
            connection.execute('BEGIN IMMEDIATE')
            prior = connection.execute('SELECT counts FROM imports WHERE dataset=?', (identity,)).fetchone()
            if prior:
                return json.loads(prior[0])
            connection.executemany('INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                                   ((identity, *row) for row in inputs.observations(packet, review, stop)))
            counts = dict(connection.execute('SELECT phase,count(actual) FROM observations WHERE dataset=? GROUP BY phase',
                                             (identity,)))
            if set(counts) != {'fit', 'screen', 'assessment'} or min(counts.values()) < 48:
                raise ValueError('development dataset needs settled observations in all three isolated partitions')
            connection.execute('INSERT INTO imports VALUES(?,?)', (identity, encode(counts)))
            return counts


def start(path, dataset, hypothesis_limit=MAX_HYPOTHESES, family=MAX_FINALISTS):
    import history_discovery_inputs as inputs

    if (type(hypothesis_limit) is not int or not 1 <= hypothesis_limit <= MAX_HYPOTHESES
            or type(family) is not int or not 1 <= family <= MAX_FINALISTS):
        raise ValueError('choose a bounded hypothesis count and preregistered assessment family')
    code = implementation()
    identity = digest([VERSION, dataset, hypothesis_limit, family, code])
    with store(path) as connection:
        review, stop, binding = _dataset(connection, dataset)
        with inputs.protection(review, stop, binding), connection:
            connection.execute('BEGIN IMMEDIATE')
            existing = connection.execute('SELECT id FROM campaigns WHERE dataset=?', (dataset,)).fetchone()
            if existing is not None and existing[0] != identity:
                raise ValueError('this development dataset already spent its campaign registration')
            connection.execute('INSERT OR IGNORE INTO campaigns VALUES(?,?,?,?,?)',
                               (identity, dataset, hypothesis_limit, family, code))
    return identity


def _rank(connection, campaign, status, *, arity=None, limit=32):
    query = '''SELECT h.id,h.terms,s.status,s.score FROM screens s JOIN hypotheses h ON h.id=s.hypothesis
        WHERE h.campaign=? AND s.alias_of IS NULL'''
    parameters = [campaign]
    if status is not None:
        query += ' AND s.status=?'
        parameters.append(status)
    if arity is not None:
        query += ' AND json_array_length(h.terms)=?'
        parameters.append(arity)
    query += ' ORDER BY s.score DESC,h.slot LIMIT ?'
    parameters.append(limit)
    return [dict(id=id_, terms=tuple(map(tuple, json.loads(terms))), status=state, score=score)
            for id_, terms, state, score in connection.execute(query, parameters)]


def _freeze(connection, campaign, family, reason):
    ranked = _rank(connection, campaign, 'screen_pass', limit=family)
    connection.execute('INSERT INTO slates VALUES(?,?,?)', (campaign, reason, len(ranked)))
    connection.executemany('INSERT INTO finalists VALUES(?,?,?)',
                           ((campaign, slot, row['id']) for slot, row in enumerate(ranked, 1)))
    if not ranked:
        connection.execute('INSERT INTO stops VALUES(?,?)', (campaign, reason))


def _count(connection, sql, params):
    return connection.execute(sql, params).fetchone()[0]


def _reserve_screen(connection, campaign, limit, family):
    import history_discovery_search as search

    with connection:
        connection.execute('BEGIN IMMEDIATE')
        count = _count(connection, 'SELECT count(*) FROM hypotheses WHERE campaign=?', (campaign,))
        waiting = connection.execute('''SELECT batch FROM hypotheses WHERE campaign=? AND NOT EXISTS
            (SELECT 1 FROM screens WHERE hypothesis=hypotheses.id) ORDER BY slot LIMIT 1''', (campaign,)).fetchone()
        if waiting:
            return waiting[0]
        if count == limit:
            _freeze(connection, campaign, family, 'hypothesis_budget_exhausted')
            return None
        recent = connection.execute('''SELECT max(s.status='screen_pass') FROM hypotheses h
            JOIN screens s ON s.hypothesis=h.id WHERE h.campaign=? GROUP BY h.batch
            ORDER BY h.batch DESC LIMIT ?''', (campaign, PLATEAU_BATCHES)).fetchall()
        if recent == [(0,)] * PLATEAU_BATCHES:
            _freeze(connection, campaign, family, 'screen_evidence_plateau')
            return None
        seen = {tuple(map(tuple, json.loads(body))) for body, in connection.execute(
            'SELECT terms FROM hypotheses WHERE campaign=?', (campaign,))}
        broad = _rank(connection, campaign, None, arity=1, limit=30)
        roots = _rank(connection, campaign, 'screen_pass', arity=1, limit=150)
        interactions = _rank(connection, campaign, 'screen_pass', arity=2, limit=48)
        leaders = _rank(connection, campaign, 'screen_pass', limit=32)
        ordered = {row['id']: row for row in [*roots, *interactions, *leaders]}
        plans = search.proposals(seen, broad, list(ordered.values()), min(SCREEN_BATCH, limit - count))
        if not plans:
            _freeze(connection, campaign, family, 'useful_directions_exhausted')
            return None
        batch = 1 + _count(connection, 'SELECT count(*) FROM batches WHERE campaign=?', (campaign,))
        connection.execute('INSERT INTO batches VALUES(?,?)', (campaign, batch))
        connection.executemany('INSERT INTO hypotheses VALUES(?,?,?,?,?,?,?)',
                               ((search.identity(campaign, terms), campaign, batch, count + slot,
                                 encode(terms), reason, parent)
                                for slot, (terms, reason, parent) in enumerate(plans, 1)))
        return batch


def _screen(connection, campaign, dataset, batch, midpoint):
    import history_discovery_search as search

    with connection:
        next_attempt = 1 + _count(connection, 'SELECT count(*) FROM screen_attempts WHERE campaign=? AND batch=?',
                                  (campaign, batch))
        if next_attempt > MAX_ATTEMPTS:
            connection.execute('INSERT INTO stops VALUES(?,?)', (campaign, 'screen_attempt_limit'))
            return 'screen_attempt_limit'
        connection.execute('INSERT INTO screen_attempts VALUES(?,?,?)', (campaign, batch, next_attempt))
    fit, observed = (search.panel(connection, dataset, phase) for phase in ('fit', 'screen'))
    cutoff = search.thresholds(fit)
    pending = connection.execute('SELECT id,terms FROM hypotheses WHERE campaign=? AND batch=? ORDER BY slot',
                                 (campaign, batch)).fetchall()
    with connection:
        for identity, body in pending:
            signature, result = search.screen(json.loads(body), fit, observed, cutoff, midpoint)
            duplicate = connection.execute('''SELECT hypothesis FROM screens WHERE campaign=? AND signature=?
                AND alias_of IS NULL''', (campaign, signature)).fetchone()
            if duplicate:
                canonical = duplicate[0]
                result = dict(status='duplicate', score=None, canonical=canonical)
            else:
                canonical = None
            connection.execute('INSERT INTO screens VALUES(?,?,?,?,?,?,?)',
                               (identity, campaign, signature, canonical, result['status'], result['score'], encode(result)))
    return 'batch_screened'


def _assess(connection, campaign, dataset, calendar, family):
    import history_discovery_search as search

    waiting = connection.execute('''SELECT f.hypothesis,h.terms FROM finalists f JOIN hypotheses h ON h.id=f.hypothesis
        WHERE f.campaign=? AND NOT EXISTS (SELECT 1 FROM experiments WHERE hypothesis=f.hypothesis)
        ORDER BY f.slot LIMIT 1''', (campaign,)).fetchone()
    if waiting is None:
        with connection:
            connection.execute('INSERT INTO stops VALUES(?,?)', (campaign, 'frozen_assessment_complete'))
        return 'frozen_assessment_complete'
    identity, frozen = waiting
    with connection:
        attempts = _count(connection, 'SELECT count(*) FROM assessment_attempts WHERE hypothesis=?', (identity,))
        if attempts >= MAX_ATTEMPTS:
            body = dict(status='attempt_limit', scope='development_only_unvalidated', authority='none')
            connection.execute('INSERT INTO experiments VALUES(?,?,?,?,?)', (identity, campaign, 'attempt_limit', None, encode(body)))
            return 'assessment_attempt_limit'
        connection.execute('INSERT INTO assessment_attempts VALUES(?,?)', (identity, attempts + 1))
    fit, observed = (search.panel(connection, dataset, phase) for phase in ('fit', 'assessment'))
    result, receipts = search.assess(connection, dataset, json.loads(frozen), fit, observed, search.thresholds(fit),
                                     calendar, family)
    signature = result['decision_signature']
    with connection:
        duplicate = connection.execute('SELECT hypothesis FROM experiments WHERE campaign=? AND signature=?',
                                      (campaign, signature)).fetchone()
        if duplicate:
            result.update(status='duplicate_decisions', duplicate_of=duplicate[0])
        connection.execute('INSERT INTO experiments VALUES(?,?,?,?,?)',
                           (identity, campaign, result['status'], signature, encode(result)))
        connection.executemany('INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                               ((identity, *row) for row in receipts))
    return 'finalist_assessed'


def work(path):
    """One bounded unit of work. Production callers hold the shared sandbox worker lock."""
    import history_discovery_inputs as inputs

    with store(path) as connection:
        job = connection.execute('''SELECT id,dataset,hypothesis_limit,family,implementation FROM campaigns
            WHERE NOT EXISTS (SELECT 1 FROM stops WHERE campaign=campaigns.id) ORDER BY rowid LIMIT 1''').fetchone()
        if job is None:
            return dict(state='idle')
        campaign, dataset, limit, family, code = job
        if implementation() != code:
            raise ValueError('release differs from the frozen campaign evaluator')
        review, stop, binding = _dataset(connection, dataset)
        splits = inputs.calendar(review['start'])
        with inputs.protection(review, stop, binding):
            if connection.execute('SELECT 1 FROM slates WHERE campaign=?', (campaign,)).fetchone():
                state = _assess(connection, campaign, dataset, splits['assessment'], family)
            else:
                batch = _reserve_screen(connection, campaign, limit, family)
                state = 'assessment_slate_frozen' if batch is None else _screen(
                    connection, campaign, dataset, batch, sum(splits['screen']) // 2)
        return dict(state=state, campaign=campaign)


def tick(path, historical_ledger):
    from history_sandbox import diagnosis, storage

    with storage(historical_ledger) as connection:
        if diagnosis.benchmark(connection) is None:
            raise ValueError('freeze the examined 2025 sandbox before development work')
    with historical_ledger.with_suffix('.worker.lock').open('a+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(state='worker_busy')
        return work(path)


def report(path, campaign):
    from history_discovery_inputs import MECHANISMS

    with store(path, read_only=True) as connection:
        row = connection.execute('SELECT dataset,hypothesis_limit,family,implementation FROM campaigns WHERE id=?',
                                 (campaign,)).fetchone()
        if row is None:
            raise ValueError('unregistered discovery campaign')
        dataset, budget, family, code = row
        review, _, _ = _dataset(connection, dataset)
        failure_memory = {name: Counter() for name in set(MECHANISMS.values())}
        generations = Counter()
        for terms, reason, state in connection.execute('''SELECT h.terms,h.reason,s.status FROM hypotheses h
            LEFT JOIN screens s ON s.hypothesis=h.id WHERE h.campaign=?''', (campaign,)):
            generations[reason] += 1
            for name in {MECHANISMS[name] for name, _, _ in json.loads(terms)}:
                failure_memory[name][state or 'pending'] += 1
        slate = connection.execute('SELECT reason,slots FROM slates WHERE campaign=?', (campaign,)).fetchone()
        stopped = connection.execute('SELECT reason FROM stops WHERE campaign=?', (campaign,)).fetchone()
        experiments, outcomes = {}, {name: Counter() for name in failure_memory}
        for identity, body, terms, reason, parent in connection.execute('''SELECT e.hypothesis,e.body,h.terms,h.reason,h.parent
            FROM experiments e JOIN hypotheses h ON h.id=e.hypothesis WHERE e.campaign=? ORDER BY h.slot''', (campaign,)):
            conditions = json.loads(terms)
            result = json.loads(body)
            experiments[identity] = dict(result, terms=conditions, proposal=reason, parent=parent)
            for mechanism in {MECHANISMS[name] for name, _, _ in conditions}:
                outcomes[mechanism][result['status']] += 1
        return dict(version=VERSION, campaign=campaign, dataset=dataset, implementation=code,
                    hypothesis_limit=budget, hypotheses=sum(generations.values()), proposals=dict(generations),
                    mechanisms={key: dict(value) for key, value in failure_memory.items()},
                    assessments_by_mechanism={key: dict(value) for key, value in outcomes.items()},
                    preregistered_family=family, family_alpha=.05, per_test_limit=.05 / family,
                    assessment_slots_frozen=slate[1] if slate else None, search_stop=slate[0] if slate else None,
                    stop=stopped[0] if stopped else None, experiments=experiments,
                    predictions=_count(connection, '''SELECT count(*) FROM predictions p
                        JOIN experiments e ON e.hypothesis=p.hypothesis WHERE e.campaign=?''', (campaign,)),
                    scope='development_only_unvalidated', origin=review['provenance']['origin'], authority='none')


def main():
    from history_discovery_inputs import read_review

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    options = commands.add_parser('register')
    options.add_argument('registry', type=Path)
    options.add_argument('review', type=Path)
    options.add_argument('independent_sha256')
    options = commands.add_parser('ingest')
    options.add_argument('registry', type=Path)
    options.add_argument('dataset')
    options.add_argument('packet', type=Path)
    options = commands.add_parser('start')
    options.add_argument('registry', type=Path)
    options.add_argument('dataset')
    options.add_argument('--hypotheses', type=int, default=MAX_HYPOTHESES)
    options.add_argument('--family', type=int, default=MAX_FINALISTS)
    options = commands.add_parser('tick')
    options.add_argument('registry', type=Path)
    options.add_argument('historical_ledger', type=Path)
    options = commands.add_parser('report')
    options.add_argument('registry', type=Path)
    options.add_argument('campaign')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.command == 'register':
            body = dict(dataset=register(args.registry, read_review(args.review), args.independent_sha256))
        elif args.command == 'ingest':
            body = dict(settled=ingest(args.registry, args.dataset, args.packet))
        elif args.command == 'start':
            body = dict(campaign=start(args.registry, args.dataset, args.hypotheses, args.family))
        elif args.command == 'tick':
            body = tick(args.registry, args.historical_ledger)
        else:
            body = report(args.registry, args.campaign)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f'Development discovery blocked: {error}\n')
    print(encode(body))


if __name__ == '__main__':
    main()
