"""Independent collector probes. Transport values are synthetic and open no sockets."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from collector_alpaca import AlpacaData, Response
from equity_intake import EquityInbox
from experiment_store import append
from market_data_collector import Collector, read_publication, verify_journal
from paper_store import db, init


START = datetime(2025, 11, 28, 14, 30, tzinfo=timezone.utc)


class SourceFixture:
    def __init__(self):
        self.at = START + timedelta(minutes=4)
        self.volume = 37
        self.quoted_symbols = ("AAPL",)
        self.quote_event = START + timedelta(minutes=3)
        self.replies = []

    def get(self, lane, query):
        if lane == "bars":
            row = dict(t=START.isoformat(), o=101.2, h=102.1, l=100.3, c=101.6, v=self.volume)
            body = {lane: {"AAPL": [row]}}
        else:
            row = dict(t=self.quote_event.isoformat(), bp=100.07, ap=100.11,
                       bs=12, bx="V", ax="V", z="C", c=["R"], **{"as": 9})
            body = {lane: {symbol: row for symbol in self.quoted_symbols}}
        original = json.dumps(body, indent=1).encode()
        self.replies.append((lane, query, original, self.at))
        return Response(200, original, request_id=f"synthetic-review-{len(self.replies)}")


class SourceReview(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.inbox, private = root / "inbox", root / "private"
        self.inbox.mkdir(mode=0o750)
        private.mkdir(mode=0o700)
        self.journal = private / "collector.sqlite"
        self.ledger = root / "research.sqlite"
        self.fixture = SourceFixture()
        provider = AlpacaData(self.fixture, "iex", clock=lambda: self.fixture.at)
        self.collector = Collector(self.journal, self.inbox, provider, [START.date()], synthetic=True)

    def tick(self):
        with self.collector.open() as (c, fd):
            self.collector.tick(c, fd)

    def verify_current(self):
        return verify_journal(self.journal, sha256(self.journal.read_bytes()).hexdigest())

    def test_old_minute_uses_actual_arrival_separate_from_quote_and_protected_intake(self):
        self.tick()
        self.fixture.at = START + timedelta(minutes=20)
        with self.collector.open() as (c, fd):
            self.collector.reconcile(c, fd, START.date(), int(START.timestamp()))
        packet = json.loads((self.inbox / "0000000000000001.json").read_bytes())
        bar, = packet["rows"]
        _, quote_query, quote_original, quote_arrival = self.fixture.replies[0]
        _, _, bar_original, bar_arrival = next(item for item in self.fixture.replies if item[0] == "bars")
        first_quote = read_publication(self.inbox, os.geteuid(), "quotes")["quotes"]["AAPL"]
        self.assertEqual(quote_query, {"feed": "iex", "symbols": "AAPL,MSFT,NVDA,QQQ,SPY,TSLA"})
        self.assertEqual((first_quote["bid"], first_quote["ask"], first_quote["quality"]), ("100.07", "100.11", "stale"))
        self.assertEqual(first_quote["payload_sha256"], sha256(quote_original).hexdigest())
        self.assertEqual(first_quote["acquired_at"], quote_arrival.isoformat())
        self.assertEqual(bar["receipt"], sha256(bar_original).hexdigest())
        self.assertEqual(bar["event_at"], (START + timedelta(minutes=1)).isoformat())
        initial_arrival = datetime.fromisoformat(bar["acquired_at"])
        self.assertGreater(initial_arrival, START + timedelta(minutes=1))
        self.assertEqual(initial_arrival, bar_arrival)
        self.assertEqual(bar["acquired_at"], bar["available_at"])
        self.assertEqual((bar["open"], bar["close"], bar["volume"]), (101.2, 101.6, 37))

        self.fixture.at += timedelta(minutes=1)
        self.fixture.volume = 46
        with self.collector.open() as (c, fd):
            self.collector.reconcile(c, fd, START.date(), int(START.timestamp()))
        revised, = json.loads((self.inbox / "0000000000000002.json").read_bytes())["rows"]
        self.assertEqual(json.loads((self.inbox / "0000000000000001.json").read_bytes()), packet)
        self.assertEqual(revised["volume"], 46)
        self.assertNotEqual(revised["receipt"], bar["receipt"])
        self.assertEqual(revised["acquired_at"], self.fixture.at.isoformat())
        self.assertEqual(self.verify_current()["inbox_packets"], 2)

        ledger = init(self.ledger, role="research")
        partition = "equity/" + START.date().isoformat()
        with db(ledger, True) as c:
            append(c, "partition", partition, {"role": "development"})
            append(c, "consumption", partition, {"fixture": True})
        reader = EquityInbox(self.inbox, os.geteuid(), packet["source"], synthetic=True)
        result = reader.poll(ledger, SimpleNamespace(eligible=lambda: True), clock=self.fixture.at.timestamp)
        self.assertEqual(result["state"], "retry_wait")
        with db(ledger) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM bars").fetchone()[0], 0)

    def test_actual_quote_consumer_derives_freshness_and_cannot_grant_authority(self):
        from supervisor_quote_poll import validate_poll

        self.fixture.quoted_symbols = ("AAPL", "MSFT", "NVDA", "TSLA")
        self.fixture.quote_event = self.fixture.at - timedelta(seconds=1)
        self.tick()
        packet = read_publication(self.inbox, os.geteuid(), "quotes")
        operator = {"source": "alpaca-iex-raw-v1", "generation": self.collector.generation}
        result = validate_poll(packet, checked_at=self.fixture.at, **operator)
        self.assertEqual((result["state"], result["authority"]), ("observed_fresh", "observation_only"))
        for key, vote in (("generation", "1" * 32), ("source", "alpaca-sip-raw-v1")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_poll(packet, checked_at=self.fixture.at, **{**operator, key: vote})
        # Even an affirmative quality label cannot outweigh the original event age.
        self.fixture.at += timedelta(minutes=1)
        self.tick()
        packet = read_publication(self.inbox, os.geteuid(), "quotes")
        for symbol in self.fixture.quoted_symbols:
            self.assertEqual(packet["quotes"][symbol]["quality"], "stale")
            packet["quotes"][symbol]["quality"] = "observed"
        with self.assertRaisesRegex(ValueError, "portfolio quote policy"):
            validate_poll(packet, checked_at=self.fixture.at, **operator)

    def test_archive_rejects_quote_quality_incompatible_with_receipt_clock(self):
        self.tick()
        self.assertEqual(self.verify_current()["quote_polls"], 1)
        original_pin = sha256(self.journal.read_bytes()).hexdigest()
        with sqlite3.connect(self.journal) as c:
            changed = c.execute("UPDATE quote_members SET quality='observed' WHERE quality='stale'").rowcount
        self.assertEqual(changed, 1)
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            verify_journal(self.journal, original_pin)
        # A correctly recomputed pin is content integrity only. The replay verifier
        # must also check the claimed quality against the original event and poll.
        with self.assertRaises(ValueError):
            self.verify_current()


if __name__ == "__main__":
    unittest.main()
