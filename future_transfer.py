"""Sealed-original verification and incremental transfer for V2.2.3."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

from distributed_transfer import (MAX_PAGE, NAME, _batch, _directory, checksum, detached, export, fetch,
                                  name, read_file, require, strict, verify, write_file)
from future_authority import Authority, MAX_BATCH, ZERO, digest_ok

CONFIG = Path("/etc/phoenix-future")
SOURCE_ROOT = Path("/srv/phoenix-future-source")
SOURCE_SPOOL = SOURCE_ROOT / "outbox"
SINK_SPOOL = Path("/srv/phoenix-future/inbox")
JOURNAL = SOURCE_ROOT / "private/collector.sqlite"


def probe_ssh(config):
    """Run the same SSH child as the fetch service without fetching an eligible page."""
    try:
        result = subprocess.run(["/usr/bin/ssh", "-F", str(config), "phoenix-collector-export", "v223-forbidden-command"],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("sandboxed Python could not complete the SSH child probe") from exc
    require(result.returncode == 2 and not result.stdout
            and "only a numbered future research page can be requested" in result.stderr,
            "SSH trust, key restriction or remote command refusal is unverified")
    return {"state": "restricted_ssh_verified"}


def trusted_head(authority, path):
    try:
        prior = json.loads(read_file(path, 128, owner=os.geteuid()))
    except FileNotFoundError:
        prior = [0, ZERO]
    view = authority.load()
    view.require_prefix(prior)
    if tuple(prior) != view.head:
        from distributed_transfer import encode

        write_file(path, encode(view.head), replace=True)
    return view


def verified_batch(authority, journal, journal_pin, spool, limit, now, *, provider_review=None):
    require(digest_ok(journal_pin) and 1 <= limit <= MAX_BATCH, "independent detached journal pin and bounded batch required")
    require(authority.owner_supervised == (provider_review is not None),
            "owner-supervised coverage requires the automated provider review workflow")
    view = authority.load(now)
    policy = view.policy()
    # Use the previous independently signed transfer boundary, not a sender-provided cursor.
    sequence, after = len(view.pages) + 1, view.through
    pages = []
    _directory(spool)
    with detached(journal, None, expected=journal_pin) as source:
        for number in range(sequence, sequence + limit):
            try:
                blob = read_file(spool / name(number), MAX_PAGE)
            except FileNotFoundError:
                break
            expected = checksum(blob)
            _, packet = verify(blob, expected, number, after, policy, now)
            original = _batch(source, view.generation, number, after, through=packet["through"])
            require(original == blob, "candidate differs from independent collector journal")
            pages.append({key: packet[key] for key in ("sequence", "after", "through", "session")} | {"sha256": expected})
            after = packet["through"]
            if provider_review is not None and after == provider_review["terminal"]:
                break
    require(pages, "no contiguous candidate page was supplied for independent review")
    # A different prefix requires a new review. This output is an unsigned proposal only.
    require(authority.load(now).head == view.head, "partition authority changed during batch verification")
    body = {"journal_sha256": journal_pin, "pages": pages}
    if provider_review is not None:
        body["provider_review"] = provider_review
    record = authority.draft("coverage", body, now)
    require(json.loads(record)["previous"] == view.head[1], "partition authority changed before drafting coverage")
    return record


def main():
    from distributed_transfer import TransferWaiting

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--authority", type=Path, default=CONFIG / "authority")
    p.add_argument("--signers", type=Path, default=CONFIG / "review-signers")
    p.add_argument("--pin")
    p.add_argument("--owner-signers", type=Path, default=CONFIG / "owner-signers")
    p.add_argument("--owner-pin", default=os.getenv("AUTHORITY_OWNER_PIN"))
    cmd = p.add_subparsers(dest="command", required=True)
    for action in ("export", "fetch", "serve", "probe-ssh"):
        cmd.add_parser(action)
    review = cmd.add_parser("review-batch")
    review.add_argument("journal", type=Path)
    review.add_argument("journal_pin")
    review.add_argument("candidate_spool", type=Path)
    review.add_argument("--limit", type=int, default=MAX_BATCH)
    seal = cmd.add_parser("seal")
    seal.add_argument("copy", type=Path)
    args = p.parse_args()
    authority = Authority(args.authority, args.signers, args.pin,
                          owner_signers=args.owner_signers, owner_pin=args.owner_pin)
    try:
        if args.command == "probe-ssh":
            print(json.dumps(probe_ssh(CONFIG / "ssh_config")))
            return
        if args.command == "serve":
            requested = os.getenv("SSH_ORIGINAL_COMMAND", "")
            require(NAME.fullmatch(requested), "only a numbered future research page can be requested")
            _directory(SOURCE_SPOOL)
            sys.stdout.buffer.write(read_file(SOURCE_SPOOL / requested, MAX_PAGE))
            return
        if args.command == "review-batch":
            sys.stdout.buffer.write(verified_batch(authority, args.journal, args.journal_pin, args.candidate_spool,
                                                   args.limit, datetime.now(timezone.utc)))
            return
        if args.command == "seal":
            from backup_sets import digest
            from sqlite_snapshot import copy_connection

            require(args.copy.is_absolute() and args.copy.parent.resolve() == args.copy.parent,
                    "use an absolute vacant copy under the independent custody directory")
            with detached(JOURNAL, None) as source:
                copy_connection(source, args.copy)
            print(json.dumps({"sha256": digest(args.copy), "scope": "candidate detached copy only"}))
            return
        if args.command == "export":
            view = trusted_head(authority, SOURCE_SPOOL / "authority-head.json")
            if not view.eligible():
                result = {"state": "waiting", "reason": "independent_development_approval"}
            else:
                result = export(JOURNAL, SOURCE_SPOOL, view.generation, 0, allowed_sessions=view.eligible())
        else:
            def pin_for(sequence):
                view = trusted_head(authority, SINK_SPOOL / "authority-head.json")
                page = view.pages.get(sequence)
                return page["sha256"] if page and page["session"] not in view.holds else None

            result = fetch(SINK_SPOOL, args.authority, CONFIG / "ssh_config", pin_for=pin_for)
    except (BlockingIOError, TransferWaiting, FileNotFoundError) as exc:
        result = {"state": "waiting", "reason": type(exc).__name__}
    except (OSError, TypeError, ValueError, KeyError) as exc:
        p.exit(2, f"Future transfer blocked: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
