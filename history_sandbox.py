"""Persistent historical investigation, isolated from Phoenix campaign and execution stores."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import history_evaluation as evaluator
import history_diagnosis as diagnosis
import history_inputs as source
import history_quality as quality


APP_ID = 0x50485331
CAMPAIGN_FENCE = int(datetime(2026, 12, 14, tzinfo=timezone.utc).timestamp())
RECORD_LIMIT = 800_000
DAILY_LIMIT = 4
MAX_ATTEMPTS = 3
OPPORTUNITY_KEY = 'opportunity_archive_v1'
OPPORTUNITY_VERSION = 'history-opportunity-v1'
PROTECTED_PATHS = ('/srv', '/var/lib/phoenix', '/var/lib/phoenix-future', '/var/lib/phoenix-paper-supervisor',
                   '/var/lib/phoenix-dist-fetch', *source.LABS.values())
HYPOTHESES = {
    'temporal_regimes': ('Longer fixed rules failed the temporal extension.',
        'Did the earlier-to-later result change across causal market regimes under the same rule and costs?'),
    'short_cost': ('Short-horizon rules failed after costs.',
        'How much of the fixed short-horizon gross effect survives the declared base and stress costs?'),
    'turnover': ('A completed paired diagnostic measured cost erosion.',
        'Does restricting the same signal to half the scheduled entries reduce cost erosion on the same paths?'),
    'regime_match': ('A completed paired diagnostic measured temporal or regime disagreement.',
        'Does a fixed causal trend gate change the earlier/later comparison relative to that same signal?'),
    'abstention': ('The turnover run ended at $1.51 on $10,000 after 20 bps costs, a loss of $9,998.49.',
        'How much capital does cash preserve compared with the same half-frequency opportunity set?'),
    'selective': ('Cash is the default when the turnover experiment establishes no economic edge.',
        'Does a predeclared momentum buffer and causal trend gate produce absolute net gains after costs?'),
}
SEED = dict(origin='operator_reported_previous_exploration', unique_bars=210_240, monthly_evaluations=1452,
            validated_strategies=0, short='failed_after_costs',
            longer='exploratory_improvement_failed_fixed_rule_temporal_extension')
TURNOVER_REPORT_ID = source.digest(quality.REPORTED_TURNOVER)
SUPERSEDED_TURNOVER_REPORT_ID = quality.REPORTED_TURNOVER['supersedes']
SCHEMA = """
CREATE TABLE meta(k TEXT PRIMARY KEY,v TEXT NOT NULL);
CREATE TABLE artifacts(id TEXT PRIMARY KEY,lab TEXT NOT NULL,path TEXT NOT NULL,sha TEXT,state TEXT NOT NULL,
                       bars INTEGER NOT NULL,evaluations INTEGER NOT NULL,detail TEXT NOT NULL);
CREATE TABLE bars(symbol TEXT NOT NULL,t INTEGER NOT NULL,o REAL NOT NULL,c REAL NOT NULL,raw TEXT NOT NULL,artifact TEXT NOT NULL,
                  PRIMARY KEY(symbol,t)) WITHOUT ROWID;
CREATE TABLE conflicts(symbol TEXT NOT NULL,t INTEGER NOT NULL,version TEXT NOT NULL,artifact TEXT NOT NULL,
                       PRIMARY KEY(symbol,t,version,artifact)) WITHOUT ROWID;
CREATE TABLE prior(id TEXT PRIMARY KEY,body TEXT NOT NULL);
CREATE TABLE occurrences(prior TEXT NOT NULL,artifact TEXT NOT NULL,ordinal INTEGER NOT NULL,kind TEXT NOT NULL,
                         PRIMARY KEY(artifact,ordinal));
CREATE TABLE hypotheses(id TEXT PRIMARY KEY,body TEXT NOT NULL);
CREATE TABLE jobs(id TEXT PRIMARY KEY,question TEXT NOT NULL,request TEXT NOT NULL,
                  status TEXT NOT NULL CHECK(status IN ('queued','completed','failed')),attempts INTEGER NOT NULL,
                  created TEXT NOT NULL,finished TEXT,error TEXT);
