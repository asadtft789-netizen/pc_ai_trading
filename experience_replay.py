"""Offline V2 replay entry point and immutable evidence delivery."""
from contextlib import contextmanager
from dataclasses import asdict
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from hashlib import sha256
from importlib.metadata import version
from itertools import combinations
import json
from pathlib import Path
import sqlite3

from learning_loop import digest, encode, require
from portfolio_events import ExecutionPolicy, VERSION as POLICY_VERSION

from experience_execution import FACT_PRECISION, Arm, ReplayAssumptions, SimulatedArm, StrategyAdapter, feature_key
from experience_tape import FeatureSample, ReplayTape, ReplayTick, TapeCursor, canonical, label, restore_tape, session_ticks

__all__ = ["Arm", "ReplayAssumptions", "FeatureSample", "ReplayTape", "ReplayTick",
           "session_ticks", "feature_key", "run_replay", "resume_replay", "read_evidence", "read_manifest", "ENDPOINT"]

ENDPOINT = "phoenix-experience-replay/v2"
APPLICATION_ID = 0x50485232
MAX_ARMS = 8
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
DECIMAL_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)
SOURCE_FILES = (
    "experience_replay.py", "experience_tape.py", "experience_execution.py",
    "portfolio_account.py", "portfolio_events.py", "portfolio_policy.py", "portfolio_lineage.py",
    "config.py", "research_spec.py", "hourly_features.py", "learning_loop.py", "requirements-verified.txt",
    "experience_discovery.py", "feature_discovery.py", "feature_discovery_panel.py", "feature_expression.py",
)
CAUTION = ("Descriptive policy comparison under shared simulation assumptions. "
           "Overlapping opportunities are dependent and causal effects in markets are unestablished.")
SCHEMA = (
    """CREATE TABLE replay_experiments (
           id TEXT PRIMARY KEY, manifest TEXT NOT NULL, tape TEXT NOT NULL
       ) WITHOUT ROWID""",
    """CREATE TABLE replay_steps (
           experiment TEXT NOT NULL REFERENCES replay_experiments(id), tick INTEGER NOT NULL,
           previous TEXT NOT NULL, seal TEXT NOT NULL, result TEXT NOT NULL,
           PRIMARY KEY (experiment, tick)
       ) WITHOUT ROWID""",
    """CREATE TABLE replay_evidence (
           experiment TEXT NOT NULL, tick INTEGER NOT NULL, sequence INTEGER NOT NULL,
           identity TEXT NOT NULL, body TEXT NOT NULL, body_hash TEXT NOT NULL, PRIMARY KEY (experiment, sequence),
           UNIQUE (experiment, identity),
           FOREIGN KEY (experiment, tick) REFERENCES replay_steps(experiment, tick)
       ) WITHOUT ROWID""",
    "CREATE INDEX replay_evidence_by_tick ON replay_evidence (experiment, tick, sequence)",
)


@contextmanager
def _connection(path, *, writer=False):
    target = Path(path)
    require(not target.is_symlink(), "replay store must be a separate file")
    connection = sqlite3.connect(target if writer else target.resolve().as_uri() + "?mode=ro",
                                 uri=not writer, isolation_level=None, timeout=10)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        if writer:
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("BEGIN IMMEDIATE")
        else:
            connection.execute("BEGIN")
        application_id, = connection.execute("PRAGMA application_id").fetchone()
        if not application_id and writer:
            require(connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None,
                    "replay must use a separate experimental store")
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            for statement in SCHEMA:
                connection.execute(statement)
            for table in ("replay_experiments", "replay_steps", "replay_evidence"):
                for action in ("UPDATE", "DELETE"):
                    connection.execute(
                        f"CREATE TRIGGER freeze_{table}_{action} BEFORE {action} ON {table} "
                        "BEGIN SELECT RAISE(ABORT, 'immutable replay record'); END")
        else:
            require(application_id == APPLICATION_ID, "expected separate V2 replay store")
        yield connection
        connection.commit()
    finally:
        connection.close()


def _source():
    root = Path(__file__).resolve().parent
    return {name: sha256((root / name).read_bytes()).hexdigest() for name in SOURCE_FILES}


