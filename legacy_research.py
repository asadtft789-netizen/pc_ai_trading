"""Read hourly-paper-1 snapshots into an isolated diagnostic archive."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
from tempfile import NamedTemporaryFile

FORMAT = 'phoenix-legacy-diagnostics/v1'
CLASSIFICATION = 'quarantined_unvalidated_dependent_potentially_corrupted'
MAX_SOURCE_BYTES = 64 * 1024**2
MAX_ARCHIVE_BYTES = 32 * 1024**2
MAX_ROWS = 20_000
RECORDS = {
    'strategies': ('id name source rule_ids parent_id generation status born', ('id',), 'born', ('regime',)),
    'trials': ('strategy cut phase metrics', ('strategy', 'cut', 'phase'), 'cut', ()),
    'rules': ('id text feature state created_at', ('id',), 'created_at', ('parent',)),
    'reflections': ('id subject message at', ('id',), 'at', ()),
}
SIDECAR_TABLES = ('ll_events', 'll_rules', 'll_bars', 'll_obs', 'll_trials', 'll_solutions')
UNAVAILABLE = frozenset(('no_data', 'no_signals', 'no_data_or_no_signals', 'missing_quote_tape',
                         'missing_xnys_intervals', 'missing_held_observation', 'missing_decision_evidence',
                         'missing_atr', 'insufficient_history', 'missing_features', 'unready_features'))
QUESTIONS = {
    'insufficient_sample': 'How many comparable opportunities and simulated exits are available on fresh development data?',
    'unavailable_inputs': 'Which decision-time features and market intervals are available on an approved panel?',
    'repeated_experiments': 'Does a distinct feature gate change decisions relative to the same policy on new data?',
    'negative_performance': 'Does one declared policy change improve matched exploratory outcomes under the same costs?',
    'architecture_gap': 'Can observation, decision attribution and durable learning complete without an assigned strategy?',
    'conflicting_metrics': 'Which competing explanation survives a matched comparison on disjoint development data?',
}


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _fingerprint(path):
    info = path.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= MAX_SOURCE_BYTES,
            'expected a bounded regular SQLite snapshot')
    require(not any(os.path.lexists(str(path) + suffix) for suffix in ('-wal', '-shm', '-journal')),
            'use a consistent standalone SQLite backup with no WAL, SHM or journal')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _snapshot(path):
    path = Path(path).resolve(strict=True)
    before = _fingerprint(path)
    with path.open('rb') as source:
        checksum = hashlib.file_digest(source, 'sha256').hexdigest()
    require(_fingerprint(path) == before, 'legacy snapshot changed')
    # An immutable backup needs no lock file and can be read on a read-only mount.
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as c:
        c.row_factory = sqlite3.Row
        c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 256 * 1024)
        c.execute('PRAGMA trusted_schema=OFF')
        c.execute('PRAGMA query_only=ON')
        yield c, checksum
    require(_fingerprint(path) == before, 'legacy snapshot changed')


def _tables(c):
    return {row['name'] for row in c.execute('PRAGMA main.table_list') if row['type'] == 'table'}


def _columns(c, table, tables, required, optional=()):
    require(table in tables, f'missing legacy table: {table}')
    cols = {row['name'] for row in c.execute(f'PRAGMA main.table_info({table})')}
    require(set(required) <= cols, f'incompatible legacy columns: {table}')
    return [*required, *(name for name in optional if name in cols)]


def _value(value):
    if isinstance(value, bytes):
        return {'sqlite_blob_hex': value.hex()}
    if isinstance(value, float):
        return {'sqlite_real_repr': repr(value)}
    return value


def _records(c, tables, source_hash):
    remaining = MAX_ARCHIVE_BYTES
    records = {}
    for table, (selected, primary, timestamp, optional) in RECORDS.items():
        fields = _columns(c, table, tables, selected.split(), optional)
        rows = records[table] = []
        identities = set()
        for row in c.execute(f'SELECT {",".join(fields)} FROM {table} ORDER BY {",".join(primary)} LIMIT ?',
                             (MAX_ROWS + 1,)):
            identity = tuple(row[key] for key in primary)
            require(len(rows) < MAX_ROWS, 'legacy record limit exceeded')
            require(all(isinstance(item, str) and item for item in identity) and identity not in identities,
                    f'invalid or duplicate legacy primary key: {table}')
            identities.add(identity)
            values = {key: _value(row[key]) for key in fields}
            body = dict(source_sha256=source_hash, original_timestamp=values[timestamp], fields=values)
            encoded = encode([table, body])
            remaining -= len(encoded) + 88
            require(remaining > 0, 'diagnostic archive exceeds the size limit')
            rows.append(dict(body, record_sha256=hashlib.sha256(encoded).hexdigest()))
    return records


def _count(c, table):
    return c.execute(f'SELECT count(*) FROM {table}').fetchone()[0]


def _sidecar(path):
    if path is None:
        return None
    with _snapshot(path) as (c, checksum):
        tables = _tables(c) - {'sqlite_schema', 'sqlite_sequence'}
        counts = {table: _count(c, table) for table in SIDECAR_TABLES if table in tables}
        unknown = tables - {*SIDECAR_TABLES, 'll_meta', 'll_reserved_days'}
        state = ('nonempty' if any(counts.values()) else 'unknown' if unknown else
                 'empty' if not tables or counts else 'unknown')
        return dict(source_sha256=checksum, state=state, counts=counts)


def _unique_fields(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'duplicate legacy JSON field')
    return result


def _json_field(text):
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text, parse_float=Decimal, parse_int=Decimal, object_pairs_hook=_unique_fields)
    except (ValueError, InvalidOperation, RecursionError):
        return None


def _metric(value):
    return value if isinstance(value, Decimal) and value.is_finite() else None


def _definition(row):
    ids = _json_field(row['rule_ids'])
    if not isinstance(row['source'], str) or not row['source'].strip() or not isinstance(ids, list):
        return None
    guard = ids[0] if ids else None
    if guard is not None and not isinstance(guard, str):
        return None
    return digest([row['source'], guard])


def _diagnose(records, decisions, fills, sidecar):
    strategies = [row['fields'] for row in records['strategies']]
    definitions = {row['id']: _definition(row) for row in strategies}
    known = [definition for definition in definitions.values() if definition is not None]
    regimes = {row['id']: digest(row.get('regime')) for row in strategies}
    counts = Counter()
    cells = {}
    for record in records['trials']:
        trial = record['fields']
        definition = definitions.get(trial['strategy'])
        cell = (definition, regimes.get(trial['strategy']), trial['cut'], trial['phase'])
        signs = cells.setdefault(cell, set()) if definition else None
        counts['repeated_experiments'] += bool(signs)
        metrics = _json_field(trial['metrics'])
        if not isinstance(metrics, dict):
            counts['malformed_or_unknown_trials'] += 1
            if signs is not None:
                signs.add(None)
            continue
        reason = metrics.get('_reason')
        trades = _metric(metrics.get('total_trades'))
        pnl = _metric(metrics.get('pnl'))
        sampled = trades is not None and trades >= 0 and trades == trades.to_integral_value()
        unavailable = isinstance(reason, str) and reason in UNAVAILABLE
        counts['insufficient_sample'] += bool(sampled and trades < 20)
        counts['unavailable_inputs'] += unavailable
        counts['negative_performance'] += bool(not reason and sampled and trades and pnl is not None and pnl < 0)
        counts['other_run_failures'] += bool(reason and not unavailable and reason != 'zero_trades')
        counts['malformed_or_unknown_trials'] += bool(not sampled or pnl is None)
        if signs is not None:
            signs.add(None if reason or not sampled or not trades or pnl is None else (pnl > 0) - (pnl < 0))
    counts['conflicting_metrics'] = sum(-1 in group and 1 in group for group in cells.values())
    counts['architecture_gap'] = int((decisions['total'] > 0 and decisions['assigned'] == 0)
                                    or (sidecar is not None and sidecar['state'] == 'empty'))
    summary = dict(candidates=len(strategies), retired=sum(row['status'] == 'retired' for row in strategies),
                   champions=sum(row['status'] == 'champion' for row in strategies),
                   distinct_source_guard=len(set(known)), repeated_candidate_definitions=len(known) - len(set(known)),
                   candidates_without_definition=len(strategies) - len(known),
                   trials=len(records['trials']), reflections=len(records['reflections']), rules=len(records['rules']),
                   unvalidated_rules=sum(row['fields']['state'] == 'unvalidated' for row in records['rules']),
                   decisions=decisions, fills=fills, learning_sidecar=sidecar)
    questions = [dict(finding=code, question=question, observations=counts[code])
                 for code, question in QUESTIONS.items() if counts[code]]
    return dict(summary=summary, findings={name: counts[name] for name in
                (*QUESTIONS, 'malformed_or_unknown_trials', 'other_run_failures')}, questions=questions)


def inspect(source, learning=None):
    """Build a deterministic quarantine document without loading old strategy code."""
    with _snapshot(source) as (c, checksum):
        tables = _tables(c)
        _columns(c, 'meta', tables, ('k', 'v'))
        version = c.execute("SELECT v FROM meta WHERE k='schema' LIMIT 2").fetchall()
        require([row[0] for row in version] == ['hourly-paper-1'], 'unsupported legacy SQLite schema')
        records = _records(c, tables, checksum)
        _columns(c, 'decisions', tables, ('strategy',))
        total, assigned = c.execute("""SELECT count(*), count(nullif(trim(strategy), '')) FROM decisions""").fetchone()
        require('fills' in tables, 'missing legacy table: fills')
        fills = _count(c, 'fills')
    sidecar = _sidecar(learning)
    require(sidecar is None or sidecar['source_sha256'] != checksum, 'provide a separate legacy learning backup')
    diagnostics = _diagnose(records, dict(total=total, assigned=assigned, unassigned=total-assigned), fills, sidecar)
    body = dict(format=FORMAT, classification=CLASSIFICATION, source_schema='hourly-paper-1',
                source_sha256=checksum, records=records, **diagnostics)
    return dict(body, archive_sha256=digest(body))


def _archive_bytes(path):
    require(not path.is_symlink() and stat.S_ISREG(path.stat().st_mode), 'expected a regular diagnostic archive')
    with path.open('rb') as source:
        data = source.read(MAX_ARCHIVE_BYTES + 1)
    require(len(data) <= MAX_ARCHIVE_BYTES, 'diagnostic archive exceeds the size limit')
    return data


def load_archive(path):
    body = json.loads(_archive_bytes(Path(path)))
    require(isinstance(body, dict) and body.get('format') == FORMAT and body.get('classification') == CLASSIFICATION,
            'unsupported diagnostic archive')
    checksum = body.pop('archive_sha256', None)
    require(checksum == digest(body), 'diagnostic archive digest mismatch')
    return dict(body, archive_sha256=checksum)


def import_archive(source, destination, *, learning=None):
    """Publish once, atomically and without replacing any existing file."""
    archive = inspect(source, learning)
    data = encode(archive) + b'\n'
    require(len(data) <= MAX_ARCHIVE_BYTES, 'diagnostic archive exceeds the size limit')
    path = Path(destination)
    with NamedTemporaryFile(dir=path.parent, prefix='.phoenix-legacy-', delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.write(data)
            staged.flush()
            os.fsync(staged.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                require(_archive_bytes(path) == data, 'archive output exists with different content')
        finally:
            temporary.unlink()
    if hasattr(os, 'O_DIRECTORY'):
        directory = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return archive


def report(archive):
    return {key: archive[key] for key in ('format', 'classification', 'source_schema', 'source_sha256',
                                        'archive_sha256', 'summary', 'findings', 'questions')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    importer = commands.add_parser('import')
    importer.add_argument('source')
    importer.add_argument('archive')
    importer.add_argument('--learning', help='optional distinct standalone learning backup')
    reader = commands.add_parser('report')
    reader.add_argument('archive')
    stage = commands.add_parser('stage')
    stage.add_argument('archive')
    stage.add_argument('research')
    stage.add_argument('--scope', required=True)
    stage.add_argument('--origin', choices=('historical', 'synthetic'), default='historical')
    args = parser.parse_args()
    try:
        if args.command == 'import':
            result = report(import_archive(args.source, args.archive, learning=args.learning))
        elif args.command == 'report':
            result = report(load_archive(args.archive))
        else:
            from research_diagnostics import stage_questions
            result = stage_questions(args.research, load_archive(args.archive), args.origin, args.scope)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
