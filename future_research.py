"""Persistent receipt-aware intelligence isolated from historical authority."""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path

from distributed_research import BINDING, CURSOR, REPORT, STATUS, _assert_bound, _binding, run
from distributed_transfer import encode, exclusive, require
from experiment_store import DEVELOPMENT_EXPOSURE, EXPLORATORY_SCOPE, OVERLAP_QUARANTINE, append, needed, read
from future_authority import Authority, OWNER_EXPLORATION, ZERO
from paper_store import db, get, init, put

ROOT = Path("/srv/phoenix-future/research")
LEDGER = ROOT / "research.sqlite"
BOOTSTRAP, HEAD = "future_research_bootstrap/v1", "future_authority_head/v1"


@dataclass
class FutureInputs:
    spool: Path
    owner: int
    authority: Authority
    view: object = None

    @property
    def pin(self):
        return self.view.head[1]

    def approval(self):
        return self.view.policy()

    def page_pin(self, sequence):
        page = self.view.pages.get(sequence)
        return page["sha256"] if page and page["session"] not in self.view.holds else None

    def refresh(self, path):
        current = self.authority.load()
        with db(path, True) as c:
            needed(c, BOOTSTRAP, "purpose")
            if current.profile == OWNER_EXPLORATION:
                require(get(c, "operational_store_id") == current.ledger,
                        "research ledger differs from the owner-signed vacant store identity")
            prior = json.loads(get(c, HEAD, encode([0, ZERO])))
            current.require_prefix(prior)
            if current.head != tuple(prior):
                current.calendar()
                # Keep the observed head even when it suspends all subsequent writes.
                put(c, HEAD, encode(current.head).decode())
            if current.exploration:
                cohort = {"profile": current.profile, "authorization": current.exploration, "generation": current.generation,
                          "cohort": sorted(current.development), "confirmatory": False}
                if current.profile == OWNER_EXPLORATION:
                    cohort["validation"] = "owner_supervised_automated_checks"
                    cohort["ledger"] = current.ledger
                if read(c, EXPLORATORY_SCOPE, "purpose") is None:
                    require(c.execute("SELECT count(*) FROM experiment_records").fetchone()[0] == 1,
                            "exploration requires the original empty future ledger")
                append(c, EXPLORATORY_SCOPE, "purpose", cohort)
                for session, opens in current.development.items():
                    append(c, DEVELOPMENT_EXPOSURE, "equity/" + session,
                           {"authorization": current.exploration, "opens_at": opens, "confirmatory": False})
                for session, event in current.overlaps.items():
                    append(c, OVERLAP_QUARANTINE, "equity/" + session, {**event, "authorization": current.exploration,
                                                                     "quarantined_cohort": cohort["cohort"]})
                if current.overlaps:
                    put(c, STATUS, encode({"state": "quarantined", "reason": "late_discovered_overlap",
                                          "cohort": cohort["cohort"], "authority": current.head[1]}).decode())
        require(not current.overlaps, "late overlap quarantined this exploratory cohort; evidence remains retained")
        approval = current.policy()
        require(approval["development"], "no independently signed development sessions")
        with db(path, True) as c:
            if read(c, BINDING, "source") is None:
                append(c, BINDING, "source", _binding(approval))
                put(c, CURSOR, encode({"sequence": 0, "through": 0}).decode())
            _assert_bound(c, approval)
            received = json.loads(get(c, CURSOR))
            require(not any(index <= received["sequence"] and page["session"] in current.holds
                            for index, page in current.pages.items()), "admitted evidence was placed on hold; supervisor review required")
        self.view = current


def initialize_empty(path):
    with exclusive(path.parent / ".future-init.lock"):
        require(path.resolve() == path and not path.exists() and not path.is_symlink(), "future ledger path must be vacant")
        init(path, role="research")
        with db(path, True) as c:
            append(c, BOOTSTRAP, "purpose", {"scope": "future-research-only", "historical_import": False})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("init", "run", "status"))
    p.add_argument("--pin")
    p.add_argument("--spool-owner", type=int)
    args = p.parse_args()
    if args.command == "init":
        initialize_empty(LEDGER)
        return
    if args.command == "status":
        with db(LEDGER) as c:
            print(json.dumps({"cursor": json.loads(get(c, CURSOR, "{}")), "status": json.loads(get(c, STATUS, "{}")),
                              "daily_report": json.loads(get(c, REPORT, "{}")),
                              "authority_head": json.loads(get(c, HEAD, "[0,null]")),
                              "exploration": read(c, EXPLORATORY_SCOPE, "purpose")}, sort_keys=True))
        return
    require(type(args.spool_owner) is int and args.spool_owner > 0, "dedicated fetch identity required")
    config = Path("/etc/phoenix-future")
    inputs = FutureInputs(ROOT.parent / "inbox", args.spool_owner,
                          Authority(config / "authority", config / "review-signers", args.pin,
                                    owner_signers=config / "owner-signers", owner_pin=os.getenv("AUTHORITY_OWNER_PIN")))
    run(LEDGER, inputs, ROOT / "reports", before_tick=lambda: inputs.refresh(LEDGER))


if __name__ == "__main__":
    main()
