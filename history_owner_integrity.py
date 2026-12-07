"""Canonical V2.4.2 evidence and externally retained commit witnesses."""
from contextlib import contextmanager
from hashlib import file_digest, sha256
import hmac
import importlib.metadata
import os
from pathlib import Path
import platform
import re
import sqlite3
import stat
import sys
from tempfile import NamedTemporaryFile

import history_discovery as engine
from history_discovery_inputs import parse
from history_inputs import digest, encode

PROFILE = 'phoenix-owner-historical-research-v242'
EXTRA = {
    'owner_registry': "id TEXT PRIMARY KEY CHECK (id='site'), registry TEXT NOT NULL",
    'legacy_recovery': 'id TEXT PRIMARY KEY, body TEXT NOT NULL, authorization TEXT NOT NULL',
    'exposures': '''instrument TEXT, start INTEGER, stop INTEGER, role TEXT, source TEXT,
        PRIMARY KEY (instrument,start,stop,role,source)''',
    'acquisitions': 'id TEXT PRIMARY KEY, start INTEGER NOT NULL, stop INTEGER NOT NULL, body TEXT NOT NULL',
    'receipts': '''dataset TEXT PRIMARY KEY REFERENCES datasets(id), acquisition TEXT NOT NULL UNIQUE REFERENCES acquisitions(id),
        dataset_packet TEXT NOT NULL UNIQUE, authorization TEXT NOT NULL''',
    'runtime_receipts': 'id TEXT PRIMARY KEY, body TEXT NOT NULL',
    'campaign_context': 'campaign TEXT PRIMARY KEY REFERENCES campaigns(id), runtime TEXT NOT NULL REFERENCES runtime_receipts(id), body TEXT NOT NULL',
    'learning': 'campaign TEXT PRIMARY KEY REFERENCES campaigns(id), stop INTEGER NOT NULL, body TEXT NOT NULL',
    'comparisons': '''hypothesis TEXT REFERENCES experiments(hypothesis), decision INTEGER, symbol TEXT, body TEXT NOT NULL,
        PRIMARY KEY(hypothesis,decision,symbol)''',
}
KEYS = {
    'hypotheses': [('campaign', 'slot'), ('campaign', 'terms')],
    'campaigns': [('dataset',)],
    'finalists': [('hypothesis',)],
    'receipts': [('acquisition',), ('dataset_packet',)],
}
RECORD = re.compile(r'([0-9]{12})\.(intent|head)\.json')
PREPARED_RESEARCH_OPERATIONS = {
    'campaign_plan', 'campaign_screen_reserve', 'campaign_screen_commit', 'campaign_terminal_learning',
    'adaptive_screen_learning', 'adaptive_assessment_reserve', 'adaptive_assessment_finalize',
    'adaptive_assessment_exhausted', 'acquisition_reserved_before_network',
    'authenticated_receipt_and_campaign', 'original_exposure_recovery',
    'forward_register', 'forward_forecast', 'forward_seal', 'forward_outcome', 'forward_gap',
}
TEMP_RECORD = re.compile(r'\.publish-[A-Za-z0-9_\-]+')


class Hold(ValueError):
    """An unmet authority, coverage or continuity check."""


