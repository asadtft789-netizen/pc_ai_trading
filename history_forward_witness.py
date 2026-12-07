"""Forward-only checkpoint tail, independently retained freshness and restore binding."""
from hashlib import sha256
import hmac
import os
import re
import stat
from tempfile import NamedTemporaryFile

from history_discovery_inputs import parse
from history_inputs import digest, encode
from history_owner_integrity import Hold, Witness, _mac

OPERATIONS = {'forward_register', 'forward_forecast', 'forward_seal', 'forward_outcome',
              'forward_gap', 'forward_missed'}


def binding(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Hold('forward database is not a private regular file')
    return [info.st_dev, info.st_ino]


def projection(c, tables, application, *, check=False):
    """Stream a typed, length-delimited projection without JSON-escaping raw receipts."""
    if check and (c.execute('PRAGMA quick_check').fetchall() != [('ok',)] or
                  c.execute('PRAGMA foreign_key_check').fetchone()):
        raise Hold('forward database failed its SQLite integrity checks')
    schema = c.execute("""SELECT type,name,tbl_name,sql FROM sqlite_master
        WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name""").fetchall()
    if ({row[1] for row in schema if row[0] == 'table'} != tables or
            c.execute('PRAGMA application_id').fetchone()[0] != application):
        raise Hold('forward database has an unexpected schema')
    hasher = sha256(b'phoenix-forward-projection-v3\n')
    hasher.update(encode(schema).encode('ascii')+b'\n')
    for table in sorted(tables):
        info = c.execute(f'PRAGMA table_info({table})').fetchall()
        keys = ','.join(col[1] for col in sorted(info, key=lambda col: col[5]) if col[5])
        hasher.update(table.encode('ascii')+b'\n')
        for row in c.execute(f'SELECT * FROM {table} ORDER BY {keys}'):
            for value in row:
                raw = value.encode('utf-8') if isinstance(value, str) else encode(value).encode('ascii')
                hasher.update((b's' if isinstance(value, str) else b'v')+len(raw).to_bytes(8,'big'))
                hasher.update(raw)
    return hasher.hexdigest()


class FreshWitness(Witness):
    """Verify the anchored head and at most one crash successor during worker ticks."""

    def __init__(self, original, registry, journal, freshness, database, project, capacity):
        super().__init__(original.directory, registry, original.key, retained=journal, project=project, capacity=capacity)
        self.database = database
        self.freshness = freshness
        self.freshness_identity = self._directory_id(freshness)
        self.path = freshness/'head.json'
        self.verified = None

    @staticmethod
    def _directory_id(path):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise Hold('forward freshness storage is unavailable')
        return [info.st_dev, info.st_ino]

    def _freshness_bound(self):
        if self._directory_id(self.freshness) != self.freshness_identity:
            raise Hold('independent forward freshness storage has changed')
        self._check_journal()

    def anchor(self, *, restore=False):
        self._freshness_bound()
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError as error:
            raise Hold('independently retained forward freshness head is missing') from error
        with os.fdopen(fd,'rb') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4096 or info.st_nlink != 1:
                raise Hold('invalid forward freshness head layout')
            raw = source.read(4097)
        value = parse(raw)
        if not isinstance(value,dict) or set(value) != {'body','mac'} or not isinstance(value['body'],dict):
            raise Hold('invalid independent forward freshness head')
        body, mac = value['body'], value['mac']
        if (set(body) != {'profile','registry','sequence','head','journal','database','clock'}
                or not isinstance(mac,str) or not hmac.compare_digest(_mac(self.key,body),mac)
                or body['profile'] != 'forward-freshness-v3' or body['registry'] != self.registry
                or body['journal'] != list(self.journal_identity)
                or type(body['sequence']) is not int or not 0 <= body['sequence'] < self.capacity
                or type(body['clock']) is not int or body['clock'] < 0):
            raise Hold('forward freshness head failed authentication or binding')
        if not restore and body['database'] != binding(self.database):
            raise Hold('forward database identity changed; explicit restore admission is required')
        return body

    def _anchor(self, head, clock):
        self._freshness_bound()
        body = dict(profile='forward-freshness-v3',registry=self.registry,sequence=head['sequence'],head=digest(head),
                    journal=list(self.journal_identity),database=binding(self.database),clock=clock)
        out = NamedTemporaryFile(dir=self.freshness,prefix='.head-',delete=False)
        try:
            with out:
                out.write((encode(dict(body=body,mac=_mac(self.key,body)))+'\n').encode('ascii'))
                out.flush()
                os.fsync(out.fileno())
            os.replace(out.name,self.path)
            fd = os.open(self.freshness,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            if os.path.lexists(out.name):
                os.unlink(out.name)

    def genesis(self, state):
        if self.path.exists() or any(self.journal.iterdir()):
            raise Hold('existing forward witness requires restore verification')
        self._anchor(self._append(0,'head',previous=None,state=state),0)

    def _records(self, *, restore=False):
        anchor = self.anchor(restore=restore)
        seq = anchor['sequence']
        try:
            head = self._record(seq,'head')
        except FileNotFoundError as error:
            raise Hold('journal is older than the independently retained freshness head') from error
        if digest(head) != anchor['head']:
            raise Hold('journal differs from the independently retained freshness head')
        pending = tail = None
        if os.path.lexists(self._path(seq+1,'intent')):
            pending = self._record(seq+1,'intent')
            if (pending.get('operation') not in OPERATIONS or pending.get('previous') != digest(head)
                    or not re.fullmatch('[a-f0-9]{64}',str(pending.get('expected_state','')))):
                raise Hold('invalid forward journal successor intent')
            if os.path.lexists(self._path(seq+1,'head')):
                tail = self._record(seq+1,'head')
                self._validate_successor(head,pending,tail)
        elif os.path.lexists(self._path(seq+1,'head')):
            raise Hold('forward journal has a terminal record without its intent')
        if any(os.path.lexists(self._path(seq+2,kind)) for kind in ('intent','head')):
            raise Hold('forward journal advances beyond its freshness transaction')
        return anchor, head, pending, tail

    @staticmethod
    def _validate_successor(head, intent, tail):
        expected = head['state'] if tail.get('aborted',False) else intent['expected_state']
        if tail.get('previous') != digest(head) or tail.get('intent') != digest(intent) or tail.get('state') != expected:
            raise Hold('forward terminal checkpoint differs from its prepared projection')

    def head(self, *, inspect_prepared=False):
        _, head, pending, _ = self._records()
        if inspect_prepared:
            return head, pending
        if pending:
            raise Hold('resolve the forward transaction against its freshness head first')
        return head

    def recover(self, c, now):
        anchor, head, intent, tail = self._records()
        if now < anchor['clock'] or intent and now < intent['context']['clock']:
            raise Hold('trusted forward clock moved backwards')
        c.execute('PRAGMA locking_mode=EXCLUSIVE')
        with c:
            c.execute('BEGIN EXCLUSIVE')
            state = self.project(c)
        if intent is None:
            if state != head['state']:
                raise Hold('registry differs from externally retained authenticated checkpoint')
        else:
            if state not in (head['state'],intent['expected_state']) or (tail and state != tail['state']):
                raise Hold('prepared forward state conflicts with the independently retained journal')
            if tail is None:
                tail = self._append(intent['sequence'],'head',previous=digest(head),intent=digest(intent),
                                    state=state,aborted=(state == head['state']))
            self._anchor(tail,now)
            head = tail
        self.verified = (c,head)
        return head

    def atomic(self, c, operation, identity, callback, clock, *, before_commit=None):
        if operation not in OPERATIONS or self.verified is None or self.verified[0] is not c:
            raise Hold('forward mutation requires authenticated and verified continuity')
        head = self.verified[1]
        seq = head['sequence']+1
        if seq >= self.capacity:
            raise Hold('forward witness capacity needs reviewed maintenance')
        c.execute('PRAGMA locking_mode=EXCLUSIVE')
        with c:
            c.execute('BEGIN EXCLUSIVE')
            callback()
            state = self.project(c)
            if state == head['state']:
                raise Hold('forward mutation did not produce a distinct projection')
            intent = self._append(seq,'intent',previous=digest(head),operation=operation,identity=identity,
                                  expected_state=state,context={'clock':clock})
            if before_commit:
                before_commit()
        tail = self._append(seq,'head',previous=digest(head),intent=digest(intent),state=state,aborted=False)
        self._anchor(tail,clock)
        self.verified = (c,tail)
        return tail

    def snapshot(self,c,retained_head=None):
        anchor, head, pending, _ = self._records(restore=True)
        if pending or (retained_head is not None and retained_head != digest(head)):
            raise Hold('restore requires the independently retained latest committed head')
        # Both restore verification and signed admission must authenticate the full prefix.
        self._audit_prefix(head)
        if self.project(c,check=True) != head['state']:
            raise Hold('registry differs from externally retained authenticated checkpoint')
        return anchor,head

    def admit(self,c,freshness,identity,now):
        anchor,head = self.snapshot(c)
        if digest(anchor) != freshness or binding(self.database) != identity or now < anchor['clock']:
            raise Hold('restore approval differs from the current independent head or installed file')
        self._anchor(head,now)
        return head

    def audit(self):
        _, anchored, pending, _ = self._records()
        if pending:
            raise Hold('settle the pending forward checkpoint before a full audit')
        return self._audit_prefix(anchored)

    def _audit_prefix(self, anchored):
        try:
            previous = self._record(0,'head')
            if previous.get('previous') is not None:
                raise Hold('invalid forward genesis checkpoint')
            for seq in range(1,anchored['sequence']+1):
                intent = self._record(seq,'intent')
                head = self._record(seq,'head')
                if intent.get('previous') != digest(previous) or intent.get('operation') not in OPERATIONS:
                    raise Hold('forward checkpoint prefix has changed')
                self._validate_successor(previous,intent,head)
                previous = head
        except FileNotFoundError as error:
            raise Hold('forward checkpoint history is incomplete') from error
        if previous != anchored:
            raise Hold('forward witness prefix disagrees with its independent head')
        return digest(anchored)
