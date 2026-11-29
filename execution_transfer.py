"""Authenticated, restart-safe exchanges between private Phoenix ledgers."""
from dataclasses import asdict, dataclass, field
import hmac
import json
import os
from pathlib import Path
import re
import tempfile

from experiment_store import append, needed, read
from learning_loop import digest
from paper_store import get, stamp
from portfolio_events import VERSION

KINDS = {'decision': ('research', 'supervisor'), 'execution_fact': ('supervisor', 'research')}
MAX_WIRE = 262144


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                      separators=(',', ':')).encode('ascii')


def sha(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) is not None


def require(condition, message):
    if not condition:
        raise ValueError(message)


def authenticate(key, domain, data):
    return hmac.digest(key, domain.encode('ascii') + b'\0' + canonical(data), 'sha256').hex()


def policy_id(policy):
    return digest([VERSION, {name: str(value) for name, value in asdict(policy).items()}])


@dataclass(frozen=True)
class Channel:
    kind: str
    source: str
    destination: str
    account: str  # SHA-256 of dedicated account identity.
    policy: str   # Content identity of the frozen execution policy.
    owner_generation: int
    recovery_generation: int
    key: bytes = field(repr=False, compare=False)

    def binding(self):
        value = asdict(self)
        del value['key']
        value['version'] = 1
        require(self.kind in KINDS and sha(self.account) and sha(self.policy)
                and all(isinstance(v, str) and re.fullmatch('[a-zA-Z0-9_-]{1,80}', v)
                        for v in [self.source, self.destination])
                and self.source != self.destination
                and type(self.owner_generation) is int and self.owner_generation >= 1
                and type(self.recovery_generation) is int and self.recovery_generation >= 0
                and isinstance(self.key, bytes) and len(self.key) >= 32, 'invalid transfer channel')
        return value

    @property
    def identity(self):
        return digest(self.binding())


def _role(c, channel, side):
    source = side == 'source'
    require(c.in_transaction and get(c, 'operational_store_id') ==
            (channel.source if source else channel.destination)
            and get(c, 'state_role') == KINDS[channel.kind][0 if source else 1],
            'incorrect transfer ledger or role')
    if get(c, 'state_role') == 'supervisor':
        require(get(c, 'writer_account_hash') == channel.account
                and get(c, 'writer_generation') == str(channel.owner_generation),
                'supervisor transfer fence changed')
    generation = os.environ.get('PHOENIX_RECOVERY_GENERATION', get(c, 'recovery_generation', '0'))
    require(generation == str(channel.recovery_generation), 'transfer recovery generation changed')


def _sign(channel, domain, data):
    return {'body': data, 'mac': authenticate(channel.key, domain, data)}


def _verify(channel, domain, packet):
    require(isinstance(packet, dict) and set(packet) == {'body', 'mac'} and sha(packet['mac'])
            and len(canonical(packet)) <= MAX_WIRE and hmac.compare_digest(
                packet['mac'], authenticate(channel.key, domain, packet['body'])),
            'unauthenticated transfer')
    data = packet['body']
    require(data['channel'] == channel.binding(), 'unexpected transfer channel')
    return data


def valid_packet(channel, packet, *, acknowledgments=False):
    try:
        _verify(channel, 'phoenix-ack/v1' if acknowledgments else 'phoenix-transfer/v1', packet)
        return True
    except (ValueError, KeyError, TypeError):
        return False


def _position(c, kind, channel):
    prefix = channel.identity + '/'
    return c.execute('SELECT count(*) FROM experiment_records WHERE kind=? AND id LIKE ?',
                     (kind, prefix + '%')).fetchone()[0]


def stage(c, channel, *, fact, event_at, published_at, routing_generation, payload):
    """Write an outbox event in the transaction that commits its source fact."""
    _role(c, channel, 'source')
    require(sha(fact) and type(routing_generation) is int and routing_generation >= 0
            and isinstance(payload, dict), 'invalid transfer event')
    event_at, published_at = stamp(event_at), stamp(published_at)
    require(event_at <= published_at, 'event after publication')
    request = digest([channel.identity, fact])
    existing = read(c, 'transfer_source_fact', request)
    data = {'channel': channel.binding(), 'fact': fact, 'at': event_at,
            'routing_generation': routing_generation, 'payload': payload}
    if existing is not None:
        previous = needed(c, 'transfer_outbox', existing['id'])
        require(all(previous['body'][k] == data[k] for k in ('channel', 'fact', 'at', 'payload')),
                'changed source fact')
        return previous
    data['published_at'] = published_at
    data['sequence'] = _position(c, 'transfer_outbox', channel) + 1
    record_id = f"{channel.identity}/{data['sequence']:020d}"
    packet = _sign(channel, 'phoenix-transfer/v1', data)
    require(len(canonical(packet)) <= MAX_WIRE, 'transfer envelope too large')
    append(c, 'transfer_outbox', record_id, packet)
    append(c, 'transfer_source_fact', request, {'id': record_id})
    return packet