CREATE TABLE lessons(id TEXT PRIMARY KEY,body TEXT NOT NULL);
"""


def utc():
    return datetime.now(timezone.utc).isoformat()


def set_metadata(c, key, body):
    c.execute('INSERT INTO meta VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v',
              (key, source.encode(body)))


def metadata(c, key):
    row = c.execute('SELECT v FROM meta WHERE k=?', (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _turnover_report(c):
    row = c.execute('SELECT body FROM prior WHERE id=?', (TURNOVER_REPORT_ID,)).fetchone()
    if row is None:
        return None
    if row[0] != source.encode(quality.REPORTED_TURNOVER):
        raise ValueError('reported turnover memory does not match its identity')
    return json.loads(row[0])


def _record_turnover_report(c):
    c.execute('INSERT OR IGNORE INTO prior VALUES(?,?)', (TURNOVER_REPORT_ID, source.encode(quality.REPORTED_TURNOVER)))
    return _turnover_report(c)


@contextmanager
def storage(path, *, write=False, create=False):
    path = path.absolute()
    resolved = path.resolve()
    if path.is_symlink() or any(resolved.is_relative_to(root) for root in PROTECTED_PATHS):
        raise ValueError('use a separate historical sandbox state directory')
    if create and path.exists():
        raise ValueError('initialization needs a vacant sandbox state path')
    mode = 'rwc' if create else 'rw' if write else 'ro'
    with closing(sqlite3.connect(resolved.as_uri() + '?mode=' + mode, uri=True, timeout=10)) as c:
        c.execute('PRAGMA trusted_schema=OFF')
        if create:
            c.executescript(SCHEMA)
            c.execute(f'PRAGMA application_id={APP_ID}')
            for table in ('artifacts', 'bars', 'conflicts', 'prior', 'occurrences', 'hypotheses', 'lessons'):
                for action in ('UPDATE', 'DELETE'):
                    c.execute(f"""CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table}
                              BEGIN SELECT RAISE(ABORT,'historical memory is immutable'); END""")
            c.execute("""CREATE TRIGGER jobs_frozen BEFORE UPDATE OF id,question,request,created ON jobs
                         BEGIN SELECT RAISE(ABORT,'historical request is frozen'); END""")
            c.commit()
        if c.execute('PRAGMA application_id').fetchone()[0] != APP_ID:
            raise ValueError('database is outside the historical sandbox namespace')
        if not write and not create:
            c.execute('PRAGMA query_only=ON')
        yield c


def backup(path, destination):
    """Publish a checked SQLite snapshot to a vacant path before an upgrade."""
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError('sandbox backups need a vacant path')
    with storage(path) as c, TemporaryDirectory(dir=destination.parent) as work:
        staged = Path(work) / 'backup.sqlite'
        with closing(sqlite3.connect(staged)) as copy:
            c.backup(copy, pages=256)
            if copy.execute('PRAGMA application_id').fetchone()[0] != APP_ID or copy.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise ValueError('sandbox backup verification failed')
        staged.chmod(0o600)
        with staged.open('rb') as snapshot:
            os.fsync(snapshot.fileno())
        os.link(staged, destination)
        fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return {'backup': str(destination)}


def _artifact(c, version, name, checksum, state, bars=0, trials=0):
    identity = source.digest([version, name, checksum])
    c.execute('INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?)',
              (identity, version, name, checksum, state, bars, trials, ''))
    return identity


def _add_bar(c, parsed, artifact):
    symbol, stamp, opening, close, original = parsed
    if stamp >= CAMPAIGN_FENCE:
        raise ValueError('bars at or after the separate campaign boundary are outside this lab')
    raw = source.encode(original)
    old = c.execute('SELECT raw FROM bars WHERE symbol=? AND t=?', (symbol, stamp)).fetchone()
    if old is None:
        c.execute('INSERT INTO bars VALUES(?,?,?,?,?,?)', (symbol, stamp, opening, close, raw, artifact))
    elif old[0] != raw:
        c.execute('INSERT OR IGNORE INTO conflicts VALUES(?,?,?,?)',
                  (symbol, stamp, source.digest(original), artifact))


def _record(c, row, artifact, ordinal, kind):
    identity = source.digest(row)
    c.execute('INSERT OR IGNORE INTO prior VALUES(?,?)', (identity, source.encode(row)))
    c.execute('INSERT INTO occurrences VALUES(?,?,?,?)', (identity, artifact, ordinal, kind))


def _ingest(c, roots):
    documents, pins, archives = source.layout(roots)
    for (version, name), doc in documents.items():
        artifact = _artifact(c, version, name, pins[version, name], 'imported')
        _record(c, doc, artifact, 1, name.removesuffix('.json'))

    for version, files in archives.items():
        for name, pin in sorted(files.items()):
            path = roots[version] / name
            identity = source.digest([version, name, pin])
            count = 0
            for parsed in source.bars(path, pin):
                _add_bar(c, parsed, identity)
                count += 1
            if not count:
                raise ValueError(f'archive has no bars: {name}')
            _artifact(c, version, name, pin, 'imported', bars=count)
            sidecar = path.with_name(path.name + '.CHECKSUM')
            _artifact(c, version, sidecar.name, source.hash_file(sidecar), 'provenance_only')

    fixed = documents['V3', 'plan.json']['rules']
    for version, root in roots.items():
        code = root / source.SCRIPTS[version]
        _artifact(c, version, code.name, source.hash_file(code), 'provenance_only')
        path = root / 'trials.jsonl'
        checksum = source.hash_file(path)
        artifact = source.digest([version, path.name, checksum])
        count = 0
        for count, row in enumerate(source.monthly(path, version), start=1):
            if version == 'V3' and source.encode(row['rule']) != source.encode(fixed[row['symbol']]):
                raise ValueError('V3 trial differs from its frozen symbol rule')
            _record(c, row, artifact, count, 'monthly_trial')
        if not count or source.hash_file(path) != checksum:
            raise ValueError(f'missing or changed monthly trials in {version}')
        _artifact(c, version, path.name, checksum, 'imported', trials=count)

    for symbol in source.SYMBOLS:
        path = roots['V2'] / f'{symbol}-all-rules.json'
        checksum = source.hash_file(path)
        artifact = _artifact(c, 'V2', path.name, checksum, 'imported')
        for number, row in enumerate(source.summaries(path), start=1):
            _record(c, dict(row, symbol=symbol), artifact, number, 'rule_summary')
        if source.hash_file(path) != checksum:
            raise ValueError(f'aggregate results changed while importing {path.name}')
    return documents


def _fingerprint(c):
    checksum = sha256()
    n, start, last = 0, None, None
    months = set()
    for symbol, stamp, opening, close, disputed in c.execute('''SELECT b.symbol,b.t,b.o,b.c,
        EXISTS (SELECT 1 FROM conflicts x WHERE x.symbol=b.symbol AND x.t=b.t)
        FROM bars b ORDER BY b.symbol,b.t'''):
        if n >= RECORD_LIMIT:
            raise ValueError('historical sandbox bars exceed storage budget')
        checksum.update(source.encode([symbol, stamp, opening, close, bool(disputed)]).encode())
        n += 1
        if not disputed:
            start = stamp if start is None else min(start, stamp)
            last = stamp if last is None else max(last, stamp)
            months.add(evaluator.month(stamp))
    if not months.intersection(source.MONTHS[:6]) or not months.intersection(source.MONTHS[6:]):
        return checksum.hexdigest(), None, n
    return checksum.hexdigest(), dict(first=start, last=last, boundary=source.BOUNDARY, months=sorted(months)), n


def initialize(path, roots):
    if set(roots) != set(source.LABS):
        raise ValueError('historical import requires all three source versions')
    with storage(path, create=True, write=True) as c, c:
        c.execute('BEGIN IMMEDIATE')
        documents = _ingest(c, roots)
        fingerprint, window, bar_count = _fingerprint(c)
        set_metadata(c, 'history', dict(fingerprint=fingerprint, window=window, unique_bars=bar_count,
                                        scope='already_examined_exploratory', sealed_at=utc()))
        set_metadata(c, 'operator_report', SEED)
        set_metadata(c, 'archived_findings', _archived_findings(c, documents))
        _record_turnover_report(c)
        set_metadata(c, 'state', 'ready' if window else 'waiting_for_compatible_chronological_data')
        return _status(c)


def _prior_digest(c):
    totals = dict(c.execute("""SELECT a.lab,count(*) FROM occurrences o
        JOIN artifacts a ON a.id=o.artifact WHERE o.kind='monthly_trial' GROUP BY a.lab"""))
    kinds = dict(c.execute('SELECT kind,count(*) FROM occurrences GROUP BY kind'))
    citations = [row[0] for row in c.execute('SELECT id FROM artifacts WHERE evaluations>0 ORDER BY lab,path')]
    return dict(monthly_rows_by_lab=totals, retained_records_by_kind=kinds, artifacts=citations,
                diagnoses=metadata(c, 'archived_findings'),
                unique_monthly_results=c.execute(
                    "SELECT count(DISTINCT prior) FROM occurrences WHERE kind='monthly_trial'").fetchone()[0])


def _archived_findings(c, documents):
    """Use original gross/net pairs and the same fixed rules on both predeclared halves."""
    cost, temporal = set(), set()
    fixed = documents['V3', 'plan.json']
    prior_plan = documents['V2', 'plan.json']
    matched_costs = all(type(fixed.get(k)) in (int, float) and fixed[k] == prior_plan.get(k)
                        for k in ('cost', 'stress'))
    series = {}
    for identity, raw, version in c.execute("""SELECT p.id,p.body,a.lab FROM prior p
        JOIN occurrences o ON o.prior=p.id JOIN artifacts a ON a.id=o.artifact
        WHERE o.kind='monthly_trial' ORDER BY a.lab,o.ordinal"""):
        row = json.loads(raw)
        gross, net = row['gross_sum'], row['net_sum']
        if gross is not None and net is not None and gross > 0 >= net:
            cost.add(identity)
        symbol = row['symbol']
        if version in ('V2', 'V3') and source.encode(row['rule']) == source.encode(fixed['rules'][symbol]) and net is not None:
            series.setdefault((symbol, version), {}).setdefault(row['month'], []).append((identity, net))

    if matched_costs:
        for symbol in source.SYMBOLS:
            earlier, later = (series.get((symbol, version), {}) for version in ('V2', 'V3'))
            if (set(earlier) != set(source.MONTHS[:6]) or set(later) != set(source.MONTHS[6:])
                    or not all(len(rows) == 1 for rows in (*earlier.values(), *later.values()))):
                continue
            previous = sum(rows[0][1] for rows in earlier.values())
            extension = sum(rows[0][1] for rows in later.values())
            if previous > 0 >= extension:
                temporal.update(rows[0][0] for rows in (*earlier.values(), *later.values()))
    return dict(cost_erosion=dict(rows=len(cost), examples=sorted(cost)[:8]),
                temporal_reversal=dict(rows=len(temporal), examples=sorted(temporal)[:8]),
                fixed_monthly_costs_match=matched_costs)


def _select_existing(c, history):
    if _turnover_report(c) is not None:
        abstention = evaluator.plan('abstention', history['fingerprint'], history['window'])
        baseline_id = source.digest(abstention)
        baseline = c.execute('SELECT status FROM jobs WHERE id=?', (baseline_id,)).fetchone()
        if baseline is None:
            yield 'abstention', abstention, TURNOVER_REPORT_ID, ['cash_hurdle_not_met', 'capital_floor_breached']
        elif baseline[0] == 'completed':
            retained = c.execute('SELECT body FROM lessons WHERE id=?', (baseline_id,)).fetchone()
            if retained and json.loads(retained[0])['status'] == 'cash_preserved':
                selective = evaluator.plan('selective', history['fingerprint'], history['window'])
                if not c.execute('SELECT 1 FROM jobs WHERE id=?', (source.digest(selective),)).fetchone():
                    yield 'selective', selective, baseline_id, ['cash_preserved']
        return
    archived = metadata(c, 'archived_findings') or {}
    options = []
    for name, cause in (('temporal_regimes', 'temporal_reversal'), ('short_cost', 'cost_erosion')):
        request = evaluator.plan(name, history['fingerprint'], history['window'])
        if not c.execute('SELECT 1 FROM jobs WHERE id=?', (source.digest(request),)).fetchone():
            prior = archived.get(cause, {})
            options.append((50 + min(25, prior.get('rows', 0)), (name, request, 'operator_report', prior.get('examples'))))
    # Later proposals depend on committed evidence, not on a sweep of combinations.
    for parent, body in c.execute('SELECT id,body FROM lessons ORDER BY rowid'):
        lesson = json.loads(body)
        if lesson['status'] == 'infrastructure_failure':
            continue
        causes = set(lesson['causes'])
        for name, trigger in (('turnover', {'cost_erosion'} if lesson['action'] == 'short_cost' else set()),
                              ('regime_match', {'temporal_reversal', 'regime_disagreement'}
                               if lesson['action'] == 'temporal_regimes' else set())):
            relevant = sorted(causes & trigger)
            if relevant:
                request = evaluator.plan(name, history['fingerprint'], history['window'])
                if not c.execute('SELECT 1 FROM jobs WHERE id=?', (source.digest(request),)).fetchone():
                    options.append((90, (name, request, parent, relevant)))
    for _, option in sorted(options, key=lambda item: -item[0]):
        yield option


def _select(c, history):
    yield from _select_existing(c, history)
    archive = metadata(c, OPPORTUNITY_KEY)
    if archive:
        import history_opportunity as discovery

        ranked = discovery.select(c, history, archive, metadata(c, 'archived_findings') or {})
        for _, request, question in ranked:
            yield 'opportunity', request, question, None


def enable_opportunities(path):
    import history_opportunity as discovery

    with storage(path, write=True) as c, c:
        c.execute('BEGIN IMMEDIATE')
        history = metadata(c, 'history')
        if not history or not history['window'] or history['scope'] != 'already_examined_exploratory':
            raise ValueError('opportunities require an initialized examined archive')
        archive, _ = discovery.features.load(c, prices=False)
        if sum(archive['counts'].values()) != history['unique_bars']:
            raise ValueError('opportunity archive disagrees with the sealed historical bar count')
        prior = metadata(c, OPPORTUNITY_KEY)
        if prior is not None and prior != archive:
            raise ValueError('opportunity archive identity changed')
        discovery.install(c)
        if prior is None:
            set_metadata(c, OPPORTUNITY_KEY, archive)
    return dict(scope=discovery.SCOPE, archive=archive, state='registered_exploratory')


def _reserve(c, history, now):
    if diagnosis.benchmark(c) is not None:
        set_metadata(c, 'state', 'examined_archive_frozen')
        return None
    waiting = c.execute("SELECT id,request,attempts FROM jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
    if waiting:
        return waiting
    if c.execute('SELECT count(*) FROM jobs WHERE substr(created,1,10)=?', (now[:10],)).fetchone()[0] >= DAILY_LIMIT:
        set_metadata(c, 'state', 'daily_limit')
        return None
    selected = next(_select(c, history), None)
    if selected is None:
        exhausted = ('opportunity_questions_exhausted' if metadata(c, OPPORTUNITY_KEY) else
                     'decision_quality_tests_exhausted' if _turnover_report(c) else 'examined_hypotheses_exhausted')
        set_metadata(c, 'state', exhausted)
        return None
    name, request, evidence, triggers = selected
    identity = source.digest(request)
    if name == 'opportunity':
        question = evidence
    else:
        motivation, claim = HYPOTHESES[name]
        question = dict(motivation=motivation, claim=claim, support=evidence,
                        triggers=[] if evidence == 'operator_report' else triggers or [],
                        archived_citations=triggers or [] if evidence == 'operator_report' else [],
                        prior=_prior_digest(c) if evidence == 'operator_report' else None,
                        counterexample='A negative later contrast or an inadequate matched sample leaves the idea unresolved.',
                        scope='previously_examined', retest='Register a genuinely fresh independent sample before validation.')
    question_id = source.digest([identity, question])
    c.execute('INSERT INTO hypotheses VALUES(?,?)', (question_id, source.encode(question)))
    c.execute("""INSERT INTO jobs(id,question,request,status,attempts,created)
                 VALUES(?,?,?,'queued',0,?)""", (identity, question_id, source.encode(request), now))
    return identity, source.encode(request), 0


def tick(path, *, freeze_examined=False):
    with storage(path):
        pass
    lock = path.with_suffix('.worker.lock')
    with lock.open('a+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'state': 'worker_busy'}
        with storage(path, write=True) as c:
            history = metadata(c, 'history')
            with c:
                if freeze_examined:
                    diagnosis.record(c)
                _record_turnover_report(c)
                if not history or not history['window']:
                    return _status(c)
                job = _reserve(c, history, utc())
                if not job:
                    return _status(c)
                identity, frozen, attempts = job
                request = json.loads(frozen)
                if identity != source.digest(request):
                    raise ValueError('historical job identity does not match its preregistration')
                if attempts >= MAX_ATTEMPTS:
                    c.execute("UPDATE jobs SET status='failed',finished=?,error='worker_interrupted' WHERE id=?",
                              (utc(), identity))
                    failure = dict(status='infrastructure_failure', causes=['worker_interrupted'], action=request['action'])
                    c.execute('INSERT INTO lessons VALUES(?,?)', (identity, source.encode(failure)))
                    set_metadata(c, 'state', 'worker_failed')
                    return _status(c)
                c.execute('UPDATE jobs SET attempts=attempts+1 WHERE id=?', (identity,))
                set_metadata(c, 'state', 'queued')
            predictions = None
            if request['version'] == OPPORTUNITY_VERSION:
                import history_opportunity as discovery

                if request['archive'] != metadata(c, OPPORTUNITY_KEY) or request['data'] != history['fingerprint']:
                    raise ValueError('opportunity request has a different archive binding')
                result, predictions = discovery.evaluate(c, request, identity)
            else:
                result = evaluator.evaluate(c, request)
            result.update(action=request['action'], evidence='already_examined_exploratory')
            with c:
                if predictions is not None:
                    c.executemany('INSERT INTO opportunity_predictions VALUES(?,?,?,?,?,?,?,?,?,?)', predictions)
                c.execute('INSERT INTO lessons VALUES(?,?)', (identity, source.encode(result)))
                c.execute("UPDATE jobs SET status='completed',finished=? WHERE id=?", (utc(), identity))
                set_metadata(c, 'state', 'completed')
            return _status(c)


def _status(c):
    history = metadata(c, 'history')
    counts = dict(c.execute('SELECT status,count(*) FROM jobs GROUP BY status'))
    sources = [dict(zip(('lab', 'path', 'state', 'bars', 'evaluations', 'detail'), row))
               for row in c.execute('SELECT lab,path,state,bars,evaluations,detail FROM artifacts ORDER BY lab,path')]
    outcomes = {}
    for identity, raw in c.execute('SELECT id,body FROM lessons ORDER BY rowid'):
        lesson = json.loads(raw)
        outcomes[identity] = {k: lesson[k] for k in ('action', 'status', 'causes')}
        grade = lesson.get('decision_quality')
        outcomes[identity]['economic_gate_passed'] = bool(grade and grade['passed'])
        if 'feature_group' in lesson:
            outcomes[identity].update(horizon_hours=lesson['horizon_hours'], feature_group=lesson['feature_group'],
                                      forecasts=lesson['predictions'], settled=lesson['settled'],
                                      drift=lesson['performance_drift']['status'])
    benchmark = diagnosis.benchmark(c)
    following = next(_select(c, history), None) if not benchmark and history and history['window'] else None
    pending = c.execute("SELECT request FROM jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
    next_request = None if benchmark else json.loads(pending[0]) if pending else following[1] if following else None
    report = _turnover_report(c)
    previous = c.execute('SELECT 1 FROM prior WHERE id=?', (SUPERSEDED_TURNOVER_REPORT_ID,)).fetchone()
    correction = dict(status='corrected' if report else 'correction_pending',
                      current_evidence_id=TURNOVER_REPORT_ID if report else None,
                      superseded_evidence_id=SUPERSEDED_TURNOVER_REPORT_ID,
                      superseded_record_retained=previous is not None)
    archive = metadata(c, OPPORTUNITY_KEY)
    opportunity = None
    if archive:
        totals = c.execute('SELECT count(*),count(actual_gross) FROM opportunity_predictions').fetchone()
        next_mode = {key: next_request[key] for key in ('horizon_hours', 'group')} if next_request and (
            next_request['version'] == OPPORTUNITY_VERSION) else None
        opportunity = dict(archive=archive, predictions=totals[0], settled=totals[1], next_candidate=next_mode,
                           fresh_evidence='not_registered', scope='previously_examined_2025_exploratory')
    return dict(state=metadata(c, 'state'), history=history, operator_report=metadata(c, 'operator_report'),
                imported_prior=_prior_digest(c), jobs=counts, learning_receipts=len(outcomes),
                outcomes=outcomes, inputs=sources, validated_strategies=0,
                next_experiment=next_request['action'] if next_request else None, opportunity=opportunity,
                v23_benchmark=benchmark, examined_search_frozen=benchmark is not None,
                reported_turnover_failure=report, turnover_correction=correction, capital_default='cash',
                evidence='already_examined_exploratory')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('init', 'tick', 'status', 'report', 'inventory', 'correct-turnover', 'backup',
                                              'enable-opportunities', 'record-v23-benchmark', 'diagnose-alpha'))
    parser.add_argument('ledger', type=Path, nargs='?')
    parser.add_argument('--destination', type=Path, help='vacant destination for backup')
    args = parser.parse_args()
    roots = {version: Path(path) for version, path in source.LABS.items()}
    try:
        if args.operation == 'inventory':
            result = source.inventory(roots)
        elif args.ledger is None:
            parser.error('the separate sandbox ledger path is required')
        elif args.operation == 'init':
            result = initialize(args.ledger, roots)
        elif args.operation == 'tick':
            result = tick(args.ledger, freeze_examined=True)
            registry = args.ledger.with_name('alpha-discovery.sqlite')
            if registry.exists():
                import history_discovery

                result['development_discovery'] = history_discovery.tick(registry, args.ledger)
            archives = args.ledger.with_name('alpha-historical.sqlite')
            if archives.exists() and result.get('development_discovery', {}).get('state', 'idle') == 'idle':
                import history_archive_campaign

                result['historical_discovery'] = history_archive_campaign.locked(
                    args.ledger, history_archive_campaign.work, archives)
        elif args.operation == 'backup':
            if args.destination is None:
                parser.error('backup needs --destination')
            result = backup(args.ledger, args.destination)
        elif args.operation == 'correct-turnover':
            with storage(args.ledger, write=True) as c, c:
                result = _record_turnover_report(c)
        elif args.operation == 'enable-opportunities':
            result = enable_opportunities(args.ledger)
        elif args.operation == 'record-v23-benchmark':
            with storage(args.ledger, write=True) as c, c:
                result = diagnosis.record(c)
                set_metadata(c, 'state', 'examined_archive_frozen')
        elif args.operation == 'diagnose-alpha':
            with storage(args.ledger) as c:
                c.execute('BEGIN')
                result = diagnosis.diagnose(c)
        else:
            with storage(args.ledger) as c:
                result = _status(c)
                if args.operation == 'report':
                    result['lessons'] = {k: json.loads(v) for k, v in c.execute('SELECT id,body FROM lessons')}
                    result['questions'] = {k: json.loads(v) for k, v in c.execute('SELECT id,body FROM hypotheses')}
                    if result['opportunity'] is not None:
                        result['opportunity']['registered_requests'] = {
                            job: dict(request=json.loads(request), question=question, status=status)
                            for job, request, question, status in c.execute('''SELECT id,request,question,status FROM jobs
                                WHERE json_extract(request,'$.version')=? ORDER BY rowid''', (OPPORTUNITY_VERSION,))
                        }
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(2, f'Historical sandbox blocked: {error}\n')
    print(source.encode(result), flush=True)


if __name__ == '__main__':
    main()
