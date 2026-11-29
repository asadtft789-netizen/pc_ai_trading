"""Describe source reuse without treating a new archive label as independent data."""
from zoneinfo import ZoneInfo

from experiment_store import append, read
from learning_loop import digest, encode
from experience_tape import canonical

SOURCE = "replay_normalized_source/v1"
EXCHANGE = ZoneInfo("America/New_York")


def retain(c, experiment, tape, entry):
    observations = set()
    sessions = {"/".join(dep) for dep in entry["dependencies"]}
    for tick in tape.ticks:
        sessions.add("equity/" + tick.session_open.astimezone(EXCHANGE).date().isoformat())
        for q, _ in tick.quotes:
            observations.add(encode(canonical(["quote", q.symbol, q.at, q.bid, q.ask])))
        for sample in tick.features:
            observations.add(encode(canonical(["features", sample.symbol, sample.start, sample.end,
                                               sample.atr, sorted(sample.values)])))
    source = digest(["normalized-replay-observations/v1", sorted(observations)])
    append(c, SOURCE, experiment, {"source": source, "sessions": sorted(sessions)})
    return source


def describe(c, experiment):
    source = read(c, SOURCE, experiment)
    if source is None:
        return {"relation": "unknown", "source": None}
    exact = c.execute("""SELECT 1 FROM experiment_records WHERE kind=? AND id<>?
        AND json_extract(body,'$.source')=? LIMIT 1""", (SOURCE, experiment, source["source"])).fetchone()
    other = c.execute("""SELECT 1 FROM experiment_records r
        JOIN json_each(r.body,'$.sessions') s
        WHERE r.kind=? AND r.id<>? AND json_extract(r.body,'$.source')<>?
          AND s.value IN (SELECT value FROM json_each(?))
        LIMIT 1""", (SOURCE, experiment, source["source"], encode(source["sessions"]))).fetchone()
    relation = ("identical normalized observations" if exact else
                "potentially overlapping inputs" if other else "unknown")
    return {"source": source["source"], "relation": relation, "other_overlap": bool(other)}
