"""Independently corroborate one finalized, signed future session with Alpaca IEX."""

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path

from collector_alpaca import AlpacaData, AlpacaHTTPS, FeedError, credentials
from distributed_transfer import TransferWaiting, checksum, detached, encode, read_file, require, strict
from future_authority import Authority, MAX_BATCH, OWNER_EXPLORATION, digest_ok
from future_transfer import verified_batch
from market_data_collector import SYMBOLS, _get, verify_journal
from market_time import equity_sessions


def collect_day(provider, opened, closed, persist):
    """Fetch disjoint windows small enough for the existing bounded data client."""
    actual = {}
    first = opened
    while first < closed:
        stop = min(first + timedelta(minutes=30), closed)
        rows, _ = provider.fetch("bars", SYMBOLS, persist, first=first, stop=stop)
        for _, symbol, event, fields, _ in rows:
            key = (symbol, event.value)
            require(key not in actual, "duplicate bar in the independent provider result")
            actual[key] = checksum(encode(fields))
        first = stop
    return actual


def compare(expected, retained, provider):
    require(retained.keys() <= expected and provider.keys() <= expected, "bar outside the reviewed session or cohort")
    missing = {"both_missing": expected - (retained.keys() | provider.keys()),
               "collector_only": retained.keys() - provider.keys(),
               "provider_only": provider.keys() - retained.keys()}
    different = {key for key in retained.keys() & provider.keys() if provider[key] not in retained[key]}
    disputed = {key for key, values in retained.items() if len(values) > 1}
    problems = missing["collector_only"] or missing["provider_only"] or different
    return {"state": "hold" if problems or not provider else "corroborated",
            "expected": len(expected), "retained": len(retained), "provider": len(provider),
            **{label: sorted(keys) for label, keys in missing.items()},
            "version_mismatch": sorted(different), "disputed": sorted(disputed)}


def owner_credentials(view, disposition_path, keys):
    raw = read_file(disposition_path, 32768)
    require(checksum(raw) == view.commitments, "disposition does not match the owner-signed genesis")
    disposition = json.loads(raw, object_pairs_hook=strict)
    require(disposition["profile"] == OWNER_EXPLORATION and disposition["generation"] == view.generation
            and disposition["ledger"] == view.ledger
            and disposition["development"] == sorted(view.development), "disposition scope differs from signed authority")
    collector = disposition["collector_key_id_sha256"]
    reviewer = disposition["verifier_key_id_sha256"]
    require(digest_ok(collector) and digest_ok(reviewer) and collector != reviewer
            and checksum(keys.key_id.encode()) == reviewer, "GET verifier needs its own separately authorized data credential")


def run(args):
    authority = Authority(args.authority, args.review_signers, args.review_pin,
                          owner_signers=args.owner_signers, owner_pin=args.owner_pin)
    view = authority.load()
    view.calendar()
    require(view.exploration and args.session.isoformat() in view.eligible(), "session lacks exploratory authority")
    require(authority.owner_supervised == bool(args.disposition and args.candidate_spool),
            "owner mode requires the signed disposition and candidate pages")
    session, = equity_sessions(args.session, args.session + timedelta(days=1))
    closed = datetime.fromtimestamp(session.cuts[-1], timezone.utc)
    opened = datetime.fromtimestamp(session.opened, timezone.utc)
    require(datetime.now(timezone.utc) >= closed, "session is still open")
    diagnostics = verify_journal(args.snapshot, args.journal_sha256)
    require(not diagnostics.get("quote_polls"), "expected the separate bars-only collector")
    retained = {}
    billion = 10**9
    with detached(args.snapshot, None, expected=args.journal_sha256) as c:
        binding = _get(c, "binding")
        require(binding["generation"] == view.generation and binding["source"] == "alpaca-iex-raw-v1"
                and binding["origin"] == "authorized_equity" and binding["symbols"] == list(SYMBOLS),
                "journal does not match the signed IEX generation and cohort")
        cursor = _get(c, "bar_cursor") or {}
        require((cursor.get("session"), cursor.get("stage"), cursor.get("next"))
                == (session.label, "final", session.cuts[-1]), "sealed copy is missing the target session's final pass")
        rows = c.execute("""SELECT sequence, symbol, event, hash FROM observations WHERE lane='bars'
                         AND event>=? AND event<? ORDER BY sequence""",
                         (session.opened * billion, session.cuts[-1] * billion))
        terminal = 0
        for sequence, symbol, event, digest in rows:
            retained.setdefault((symbol, event), set()).add(digest)
            terminal = sequence

    os.umask(0o077)
    args.output.mkdir(mode=0o700)
    receipts = []

    def persist(receipt):
        with (args.output / f"{receipt.identity}.body").open("xb") as target:
            target.write(receipt.response.body)
        with (args.output / f"{receipt.identity}.json").open("xb") as target:
            target.write(encode(receipt.envelope))
        require(receipt.response.status != 200 or receipt.response.request_id, "missing Alpaca request ID")
        receipts.append(receipt.identity)

    keys = credentials(args.credentials)
    if authority.owner_supervised:
        owner_credentials(view, args.disposition, keys)
    provider = AlpacaData(AlpacaHTTPS(keys), "iex")
    actual = collect_day(provider, opened, closed, persist)
    expected = {(symbol, minute * billion) for symbol in SYMBOLS for minute in range(session.opened, session.cuts[-1], 60)}
    report = compare(expected, retained, actual)
    require(authority.load().head == view.head, "authority changed during provider verification")
    report.update(session=session.label, generation=view.generation, authority=view.head,
                  journal_sha256=args.journal_sha256, expected_terminal=terminal, receipts=receipts)
    if authority.owner_supervised:
        report["validation"] = "owner_supervised_automated_checks"
    summary = encode(report)
    with (args.output / "summary.json").open("xb") as target:
        target.write(summary)
    if authority.owner_supervised and report["state"] == "corroborated":
        proof = {"sha256": checksum(summary), "session": session.label, "terminal": terminal}
        record = verified_batch(authority, args.snapshot, args.journal_sha256, args.candidate_spool,
                                MAX_BATCH, datetime.now(timezone.utc), provider_review=proof)
        require(json.loads(record)["previous"] == view.head[1], "authority changed after provider verification")
        with (args.output / "coverage-to-sign.json").open("xb") as target:
            target.write(record)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("authority", "review-signers", "owner-signers", "credentials", "snapshot", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    parser.add_argument("--disposition", type=Path)
    parser.add_argument("--candidate-spool", type=Path)
    for option in ("review-pin", "owner-pin", "journal-sha256"):
        parser.add_argument(f"--{option}", required=True)
    parser.add_argument("--session", type=date.fromisoformat, required=True)
    try:
        report = run(parser.parse_args())
    except (FeedError, TransferWaiting, OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"Independent provider review held: {exc}\n")
    print(json.dumps({key: report[key] for key in ("state", "session", "expected_terminal")}))
    return 0 if report["state"] == "corroborated" else 2


if __name__ == "__main__":
    raise SystemExit(main())
