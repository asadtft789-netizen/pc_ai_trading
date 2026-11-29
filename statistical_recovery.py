"""Read-only statistical recovery checks for the restore orchestrator.

The caller must obtain fresh, authenticated heads independently of the restored
database. A checksum or a successfully verified chain does not authenticate
a head or prove that it is current. This module never opens a writer gate.
"""
from dataclasses import dataclass
import json
import re

from learning_loop import digest


def experiment_state_digest(connection):
    """Commit to the complete experiment projection in a single read snapshot."""
    records = []
    for kind, identity, body, recorded in connection.execute(
        "SELECT kind,id,body,sha256 FROM experiment_records ORDER BY kind,id"
    ):
        actual = digest([kind, identity, json.loads(body)])
        if actual != recorded:
            raise ValueError("experiment record digest mismatch")
        records.append([kind, identity, actual])
    return digest(["phoenix-experiment-state-v1", records])


@dataclass(frozen=True)
class CoverageHead:
    stream: str
    ledger: str
    generation: int
    sequence: int
    tip: str
    state_digest: str


@dataclass(frozen=True)
class CommitLink:
    sequence: int
    previous: str
    transaction: str
    state_digest: str


def verify_coverage(restored_state_digest, anchor, terminal, suffix):
    """Check exact ordered suffix coverage and the restored projection.

    Heads describe the pre-recovery authority generation. The new generation
    must be allocated and bound by the supervisor after all streams pass.
    Transaction identities are canonical source commit IDs. The external
    journal is responsible for transactional capture and identity uniqueness
    across the anchor, and for rejecting duplicate logical events.
    """
    if terminal is None or anchor is None:
        raise ValueError("authoritative coverage unknown")
    stream = (anchor.stream, anchor.ledger, anchor.generation)
    if (stream != (terminal.stream, terminal.ledger, terminal.generation)
            or not all(isinstance(value, str) and value for value in stream[:2])
            or type(anchor.generation) is not int or type(terminal.generation) is not int
            or anchor.generation < 0
            or type(anchor.sequence) is not int or type(terminal.sequence) is not int
            or not 0 <= anchor.sequence <= terminal.sequence):
        raise ValueError("mismatched recovery authority")
    hashes = (restored_state_digest, anchor.tip, anchor.state_digest, terminal.tip, terminal.state_digest)
    if any(not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value) for value in hashes):
        raise ValueError("invalid recovery digest")

    sequence, tip, state = anchor.sequence, anchor.tip, anchor.state_digest
    transactions = set()
    for link in suffix:
        if (type(link.sequence) is not int or link.sequence != sequence + 1 or link.previous != tip
                or link.sequence > terminal.sequence):
            raise ValueError("noncontiguous or reordered recovery commits")
        if any(not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
               for value in (link.transaction, link.state_digest)):
            raise ValueError("invalid commit digest")
        if link.transaction in transactions:
            raise ValueError("duplicate recovery transaction")
        transactions.add(link.transaction)
        sequence, state = link.sequence, link.state_digest
        tip = digest(["phoenix-statistical-commit-v1", *stream, sequence, tip, link.transaction, state])

    if (sequence, tip, state) != (terminal.sequence, terminal.tip, terminal.state_digest):
        raise ValueError("terminal commit coverage incomplete")
    if restored_state_digest != state:
        raise ValueError("restored projection does not match authoritative head")
