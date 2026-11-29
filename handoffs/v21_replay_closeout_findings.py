"""Run the independent scheduler availability and overlap closeout regressions."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from adaptive_episodes import RECEIPT
from experiment_store import append
from paper_store import db, get, init
from replay_catalog import Catalog, VERSION, approval_bytes
from replay_scheduler import BATCH, DELIVERED, advance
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
    first = tick()["job"]
    assert tick()["state"] == "completed"
    with db(research, True) as c:
        append(c, "consumption", f"equity/{DAY}", {"fixture": True})
    observed = [tick() for _ in range(4)]
    with db(research) as c:
        # Independently exercise admission for the unrelated approved entry.
        assert catalog.tape(c, entries[1])
        jobs, = c.execute("SELECT count(*) FROM research_jobs WHERE batch=?", (BATCH,)).fetchone()
        receipts, = c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (RECEIPT,)).fetchone()
        reserved = get(c, "development_reserved/" + NOW.date().isoformat())
        terminal = c.execute("SELECT 1 FROM experiment_records WHERE kind=? AND id=?", (DELIVERED, first)).fetchone()
        unauthorized = c.execute("SELECT 1 FROM experiment_records WHERE kind=? AND id LIKE ?",
                                 (RECEIPT, observed[0]["experiment"] + "/%")).fetchone()
    print(f"blocked head probe: {[r['state'] for r in observed]}, jobs={jobs}, receipts={receipts}, debits={reserved}")
    assert [r["state"] for r in observed] == ["quarantined", "registered", "completed", "delivered"]
    assert "consumed" in observed[0]["reason"] and terminal and not unauthorized
    assert (jobs, receipts, int(reserved)) == (2, 3, 2)
    return False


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
    assert groups == 1
    return False


class ReplayCloseoutFindings(unittest.TestCase):
    def test_consumed_head_does_not_block_later_work(self):
        with TemporaryDirectory() as tmp:
            self.assertFalse(blocked_delivery(Path(tmp)))

    def test_archive_aliases_share_one_source_group(self):
        with TemporaryDirectory() as tmp:
            self.assertFalse(archive_aliases(Path(tmp)))


def main():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "blocked").mkdir()
        (root / "alias").mkdir()
        failures = [blocked_delivery(root / "blocked"), archive_aliases(root / "alias")]
    return int(any(failures))


if __name__ == "__main__":
    raise SystemExit(main())