def install(connection, registry):
    """Install explicit insert guards even with SQLite recursive triggers disabled."""
    with connection:
        for name, definition in EXTRA.items():
            connection.execute(f'CREATE TABLE {name}({definition})')
        for table in (*engine.SCHEMA, *EXTRA):
            column_info = connection.execute(f'PRAGMA table_info({table})').fetchall()
            primary = tuple(col[1] for col in sorted(column_info, key=lambda col: col[5]) if col[5])
            guesses = [tuple(primary), *KEYS.get(table, ())]
            checks = [f'NEW.{col} IS NULL' for col in primary]
            for columns in guesses:
                criteria = ' AND '.join(f'{col}=NEW.{col}' for col in columns)
                checks.append(f'EXISTS(SELECT 1 FROM {table} WHERE {criteria})')
            if table == 'screens':
                checks.append('''(NEW.alias_of IS NULL AND EXISTS(SELECT 1 FROM screens WHERE
                    campaign=NEW.campaign AND signature=NEW.signature AND alias_of IS NULL))''')
            connection.execute(f'''CREATE TRIGGER owner_no_replace_{table} BEFORE INSERT ON {table}
                WHEN {' OR '.join(checks)} BEGIN SELECT RAISE(ABORT,'conflicting immutable research record'); END''')
            if table in EXTRA:
                for verb in ('UPDATE', 'DELETE'):
                    connection.execute(f'''CREATE TRIGGER owner_no_{verb.lower()}_{table} BEFORE {verb} ON {table}
                        BEGIN SELECT RAISE(ABORT,'immutable research evidence'); END''')
        connection.execute('INSERT INTO owner_registry VALUES(?,?)', ('site', registry))


def projection(connection, *, check=False):
    """Hash schema and every row in deterministic order without loading a panel."""
    return project_tables(connection, set(engine.SCHEMA) | set(EXTRA), engine.APP_ID, check=check)


def project_tables(connection, expected, app_id, *, check=False):
    if check:
        if connection.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise Hold('research registry integrity check failed')
        if connection.execute('PRAGMA foreign_key_check').fetchone():
            raise Hold('research registry has invalid references')
    hasher = sha256()
    schema = connection.execute("""SELECT type,name,tbl_name,sql FROM sqlite_master
        WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name""").fetchall()
    existing = {row[1] for row in schema if row[0] == 'table'}
    if existing != expected or connection.execute('PRAGMA application_id').fetchone()[0] != app_id:
        raise Hold('owner registry has an unexpected schema')
    hasher.update(encode(schema).encode() + b'\n')
    for table in sorted(expected):
        columns = connection.execute(f'PRAGMA table_info({table})').fetchall()
        ordered = [column[1] for column in sorted(columns, key=lambda item: item[5]) if column[5]]
        hasher.update(encode([table, ordered]).encode() + b'\n')
        for row in connection.execute(f'SELECT * FROM {table} ORDER BY {",".join(ordered)}'):
            hasher.update(encode(row).encode() + b'\n')
    return hasher.hexdigest()


