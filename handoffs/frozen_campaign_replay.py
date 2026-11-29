"""Cross-check a frozen campaign across two exact source revisions."""
import argparse
import json
from pathlib import Path

from campaign_evidence import close_campaign
from campaign_registry import frozen_campaign
from paper_store import db
from sqlite_snapshot import copy_verified
import test_experiment_validation as fixtures


def inventory(path):
    with db(path) as connection:
        return [list(row) for row in connection.execute(
            "SELECT kind,id,body,sha256 FROM experiment_records ORDER BY kind,id"
        )]


def prepare(out):
    out.mkdir()
    fixture = fixtures.Tournament()
    fixture.setUp()
    try:
        cid,manifest,_ = fixture.start()
        fixture.fill(cid,manifest,next(iter(manifest["candidates"])))
        before = inventory(fixture.path)
        copy_verified(fixture.path,out/"frozen.sqlite")
        decision = fixture.finish(cid,manifest)
        payload = dict(cid=cid,manifest=manifest,before=before,decision=decision,
                       after=inventory(fixture.path))
        (out/"expected.json").write_text(json.dumps(payload))
    finally:
        fixture.doCleanups()


def check(out):
    expected = json.loads((out/"expected.json").read_text())
    restored = copy_verified(out/"frozen.sqlite",out/"reviewed.sqlite")
    cid = expected["cid"]
    assert inventory(restored) == expected["before"], "frozen inputs changed"
    manifest = frozen_campaign(restored,cid)
    assert manifest == expected["manifest"], "registered identity changed"
    result = close_campaign(restored,cid,clock=lambda:manifest["calendar"][-1][2]+121)
    assert result == expected["decision"], "comparisons or certificate identity changed"
    assert inventory(restored) == expected["after"], "legacy close altered the experiment ledger"
    print("Exact frozen manifest, budget, receipts, comparisons, certificates and ledger match.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","check"))
    parser.add_argument("directory",type=Path)
    args = parser.parse_args()
    (prepare if args.action=="prepare" else check)(args.directory)