def _model(tape, arms, assumptions):
    require(isinstance(assumptions, ReplayAssumptions), "expected registered replay assumptions")
    arms = tuple(arms)
    require(1 <= len(arms) <= MAX_ARMS
            and all(isinstance(arm, Arm) and label(arm.name) for arm in arms)
            and len({arm.name for arm in arms}) == len(arms), "invalid or duplicate replay arms")
    named = sorted((Arm(arm.name, json.loads(encode(arm.strategy))) for arm in arms), key=lambda arm: arm.name)
    adapters = {arm.name: StrategyAdapter(arm.strategy, tape.feature_schema, tape.ticks[0].at) for arm in named}
    policy = ExecutionPolicy(fee_per_order=assumptions.fee_per_order, scenario_bps=assumptions.fee_bps)
    tape_payload = canonical(asdict(tape))
    tape_text = encode(tape_payload)
    require(len(tape_text.encode()) <= MAX_ARCHIVE_BYTES, "replay tape exceeds retained archive bound")
    tape_identity = digest(tape_payload)
    manifest = canonical(
        {"endpoint": ENDPOINT, "tape": tape_identity, "origin": tape.origin, "archive": tape.archive,
         "feature_schema": tape.feature_schema, "assumptions": asdict(assumptions),
         "policy_version": POLICY_VERSION, "policy": asdict(policy), "source": _source(),
         "numeric_runtime": {name: version(name) for name in ("numpy", "pandas")},
         "decimal": {"precision": DECIMAL_CONTEXT.prec, "rounding": DECIMAL_CONTEXT.rounding,
                     "facts_precision": FACT_PRECISION},
         "arms": [{**asdict(arm), "strategy_identity": adapters[arm.name].identity} for arm in named],
         "claim": "experimental_simulation_only"})
    identity = digest(manifest)
    return identity, manifest, tape_text, {
        name: SimulatedArm(name, adapter, policy, assumptions, identity, tape_identity)
        for name, adapter in adapters.items()
    }


def _register(path, identity, manifest, tape):
    text = encode(manifest)
    with _connection(path, writer=True) as db:
        row = db.execute("SELECT manifest, tape FROM replay_experiments WHERE id = ?", (identity,)).fetchone()
        if row is None:
            db.execute("INSERT INTO replay_experiments VALUES (?, ?, ?)", (identity, text, tape))
        else:
            require(row == (text, tape), "replay experiment identity conflict")


def _commit(db, experiment, tick, previous, seal, result, records, offset):
    row = db.execute("SELECT previous, seal, result FROM replay_steps WHERE experiment = ? AND tick = ?",
                     (experiment, tick)).fetchone()
    expected = (previous, seal, result)
    packets = [(offset + n, record["id"], encode(record), digest(record)) for n, record in enumerate(records, 1)]
    if row is not None:
        require(row == expected, "changed replay checkpoint")
        retained = db.execute(
            "SELECT sequence, identity, body, body_hash FROM replay_evidence WHERE experiment = ? AND tick = ? ORDER BY sequence",
            (experiment, tick)).fetchall()
        require(retained == packets, "changed evidence checkpoint")
        return
    head = db.execute("SELECT tick, seal FROM replay_steps WHERE experiment = ? ORDER BY tick DESC LIMIT 1",
                      (experiment,)).fetchone()
    require(head == ((tick - 1, previous) if tick else None), "missing or changed replay prefix")
    db.execute("INSERT INTO replay_steps VALUES (?, ?, ?, ?, ?)", (experiment, tick, *expected))
    db.executemany("INSERT INTO replay_evidence VALUES (?, ?, ?, ?, ?, ?)",
                   [(experiment, tick, *packet) for packet in packets])


def comparable_net(episode):
    """Resolve the known hypothetical cash outcome for a comparable episode."""
    if (episode.get("complete") is True and episode.get("outcome") in ("closed", "no_trade")
            and episode.get("decision_reason") not in ("missing_features", "unready_features", "missing_atr")):
        return episode.get("net_usd")
    return None


def comparison_delta(left, right):
    if left is None or right is None:
        return None
    with localcontext(DECIMAL_CONTEXT) as context:
        context.prec = FACT_PRECISION
        return Decimal(left) - Decimal(right)


def _paired(experiment, pending, episode, arm_count):
    key = episode["opportunity_id"]
    cohort = pending.setdefault(key, {})
    cohort[episode["arm"]] = episode
    if len(cohort) != arm_count:
        return ()
    del pending[key]
    pairs = []
    for left, right in combinations((cohort[name] for name in sorted(cohort)), 2):
        value = comparison_delta(comparable_net(left), comparable_net(right))
        pairs.append({"kind": "paired/v2", "id": digest([experiment, key, "paired", left["arm"], right["arm"]]),
                      "opportunity_id": key, "left_arm": left["arm"], "right_arm": right["arm"],
                      "left_episode": left["id"], "right_episode": right["id"],
                      "left_decision": left["decision"], "right_decision": right["decision"],
                      "left_minus_right_usd": value,
                      "completeness": "observed_simulated_outcomes" if value is not None else "inconclusive",
                      "claim": CAUTION})
    return pairs


