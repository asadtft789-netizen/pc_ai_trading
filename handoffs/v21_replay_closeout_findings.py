"""Reproduce open scheduler availability and overlap findings on disposable fixtures."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from adaptive_episodes import RECEIPT
from experiment_store import append
from paper_store import db, get, init
from replay_catalog import Catalog, VERSION, approval_bytes
from replay_scheduler import BATCH, advance
from test_replay_scheduler import ADMITTED, approved, scenario

DAY = "2026-11-25"
NOW = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)
CLOCK = NOW.timestamp()


def make_catalog(root, first, second):
    data, rules = scenario()
    left, _ = approved(root, data, rules, name="first", dependencies=first)
    right, _ = approved(root, data, rules, name="second", dependencies=second)
    entries = [*left.entries().values(), *right.entries().values()]
    body = approval_bytes({"version": VERSION, "entries": entries})
    path = root / "trusted-fixture.json"
    path.write_bytes(body)
    return Catalog(path, sha256(body).hexdigest()), entries


def blocked_delivery(root):
    catalog, entries = make_catalog(root, [("equity", DAY)], [])
    research = init(root / "research.sqlite", role="research")

    def tick():
        return advance(research, catalog, admission=ADMITTED, clock=lambda: CLOCK)

    with db(research, True) as c:
        append(c, "partition", f"equity/{DAY}", {"role": "development"})
    assert [tick()["state"] for _ in range(2)] == ["registered", "completed"]
    with db(research, True) as c:
        append(c, "consumption", f"equity/{DAY}", {"fixture": True})
    observed = [tick() for _ in range(3)]
    with db(research) as c:
        # Independently exercise admission for the unrelated approved entry.
        assert catalog.tape(c, entries[1])
        jobs, = c.execute("SELECT count(*) FROM research_jobs WHERE batch=?", (BATCH,)).fetchone()
        receipts, = c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)).fetchone()
        reserved = get(c, "development_reserved/" + NOW.date().isoformat())
    print(f"blocked head probe: {[r['state'] for r in observed]}, jobs={jobs}, receipts={receipts}, debits={reserved}")
    return all(r["state"] == "blocked" and "consumed" in r["reason"] for r in observed) and jobs == 1 and receipts == 0


def archive_aliases(root):
    catalog, _ = make_catalog(root, [], [])
    research = init(root / "research.sqlite", role="research")
    steps = [advance(research, catalog, admission=ADMITTED, clock=lambda: CLOCK)["state"] for _ in range(14)]
    assert steps == ["registered", "completed", "delivered"] * 4 + ["idle", "idle"], steps
    with db(research) as c:
        groups, losses = c.execute("""SELECT count(DISTINCT evidence_set), count(*) FROM research_evidence
            WHERE kind='loss'""").fetchone()
        net = list(c.execute("""SELECT DISTINCT json_extract(facts,'$.episode.net_usd') FROM research_evidence
            WHERE kind='loss' """))
    print(f"identical market tape in two approved archives: {groups} dependence groups across {losses} losses")
    assert len(net) == 1
    return groups == 2


def main():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "blocked").mkdir()
        (root / "alias").mkdir()
        failures = [blocked_delivery(root / "blocked"), archive_aliases(root / "alias")]
    return int(any(failures))


if __name__ == "__main__":
    raise SystemExit(main())
