"""Verify scheduled output against approved source and an independently rebuilt journal."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from discovery_claims import audit_episode
from experience_replay import _connection, run_replay
from learning_loop import digest, encode
from replay_admission import compare_journals
from replay_catalog import ReplayRejected, check
from experiment_store import ExperimentIntegrityError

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
        questions = set()
        for tick, sequence, key, body, body_hash in c.execute(
                """SELECT tick,sequence,identity,body,body_hash FROM replay_evidence
                   WHERE experiment=? ORDER BY sequence""", (identity,)):
            check(sequence == len(rows) + 1 and sequence <= maximum, "missing or excessive replay evidence")
            parsed = json.loads(body)
            check(digest(parsed) == body_hash and parsed["id"] == key, "changed replay evidence bytes")
            roots.update(encode([tick, sequence, key, body, body_hash]).encode())
            rows.append([key, body_hash])
            if parsed["kind"] == "episode/v2":
                audit_episode(parsed)
                if not parsed["complete"]:
                    questions.add("execution_uncertainty")
                elif parsed["outcome"] == "closed" and parsed["net_usd"].startswith("-"):
                    questions.add("loss_latency_sensitivity")
    return roots.hexdigest(), rows, sorted(questions)


def verify(producer, observed, tape, arms, assumptions, request, *, scratch):
    """Use approved inputs, independently of the producer's embedded tape or its claims."""
    count = len(tape.ticks)
    # Two arms yield two episodes and one pair per symbol per completed cut.
    maximum = sum(tick.cut is not None for tick in tape.ticks) * len(tape.symbols) * 3
    with TemporaryDirectory(dir=scratch, prefix=".replay-verify-") as work:
        reference = Path(work) / "reference.sqlite"
        expected = run_replay(reference, tape, arms, assumptions)
        check(observed is None or expected == observed, "reported output differs from independently replayed source")
        expected_root, expected_rows, questions = _journal(reference, expected["id"], count, maximum)
        try:
            with _connection(producer) as source, _connection(reference) as fresh:
                compare_journals(source, fresh, expected["id"])
        except ExperimentIntegrityError as exc:
            raise ReplayRejected(str(exc)) from exc
    return {"version": VERSION, "request": digest(request), "experiment": expected["id"],
            "tape": request["tape"], "journal": expected_root, "ending_seal": expected["seal"],
            "rows": expected_rows, "investigations": questions}
