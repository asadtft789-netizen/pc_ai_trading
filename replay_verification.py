"""Verify scheduled output against approved source and an independently rebuilt journal."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from discovery_claims import audit_episode
from experience_replay import _connection, run_replay
from learning_loop import digest, encode
from replay_catalog import check

VERSION = "phoenix-replay-verification/v1"


def _journal(path, identity, checkpoints, maximum):
    roots = hashlib.sha256()
    with _connection(path) as c:
        declaration = c.execute("SELECT manifest,tape FROM replay_experiments WHERE id=?", (identity,)).fetchone()
        check(declaration is not None, "missing experiment journal")
        roots.update(encode(declaration).encode())
        count = 0
        for tick, prev, seal, result in c.execute(
                "SELECT tick,previous,seal,result FROM replay_steps WHERE experiment=? ORDER BY tick", (identity,)):
            check(tick == count and count < checkpoints, "missing or extra replay checkpoint")
            roots.update(encode([tick, prev, seal, result]).encode())
            count += 1
        check(count == checkpoints, "incomplete replay journal")
        rows = []
        for tick, sequence, key, body, body_hash in c.execute(
                """SELECT tick,sequence,identity,body,body_hash FROM replay_evidence
                   WHERE experiment=? ORDER BY sequence""", (identity,)):
            check(sequence == len(rows) + 1 and sequence <= maximum, "missing or excessive replay evidence")
            parsed = json.loads(body)
            check(digest(parsed) == body_hash and parsed["id"] == key, "changed replay evidence bytes")
            roots.update(encode([tick, sequence, key, body, body_hash]).encode())
            rows.append((key, body_hash, parsed))
    return roots.hexdigest(), rows


def verify(producer, observed, tape, arms, assumptions, request, *, scratch):
    """Use approved inputs, independently of the producer's embedded tape or its claims."""
    count = len(tape.ticks)
    # Two arms yield two episodes and one pair per symbol per completed cut.
    maximum = sum(tick.cut is not None for tick in tape.ticks) * len(tape.symbols) * 3
    with TemporaryDirectory(dir=scratch, prefix=".replay-verify-") as work:
        reference = Path(work) / "reference.sqlite"
        expected = run_replay(reference, tape, arms, assumptions)
        check(expected == observed, "reported output differs from independently replayed source")
        expected_root, expected_rows = _journal(reference, expected["id"], count, maximum)
        observed_root, _ = _journal(producer, expected["id"], count, maximum)
        check(expected_root == observed_root, "execution journal differs from independently replayed source")
    for _, _, body in expected_rows:
        if body["kind"] == "episode/v2":
            audit_episode(body)
    questions = sorted({
        "execution_uncertainty" if not body["complete"] else "loss_cost_sensitivity"
        for _, _, body in expected_rows if body["kind"] == "episode/v2"
        and (not body["complete"] or body["outcome"] == "closed" and body["net_usd"].startswith("-"))
    })
    return {"version": VERSION, "request": digest(request), "experiment": expected["id"],
            "tape": request["tape"], "journal": expected_root, "ending_seal": expected["seal"],
            "rows": [[key, body_hash] for key, body_hash, _ in expected_rows], "investigations": questions}
