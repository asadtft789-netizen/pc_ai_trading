"""Check the collector quote projection at consumer time without granting order authority."""
import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from hashlib import sha256
import json
from pathlib import Path
import re

from collector_alpaca import encode, instant
from config import PAPER_EQUITIES
from market_data_collector import QUOTE_VERSION, SYMBOLS, read_publication
from market_time import equity_sessions
from portfolio_events import Quote, quote_ok

SOURCES = ("alpaca-iex-raw-v1", "alpaca-sip-raw-v1")
VALUES = ("bid", "ask", "bid_size", "ask_size", "bid_exchange", "ask_exchange", "tape", "conditions")


def _hex(value, length):
    return isinstance(value, str) and len(value) == length and re.fullmatch("[0-9a-f]+", value)


def validate_poll(packet, *, source, generation, checked_at):
    validated_quotes(packet, source=source, generation=generation, checked_at=checked_at)
    return {"state": "observed_fresh", "authority": "observation_only", "origin_label": packet["origin"],
            "source": source, "session": packet["session"], "poll_at": packet["poll_at"],
            "symbols": sorted(PAPER_EQUITIES)}


def validated_quotes(packet, *, source, generation, checked_at, symbol=None):
    """Derive an entry cohort or an individually executable reduction quote."""
    if (source not in SOURCES or not _hex(generation, 32)
            or packet["version"] != QUOTE_VERSION or packet["source"] != source
            or packet["generation"] != generation or packet["origin"] not in ("synthetic", "authorized_equity")
            or not _hex(packet["poll_receipt"], 64) or set(packet["quotes"]) != set(SYMBOLS)):
        raise ValueError("collector poll binding mismatch")
    day = date.fromisoformat(packet["session"])
    if day.isoformat() != packet["session"]:
        raise ValueError("collector session date is not canonical")
    sessions = equity_sessions(day, day + timedelta(days=1))
    if len(sessions) != 1:
        raise ValueError("collector poll outside a regular session")
    at = instant(checked_at.isoformat())
    poll = instant(packet["poll_at"])
    session = sessions[0]
    if not (session.opened * 10**9 <= poll.value <= at.value < session.cuts[-1] * 10**9
            and at.value - poll.value <= 10**10):
        raise ValueError("collector poll stale or outside its regular session")

    if symbol is not None and symbol not in PAPER_EQUITIES:
        raise ValueError("unsupported reduction symbol")
    sequences, quotes = set(), {}
    for name in [symbol] if symbol is not None else sorted(PAPER_EQUITIES):
        row = packet["quotes"][name]
        if (row["quality"] != "observed" or row["revision_of"] is not None
                or row["source"] != f"{source}/{generation}/{name}"
                or type(row["sequence"]) is not int or row["sequence"] <= 0 or row["sequence"] in sequences
                or not all(_hex(row[key], 64) for key in ("receipt", "payload_sha256", "observation_sha256"))):
            raise ValueError("collector quote incomplete or disputed")
        sequences.add(row["sequence"])
        values = {key: row[key] for key in VALUES}
        if (sha256(encode(values)).hexdigest() != row["observation_sha256"]
                or any(type(values[key]) is not int or values[key] <= 0 for key in ("bid_size", "ask_size"))
                or any(not isinstance(values[key], str) or len(values[key]) > 32 for key in ("bid", "ask"))):
            raise ValueError("collector quote content mismatch")
        event, acquired = instant(row["event_at"]), instant(row["acquired_at"])
        # Check nanosecond chronology before conversion to the shared policy clock.
        if not session.opened * 10**9 <= event.value <= acquired.value <= poll.value:
            raise ValueError("collector quote chronology mismatch")
        quote = Quote(name, event.to_pydatetime(warn=False), Decimal(row["bid"]), Decimal(row["ask"]))
        if not quote_ok(quote, checked_at, entry=symbol is None):
            raise ValueError("collector quote fails portfolio quote policy")
        quotes[name] = quote
    return quotes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inbox", required=True, type=Path)
    parser.add_argument("--uid", required=True, type=int)
    parser.add_argument("--source", required=True, choices=SOURCES)
    parser.add_argument("--generation", required=True)
    args = parser.parse_args(argv)
    try:
        packet = read_publication(args.inbox, args.uid, "quotes")
        status = validate_poll(packet, source=args.source, generation=args.generation,
                               checked_at=datetime.now(timezone.utc))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, DecimalException, RecursionError):
        print(json.dumps({"state": "refused_or_unavailable", "authority": "observation_only"}))
        return 1
    print(json.dumps(status, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