def runtime():
    import history_owner_baselines as baselines
    import numpy as np

    with Path(sys.executable).open('rb') as interpreter:
        python_sha = file_digest(interpreter, 'sha256').hexdigest()
    module = Path(np._core._multiarray_umath.__file__)
    with module.open('rb') as numpy_binary:
        numpy_sha = file_digest(numpy_binary, 'sha256').hexdigest()
    base = Path(__file__).resolve().parent
    evaluator = [[name, sha256((base / name).read_bytes()).hexdigest()] for name in
                 ('history_owner_integrity.py', 'history_owner_recovery.py', 'history_owner_research.py',
                  'history_owner_baselines.py', 'history_owner_risk.py', 'history_owner_verdict.py',
                  'history_archive.py', 'history_archive_campaign.py')]
    with sqlite3.connect(':memory:') as connection:
        options = sorted(row[0] for row in connection.execute('PRAGMA compile_options'))
    return dict(profile=PROFILE, python=sys.version, executable_sha256=python_sha, platform=platform.platform(),
                machine=platform.machine(), sqlite=sqlite3.sqlite_version, sqlite_options=options,
                numpy=np.__version__, numpy_binary_sha256=numpy_sha,
                packages=sorted((item.metadata['Name'], item.version) for item in importlib.metadata.distributions()
                                if item.metadata.get('Name')),
                threads={name: os.getenv(name) for name in
                         ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')},
                shared_evaluator=engine.implementation(), baseline=baselines.VERSION, evaluator=evaluator)


def _mac(key, body):
    return hmac.new(key, encode(body).encode(), 'sha256').hexdigest()


class Witness:
    """Append-only intent and committed projection, on external retained storage."""

    def __init__(self, directory, registry, key, *, retained=None, project=projection, capacity=100_000):
        self.directory, self.registry, self.key = directory, registry, key
        if directory.is_symlink() or not directory.is_dir() or len(key) != 32:
            raise Hold('external checkpoint witness is unavailable')
        if retained is not None:
            primary, independent = directory.resolve(), retained.resolve()
            if independent.is_relative_to(primary) or primary.is_relative_to(independent):
                raise Hold('independently retained checkpoints must be outside the local witness tree')
        self.retained = retained
        self.project = project
        self.capacity = capacity
        self.journal = retained if retained is not None else directory
        if self.journal.is_symlink() or not self.journal.is_dir():
            raise Hold('independently retained checkpoint journal is unavailable')
        info = self.journal.stat()
        self.journal_identity = info.st_dev, info.st_ino

    def _check_journal(self):
        info = self.journal.lstat()
        if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != self.journal_identity:
            raise Hold('independently retained checkpoint journal changed')

    def _path(self, sequence, kind):
        return self.journal / f'{sequence:012}.{kind}.json'

    def _record(self, sequence, kind):
        path = self._path(sequence, kind)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
            metadata = os.fstat(handle.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 8192 or metadata.st_nlink > 2:
                raise Hold('external checkpoint has invalid layout')
            payload = parse(handle.read(8193))
        if (not isinstance(payload, dict) or set(payload) != {'body', 'mac'} or not isinstance(payload['body'], dict)
                or not isinstance(payload['mac'], str) or not hmac.compare_digest(_mac(self.key, payload['body']), payload['mac'])):
            raise Hold('external checkpoint authentication failed')
        body = payload['body']
        if (body.get('registry'), body.get('sequence'), body.get('kind')) != (self.registry, sequence, kind):
            raise Hold('external checkpoint is bound to a different registry or position')
        return body

    def head(self, *, inspect_prepared=False):
        self._check_journal()
        records = {}
        for path in self.journal.iterdir():
            if path.name == '.lock' or TEMP_RECORD.fullmatch(path.name):
                continue
            if (self.project is projection and path.name == 'forward-development-v1'
                    and not path.is_symlink() and path.is_dir()):
                continue
            match = RECORD.fullmatch(path.name)
            if not match:
                raise Hold('unknown file in external checkpoint witness')
            seq, kind = int(match[1]), match[2]
            records[seq] = records.get(seq, 0) | (1 if kind == 'head' else 2)
        if not records:
            return (None, None) if inspect_prepared else None
        last = max(records)
        if last >= self.capacity or len(records) != last + 1:
            raise Hold('external checkpoint sequence is incomplete')
        previous = None
        for seq in range(last + 1):
            kinds = records[seq]
            if inspect_prepared and seq and seq == last and kinds == 2:
                intent = self._record(seq, 'intent')
                if (intent.get('operation') in PREPARED_RESEARCH_OPERATIONS and intent.get('previous') == digest(previous)
                        and re.fullmatch('[a-f0-9]{64}', str(intent.get('expected_state', '')))
                        and intent['expected_state'] != previous['state']):
                    return previous, intent
            if kinds != (1 if seq == 0 else 3):
                raise Hold('external checkpoint has an unresolved transaction intent')
            body = self._record(seq, 'head')
            if body.get('previous') != (digest(previous) if previous is not None else None):
                raise Hold('external checkpoint chain changed')
            if seq:
                intent = self._record(seq, 'intent')
                if intent.get('previous') != body['previous'] or body.get('intent') != digest(intent):
                    raise Hold('external commit does not match its retained intent')
                if 'expected_state' in intent and body.get('state') != intent['expected_state']:
                    raise Hold('external commit differs from the prepared projection')
            previous = body
        return (previous, None) if inspect_prepared else previous

    def _append(self, sequence, kind, **payload):
        self._check_journal()
        body = dict(payload, registry=self.registry, sequence=sequence, kind=kind)
        raw = (encode(dict(body=body, mac=_mac(self.key, body))) + '\n').encode()
        # A failed write is only a temporary file. The terminal name is published without replacement.
        with NamedTemporaryFile(dir=self.journal, prefix='.publish-') as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
            os.link(handle.name, self._path(sequence, kind), follow_symlinks=False)
            directory = os.open(self.journal, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return body

    def genesis(self, state):
        if self.head() is not None:
            raise Hold('external witness already has a projection')
        return self._append(0, 'head', previous=None, state=state)

    def verify(self, state):
        head = self.head()
        if not head or head.get('state') != state:
            raise Hold('registry differs from externally retained authenticated checkpoint')
        return head

    def recover_committed(self, connection, *, retained_head=None):
        prior, pending = self.head(inspect_prepared=True)
        if not prior or (self.retained is None and retained_head is None):
            raise Hold('startup recovery requires the independently retained latest checkpoint head')
        if retained_head is not None and digest(prior) != retained_head:
            raise Hold('checkpoint differs from the independently retained latest head')
        if pending is None:
            if prior['state'] != self.project(connection):
                raise Hold('registry differs from externally retained authenticated checkpoint')
            return
        connection.execute('PRAGMA locking_mode=EXCLUSIVE')
        with connection:
            connection.execute('BEGIN EXCLUSIVE')
            state = self.project(connection, check=True)
            if state == prior['state']:
                # Replay still has to reproduce the exact authenticated prepared projection.
                return pending
            if state != pending['expected_state']:
                raise Hold('prepared research commit cannot be proven; restore or rollback requires review')
            self._append(pending['sequence'], 'head', previous=digest(prior), intent=digest(pending),
                         state=pending['expected_state'])

    def atomic_research(self, connection, operation, identity, callback, *, context=None):
        """Publish the exact prospective projection before committing one research transaction."""
        if operation not in PREPARED_RESEARCH_OPERATIONS:
            raise Hold('unsupported prepared research operation')
        connection.execute('PRAGMA locking_mode=EXCLUSIVE')
        with connection:
            connection.execute('BEGIN EXCLUSIVE')
            current, pending = self.head(inspect_prepared=True)
            if not current or self.project(connection) != current['state']:
                raise Hold('prepared research transaction does not start at the retained state')
            sequence = current['sequence'] + 1
            if sequence >= self.capacity:
                raise Hold('external witness capacity needs owner maintenance')
            result = callback()
            if not connection.in_transaction:
                raise Hold('prepared research callback unexpectedly closed its transaction')
            expected = self.project(connection)
            if expected == current['state']:
                raise Hold('research callback did not produce a distinct checkpoint')
            previous = digest(current)
            if pending is not None:
                if (pending['operation'], pending['identity'], pending['expected_state']) != (operation, identity, expected):
                    raise Hold('replayed transaction differs from the prepared research checkpoint')
                if pending.get('context') != context:
                    raise Hold('replayed transaction differs from the prepared research context')
                intent = pending
            else:
                extra = {} if context is None else {'context': context}
                intent = self._append(sequence, 'intent', previous=previous, operation=operation, identity=identity,
                                      expected_state=expected, **extra)
        self._append(sequence, 'head', previous=previous, intent=digest(intent), state=expected)
        return result

    def change(self, connection, operation, identity, callback):
        # Retain SQLite's exclusive lock across the callback's transactions and
        # both external publications. No unrelated writer can ride this intent.
        connection.execute('PRAGMA locking_mode=EXCLUSIVE')
        connection.execute('BEGIN EXCLUSIVE')
        connection.commit()
        current = self.verify(self.project(connection))
        sequence = current['sequence'] + 1
        if sequence >= self.capacity:
            raise Hold('external witness capacity needs owner maintenance')
        previous = digest(current)
        intent = self._append(sequence, 'intent', previous=previous, operation=operation, identity=identity)
        # A crash or any exception leaves a real, externally visible unresolved intent.
        # Never invent a successful or a rolled-back terminal state on restart.
        result = callback()
        self._append(sequence, 'head', previous=previous, intent=digest(intent), state=self.project(connection))
        return result
