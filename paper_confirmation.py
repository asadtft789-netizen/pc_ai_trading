"""Verify independently provisioned confirmations of supervisor execution facts."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

from execution_transfer import sha
from learning_loop import digest
from paper_store import stamp
from research_consumers import ResearchRetry

VERSION = 'phoenix-paper-confirmation/v1'
MAX_BYTES = 1024 * 1024
MAX_ENTRIES = 4096
EVIDENCE = {'fill': 'broker_fill', 'fee': 'broker_fee', 'cancel': 'broker_cancel',
            'abstention': 'supervisor_abstention'}


class PaperEvidencePending(ResearchRetry):
    """The source has no independently available confirmation to consume yet."""


class PaperEvidenceRejected(ValueError):
    """The configured approval does not authorize the supplied evidence."""


def _check(ok, message):
    if not ok:
        raise PaperEvidenceRejected(message)


def _unique_fields(items):
    fields = dict(items)
    _check(len(fields) == len(items), 'duplicate paper confirmation key')
    return fields


def fingerprint(event):
    """Bind immutable source facts, allowing a successor to reissue the same event."""
    channel = event['channel']
    return digest([VERSION, *[channel[k] for k in ('kind', 'source', 'destination', 'account', 'policy')],
                   *[event[k] for k in ('fact', 'at', 'routing_generation', 'payload')]])


@dataclass(frozen=True)
class PaperConfirmation:
    path: Path
    pin: str

    def entries(self):
        _check(sha(self.pin), 'independent paper confirmation pin required')
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except (FileNotFoundError, PermissionError) as exc:
            raise PaperEvidencePending('independent paper confirmation file unavailable') from exc
        except OSError as exc:
            raise PaperEvidenceRejected('invalid paper confirmation file') from exc
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            _check(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_BYTES,
                   'invalid paper confirmation artifact size or type')
            data = stream.read(MAX_BYTES + 1)
        _check(len(data) <= MAX_BYTES and sha256(data).hexdigest() == self.pin,
               'paper confirmation differs from independently pinned bytes')
        try:
            body = json.loads(data, object_pairs_hook=_unique_fields)
            _check(isinstance(body, dict) and body.keys() == {'version', 'facts'} and body['version'] == VERSION
                   and isinstance(body['facts'], dict) and len(body['facts']) <= MAX_ENTRIES,
                   'invalid paper confirmation artifact')
            return body['facts']
        except (TypeError, ValueError, RecursionError) as exc:
            if isinstance(exc, PaperEvidenceRejected):
                raise
            raise PaperEvidenceRejected('invalid paper confirmation JSON') from exc

    def confirm(self, event, checked_at):
        try:
            claim = self.entries().get(event['fact'])
            if claim is None:
                raise PaperEvidencePending('supervisor fact has no independent confirmation')
            _check(isinstance(claim, dict) and claim.get('state') in ('confirmed', 'revoked'),
                   'invalid paper confirmation entry')
            _check(claim['state'] == 'confirmed', 'independent paper confirmation revoked')
            _check(claim.keys() == {'state', 'fingerprint', 'source_sha256', 'received_at', 'strategy_version',
                                   'estimated_fee_usd', 'closed_fill_ids', 'evidence_type'}
                   and sha(claim['source_sha256']) and claim['fingerprint'] == fingerprint(event),
                   'paper fact differs from independent confirmation')
            payload = event['payload']
            _check(EVIDENCE.get(payload['type']) == claim['evidence_type'],
                   'unsupported independent paper evidence type')
            if payload['type'] == 'fee':
                # The original supervisor fee receipt has no basis field.
                # An explicit incompatible label cannot be overridden by a claim.
                _check(payload.get('fee_basis', 'confirmed') == 'confirmed',
                       'a fee estimate cannot confirm settled costs')
            fills = claim['closed_fill_ids']
            _check(fills is None or (payload['type'] == 'fill' and payload['side'] == 'sell'
                   and isinstance(fills, list) and 2 <= len(fills) <= 256
                   and all(type(value) is str and 0 < len(value) <= 180 for value in fills)
                   and len(set(fills)) == len(fills) and fills[-1] == payload['fill_id']),
                   'invalid closed paper lot confirmation')
            _check(sha(claim['strategy_version']) or
                   (claim['strategy_version'] is None and not payload.get('strategy')
                    and payload['type'] == 'abstention'), 'unverified paper strategy version')
            _check(claim['estimated_fee_usd'] is None or payload['type'] == 'fill', 'unexpected paper fee estimate')
            _check(stamp(event['at']) <= stamp(claim['received_at']) <= stamp(checked_at),
                   'invalid paper confirmation chronology')
        except (KeyError, TypeError, OverflowError, ValueError) as exc:
            if isinstance(exc, PaperEvidenceRejected):
                raise
            raise PaperEvidenceRejected('invalid paper confirmation fields') from exc
        return claim


def configured():
    path = os.getenv('PHOENIX_PAPER_CONFIRMATION')
    pin = os.getenv('PHOENIX_PAPER_CONFIRMATION_SHA256')
    if not path and not pin:
        return None
    _check(bool(path and pin) and Path(path).is_absolute(), 'incomplete paper confirmation configuration')
    return PaperConfirmation(Path(path), pin)
