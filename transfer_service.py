"""Poll authenticated mailbox files without opening another service's SQLite store."""
import json
import os
from pathlib import Path
import stat

from execution_transfer import (MAX_WIRE, Channel, acknowledge, pending,
                                policy_id, publish, require, sha)
from paper_store import db, get
from learning_loop import digest
from supervisor_activation import _recovery

MAILBOXES = ('decision_in', 'decision_ack_out', 'execution_out', 'execution_ack_in')


def _read_private_or_mail(path, limit, *, secret=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        entry = os.fstat(stream.fileno())
        require(stat.S_ISREG(entry.st_mode) and entry.st_size <= limit
                and not entry.st_mode & (0o077 if secret else 0o022)
                and (not secret or (entry.st_uid in (0, os.geteuid()) and entry.st_nlink == 1)),
                'invalid transfer file')
        data = stream.read(limit + 1)
    require(len(data) <= limit, 'oversized transfer file')
    return json.loads(data)


def packets(folder, channel):
    """Read only well-formed current-channel candidates. Receivers authenticate them."""
    candidates = []
    for path in Path(folder).glob('*.json'):
        if not sha(path.stem):
            continue
        try:
            item = _read_private_or_mail(path, MAX_WIRE)
            body = item['body']
            if digest(item) == path.stem and body['channel'] == channel.binding():
                require(type(body['sequence']) is int and 1 <= body['sequence'] < 10**20, 'invalid sequence')
                candidates.append((body['sequence'], path.stem, item))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for _, _, value in sorted(candidates):
        yield value


class SupervisorMailbox:
    def __init__(self, adapter, config):
        self.adapter = adapter
        require(set(config) == {*MAILBOXES, 'research_store', 'decision_key', 'execution_key'},
                'invalid supervisor mailbox settings')
        self.paths = {k: Path(config[k]) for k in MAILBOXES}
        require(all(p.is_absolute() and p.is_dir() and not p.is_symlink() for p in self.paths.values())
                and len({p.resolve() for p in self.paths.values()}) == 4, 'invalid supervisor mailbox paths')
        decision_key, execution_key = (bytes.fromhex(config[k]) for k in ('decision_key', 'execution_key'))
        require(decision_key != execution_key and len(decision_key) >= 32 and len(execution_key) >= 32,
                'distinct directional keys required')
        adapter.enable_transfer_supervision()
        with adapter._writer_operation(), db(adapter.path) as c:
            require(adapter._fence_current(c) and get(c, 'state_role') == 'supervisor',
                    'supervisor mailbox needs private ownership')
            own = get(c, 'operational_store_id')
            account, policy = get(c, 'writer_account_hash'), policy_id(adapter.policy)
            owner, recovery = int(get(c, 'writer_generation')), _recovery(c)
        remote = config['research_store']
        self.decisions = Channel('decision', remote, own, account, policy, owner, recovery, decision_key)
        self.execution = Channel('execution_fact', own, remote, account, policy, owner, recovery, execution_key)
        self.decisions.binding()
        self.execution.binding()
        adapter.execution_channel = self.execution

    def poll(self):
        from execution_transfer import valid_packet
        for item in packets(self.paths['decision_in'], self.decisions):
            if valid_packet(self.decisions, item):
                ack = self.adapter.receive_decision(self.decisions, item)
                publish(self.paths['decision_ack_out'], ack, mode=0o640)
        for item in packets(self.paths['execution_ack_in'], self.execution):
            if valid_packet(self.execution, item, acknowledgments=True):
                with self.adapter._writer_operation(), db(self.adapter.path, True) as c:
                    require(self.adapter._fence_current(c), 'authority changed before acknowledgment')
                    acknowledge(c, self.execution, item)
        with db(self.adapter.path) as c:
            frames = list(pending(c, self.execution))
        for item in frames:
            publish(self.paths['execution_out'], item, mode=0o640)


def configured_supervisor(adapter):
    config = os.getenv('PHOENIX_TRANSFER_CONFIG')
    return SupervisorMailbox(adapter, _read_private_or_mail(config, 4096, secret=True)) if config else None

class ResearchMailbox:
    """Read only the provisioned public mailbox, then commit research-local evidence."""
    def __init__(self, config):
        expected = {'decision_out', 'decision_ack_in', 'execution_in', 'execution_ack_out',
                    'decisions', 'execution'}
        require(set(config) == expected, 'invalid research mailbox settings')
        self.paths = {k: Path(config[k]) for k in expected - {'decisions', 'execution'}}
        require(all(p.is_absolute() and p.is_dir() and not p.is_symlink() for p in self.paths.values())
                and len({p.resolve() for p in self.paths.values()}) == 4, 'invalid research mailbox paths')
        self.decisions, self.execution = (Channel(**{**config[k], 'key': bytes.fromhex(config[k]['key'])})
                                          for k in ('decisions', 'execution'))
        left, right = self.decisions, self.execution
        require(left.kind == 'decision' and right.kind == 'execution_fact'
                and left.source == right.destination and left.destination == right.source
                and left.key != right.key
                and all(getattr(left, v) == getattr(right, v) for v in (
                    'account', 'policy', 'owner_generation', 'recovery_generation')),
                'mismatched research mailbox channels')
        left.binding()
        right.binding()

    def poll(self, path, *, origin='paper', checked_at=None):
        from execution_transfer import valid_packet
        from experiment_store import read
        from paper_confirmation import PaperEvidenceRejected, configured
        from research_outcomes import OutcomeFactError, receive_outcome, retain_paper_revocations
        for item in packets(self.paths['decision_ack_in'], self.decisions):
            if valid_packet(self.decisions, item, acknowledgments=True):
                with db(path, True) as c:
                    acknowledge(c, self.decisions, item)
        with db(path) as c:
            frames = list(pending(c, self.decisions))
        for item in frames:
            publish(self.paths['decision_out'], item, mode=0o640)
        received = 0
        try:
            confirmation = configured() if origin == 'paper' else None
            retain_paper_revocations(path, self.execution, confirmation)
            for item in packets(self.paths['execution_in'], self.execution):
                if valid_packet(self.execution, item):
                    body = item['body']
                    with db(path) as c:
                        previous = read(c, 'transfer_inbox',
                                        f"{self.execution.identity}/{body['sequence']:020d}")
                    if previous and previous['event'] == digest(body):
                        ack_file = self.paths['execution_ack_out'] / (digest(previous['ack']) + '.json')
                        if ack_file.exists() and _read_private_or_mail(ack_file, MAX_WIRE) == previous['ack']:
                            continue
                    ack = receive_outcome(path, self.execution, item, origin=origin, checked_at=checked_at,
                                          confirmation=confirmation)
                    publish(self.paths['execution_ack_out'], ack, mode=0o640)
                    received += 1
                    if received == 32:
                        break
        except (PaperEvidenceRejected, OutcomeFactError) as exc:
            return {'state': 'blocked', 'reason': str(exc), 'acknowledged': received}
        return {'acknowledged': received}


def configured_research():
    config = os.getenv('PHOENIX_RESEARCH_TRANSFER_CONFIG')
    return ResearchMailbox(_read_private_or_mail(config, 4096, secret=True)) if config else None