def pending(c, channel):
    """Yield committed, unacknowledged frames in publication order."""
    _role(c, channel, 'source')
    for (identity,) in c.execute("""SELECT id FROM experiment_records AS outbox
        WHERE kind='transfer_outbox' AND id LIKE ? AND NOT EXISTS (
          SELECT 1 FROM experiment_records WHERE kind='transfer_ack' AND id=outbox.id)
        ORDER BY id""", (channel.identity + '/%',)):
        yield needed(c, 'transfer_outbox', identity)


def reissue_pending(c, successor, *, published_at):
    """Carry unsettled confirmed facts into the admitted successor channel."""
    require(successor.kind == 'execution_fact', 'only authoritative execution facts may be reissued')
    _role(c, successor, 'source')
    binding = successor.binding()
    rows = c.execute("""SELECT outbox.id FROM experiment_records outbox
        WHERE outbox.kind='transfer_outbox' AND id NOT LIKE ? AND NOT EXISTS (
          SELECT 1 FROM experiment_records WHERE kind='transfer_ack' AND id=outbox.id)
        ORDER BY outbox.rowid""", (successor.identity + '/%',)).fetchall()
    for (identity,) in rows:
        event = needed(c, 'transfer_outbox', identity)['body']
        previous = event['channel']
        if any(previous[k] != binding[k] for k in ('version', 'kind', 'source', 'destination', 'account', 'policy')):
            continue
        before = previous['owner_generation'], previous['recovery_generation']
        after = binding['owner_generation'], binding['recovery_generation']
        require(all(old <= new for old, new in zip(before, after)) and before != after,
                'transfer authority regressed')
        stage(c, successor, fact=event['fact'], event_at=event['at'], published_at=published_at,
              routing_generation=event['routing_generation'], payload=event['payload'])


def receive(c, channel, packet, apply, *, checked_at):
    """Apply an event and its acknowledgment in the receiver's transaction."""
    _role(c, channel, 'destination')
    data = _verify(channel, 'phoenix-transfer/v1', packet)
    seq = data['sequence']
    require(type(seq) is int and 1 <= seq < 10**20 and sha(data['fact']), 'invalid transfer sequence')
    identity = f'{channel.identity}/{seq:020d}'
    prior = read(c, 'transfer_inbox', identity)
    if prior is not None:
        require(prior['event'] == digest(data), 'conflicting transfer replay')
        return prior['ack']
    require(seq == _position(c, 'transfer_inbox', channel) + 1, 'transfer gap or reorder')
    checked_at = stamp(checked_at)
    require(stamp(data['at']) <= stamp(data['published_at']) <= checked_at
            and type(data['routing_generation']) is int and data['routing_generation'] >= 0
            and isinstance(data['payload'], dict), 'invalid transfer event chronology')
    # The fact ID remains stable across recovery channels and generations.
    fact_id = digest([channel.kind, channel.source, data['fact']])
    fact_body = digest([channel.account, channel.policy, data['at'], data['payload']])
    seen = read(c, 'transfer_applied_fact', fact_id)
    if seen is None:
        result = apply(c, data)
        append(c, 'transfer_applied_fact', fact_id, {'body': fact_body, 'result': result})
    else:
        require(seen['body'] == fact_body, 'changed transferred fact')
        result = seen.get('result')
    _role(c, channel, 'destination')
    ack = _sign(channel, 'phoenix-ack/v1', {
        'channel': channel.binding(), 'sequence': seq, 'event': digest(data), 'at': checked_at, 'result': result,
    })
    append(c, 'transfer_inbox', identity, {'event': digest(data), 'ack': ack})
    return ack


def acknowledge(c, channel, ack):
    _role(c, channel, 'source')
    data = _verify(channel, 'phoenix-ack/v1', ack)
    seq = data['sequence']
    require(type(seq) is int and 1 <= seq < 10**20, 'invalid acknowledgment sequence')
    identity = f'{channel.identity}/{seq:020d}'
    event = needed(c, 'transfer_outbox', identity)['body']
    require(data['event'] == digest(event) and stamp(data['at']) >= event['published_at'],
            'acknowledgment does not cover this event')
    append(c, 'transfer_ack', identity, ack)


def publish(directory, packet, *, mode=0o600):
    """Fsync exact committed bytes, then publish atomically without replacement."""
    data = canonical(packet)
    require(len(data) <= MAX_WIRE and mode in (0o600, 0o640), 'invalid publication size or mode')
    target = Path(directory) / (digest(packet) + '.json')
    fd, temp = tempfile.mkstemp(prefix='.pending-', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, target)
        except FileExistsError:
            require(target.is_file() and not target.is_symlink()
                    and target.read_bytes() == data, 'conflicting transfer publication')
        directory_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        os.unlink(temp)
    return target