def run_replay(path, tape, arms, assumptions, *, through=None):
    """Replay an immutable experiment through an inclusive poll index and return its checkpoint."""
    return _run(path, tape, arms, assumptions, through)


def _run(path, tape, arms, assumptions, through, expected_id=None):
    with localcontext(DECIMAL_CONTEXT):
        # Validate the full declared grid before establishing a run identity. Execution
        # below uses a separate cursor that never accesses the future validation state.
        validator = TapeCursor(tape)
        for tick in tape.ticks:
            validator.step(tick)
        last = len(tape.ticks) - 1
        end = last if through is None else through
        require(type(end) is int and 0 <= end <= last, "invalid replay checkpoint index")
        identity, manifest, tape_text, models = _model(tape, arms, assumptions)
        require(expected_id is None or identity == expected_id, "resume requires the pinned replay source and inputs")
        _register(path, identity, manifest, tape_text)
        cursor = TapeCursor(tape)
        pairs = {}
        previous = identity
        offset = 0
        for index, tick in enumerate(tape.ticks[:end + 1]):
            frame, market, samples = cursor.step(tick)
            evidence = []
            for model in models.values():
                for episode in model.step(tick, index, frame, market, samples, index == last):
                    evidence.append(episode)
                    evidence.extend(_paired(identity, pairs, episode, len(models)))
            body = canonical({"at": tick.at, "arms": {name: model.summary() for name, model in models.items()},
                              "evidence_count": offset + len(evidence)})
            packets = canonical(evidence)
            seal = digest([previous, index, body, packets])
            with _connection(path, writer=True) as db:
                _commit(db, identity, index, previous, seal, encode(body), packets, offset)
            previous = seal
            offset += len(packets)
        return {"endpoint": ENDPOINT, "id": identity, "checkpoint": end, "seal": seal,
                "complete": end == last, "claim": CAUTION, **body}


def resume_replay(path, experiment_id, *, through=None):
    """Resume using only the retained run declaration and tape in the private store."""
    manifest = read_manifest(path, experiment_id)
    with _connection(path) as db:
        tape_text, = db.execute("SELECT tape FROM replay_experiments WHERE id = ?", (experiment_id,)).fetchone()
    payload = json.loads(tape_text)
    require(digest(payload) == manifest["tape"], "changed retained replay tape")
    arms = tuple(Arm(item["name"], item["strategy"]) for item in manifest["arms"])
    rules = ReplayAssumptions(**{
        key: Decimal(value) if isinstance(value, str) else value for key, value in manifest["assumptions"].items()
    })
    return _run(path, restore_tape(payload), arms, rules, through, expected_id=experiment_id)


def read_manifest(path, experiment_id):
    """Resolve the common archive, assumptions and policy behind an evidence stream."""
    with _connection(path) as db:
        row = db.execute("SELECT manifest FROM replay_experiments WHERE id = ?", (experiment_id,)).fetchone()
    require(row is not None, "unknown replay experiment")
    manifest = json.loads(row[0])
    require(digest(manifest) == experiment_id, "changed replay experiment manifest")
    return manifest


def read_evidence(path, experiment_id, *, after=0, limit=100):
    """Return one durable delivery page. Re-reading a cursor returns identical IDs and bodies."""
    require(type(after) is int and 0 <= after < 2**63 and type(limit) is int and 1 <= limit <= 1000,
            "invalid replay evidence cursor")
    with _connection(path) as db:
        require(db.execute("SELECT 1 FROM replay_experiments WHERE id = ?", (experiment_id,)).fetchone()
                is not None, "unknown replay experiment")
        head = db.execute("SELECT max(sequence) FROM replay_evidence WHERE experiment = ?",
                          (experiment_id,)).fetchone()[0]
        require(after <= (head or 0), "replay evidence cursor exceeds retained sequence")
        rows = db.execute(
            "SELECT sequence, identity, body, body_hash FROM replay_evidence WHERE experiment = ? AND sequence > ? "
            "ORDER BY sequence LIMIT ?", (experiment_id, after, limit)).fetchall()
    result = []
    for expected, (sequence, identity, body, body_hash) in enumerate(rows, after + 1):
        decoded = json.loads(body)
        require(sequence == expected and decoded["id"] == identity and digest(decoded) == body_hash,
                "changed or missing replay evidence")
        result.append({"sequence": sequence, "id": identity, "experiment_id": experiment_id, "body_hash": body_hash, "body": decoded})
    return result
