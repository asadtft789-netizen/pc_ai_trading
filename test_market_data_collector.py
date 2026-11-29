"""Synthetic Alpaca-shaped transport and disposable collector/research stores."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from collector_alpaca import (AlpacaData, AlpacaHTTPS, DataKeys, FeedError, HOST, MAX_RESPONSE, Response,
                              credentials, encode)
from config import Settings
from data_ingestor import DataIngestor
from equity_intake import CORRECTION, CURSOR, ORIGINAL, EquityInbox
from experiment_store import append, needed
from market_data_collector import (BAR_CHUNK, CALENDAR_VERSION, SYMBOLS, Collector, _get, read_publication,
                                   development_days, verify_journal)
from paper_store import db, get, init
from sqlite_snapshot import copy_verified
from test_replay_scheduler import ADMITTED

START = datetime(2025, 11, 28, 14, 30, tzinfo=timezone.utc)
DAY = START.date()
OPEN = int(START.timestamp())
SOURCE = "alpaca-iex-raw-v1"


class Fixture:
    """Each reply uses the Alpaca HTTP response shape, without any sockets."""
    def __init__(self):
        self.at = START + timedelta(hours=1, seconds=20)
        self.requests = []
        self.failures = {}
        self.missing = set()
        self.volume = {}
        self.quote_at = None
        self.override_quote = {}
        self.pages = False

    def clock(self):
        return self.at

    def get(self, lane, params):
        self.requests.append((lane, params))
        explicit = self.failures.get(lane)
        if explicit:
            if isinstance(explicit, Exception):
                raise explicit
            return explicit
        if lane == "bars":
            first, stop = (datetime.fromisoformat(params[key]) for key in ("start", "end"))
            times = list(range(int(first.timestamp()), int(stop.timestamp()) + 1, 60))
            if self.pages and "page_token" not in params:
                times, token = times[1::2], "secondPage"
            elif self.pages:
                times, token = times[::2], None
            else:
                token = None
            bars = {s: [{"t": datetime.fromtimestamp(t, timezone.utc).isoformat(),
                         "o": 100, "h": 101, "l": 99, "c": 100, "v": self.volume.get((s,t), 5)}
                        for t in reversed(times) if (s, t) not in self.missing] for s in SYMBOLS}
            body = dict(bars=bars, next_page_token=token)
        else:
            event = self.quote_at or self.at - timedelta(seconds=1)
            quotes = {s: dict(t=event.isoformat(), bp=100.01, ap=100.02,
                              bs=100, ax="V", bx="V", c=["R"], z="C", **{"as": 100}) for s in SYMBOLS}
            for symbol, fields in self.override_quote.items():
                if not fields:
                    del quotes[symbol]
                else:
                    quotes[symbol].update(fields)
            body = dict(quotes=quotes)
        return Response(200, encode(body), request_id=f"fixture-{len(self.requests)}")


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        self.journal = self.private / "collector.sqlite"
        self.inbox = self.root / "inbox"
        self.inbox.mkdir(mode=0o750)
        self.fixture = Fixture()
        self.collector = self.make([DAY])

    def make(self, approved, **kwargs):
        provider = AlpacaData(self.fixture, "iex", clock=self.fixture.clock)
        return Collector(self.journal, self.inbox, provider, approved, synthetic=True, **kwargs)

    def tick(self, collector=None):
        collector = self.collector if collector is None else collector
        with collector.open() as (c, fd):
            return collector.tick(c, fd)

    def reader(self, *, protected=None):
        path = init(self.root / "research.sqlite", role="research")
        with db(path, True) as c:
            append(c, "partition", "equity/" + DAY.isoformat(),
                   {"role": "reserved" if protected == "reserved" else "development"})
            if protected == "consumed":
                append(c, "consumption", "equity/" + DAY.isoformat(), {"fixture": True})
        return path, EquityInbox(self.inbox, os.geteuid(), SOURCE, synthetic=True)

    def packet(self, seq):
        return json.loads((self.inbox / f"{seq:016d}.json").read_bytes())

    def test_paginated_receipts_reach_existing_research_intake_with_actual_arrival(self):
        self.fixture.pages = True
        first_arrival = self.fixture.at
        path, reader = self.reader()
        for _ in range(3):
            status = self.tick()
            self.assertEqual(status["bars"]["state"], "observed")
            self.assertEqual(reader.poll(path, ADMITTED, clock=self.fixture.at.timestamp)["intervals"], 0)
            self.fixture.at += timedelta(minutes=1)
        self.tick()
        adapter = DataIngestor(Settings.load(), None, observation_path=path, equity_inbox=reader, admission=ADMITTED)
        with patch.object(adapter, "fetch_bars", side_effect=AssertionError("research transport must stay disabled")):
            _, research = adapter.get_train_test_split(as_of=self.fixture.at)
        self.assertEqual(set(research.index.get_level_values("symbol")), set(SYMBOLS))
        self.assertEqual(set(research["volume"]), {300.0})
        self.assertEqual(set(research.received_at), {self.fixture.at.isoformat()})
        with db(path) as c:
            row = needed(c, ORIGINAL, "AAPL/" + START.isoformat())
            self.assertEqual(row["event_at"], (START + timedelta(minutes=1)).isoformat())
            self.assertEqual(row["available_at"], first_arrival.isoformat())
            self.assertEqual(row["acquired_at"], first_arrival.isoformat())
        self.assertEqual(self.fixture.requests[1][1]["adjustment"], "raw")
        self.assertEqual(self.fixture.requests[2][1]["page_token"], "secondPage")
        self.assertEqual({params["feed"] for _, params in self.fixture.requests}, {"iex"})
        digest = sha256(self.journal.read_bytes()).hexdigest()
        evidence = verify_journal(self.journal, digest)
        self.assertEqual(evidence["inbox_packets"], 4)
        self.assertEqual(evidence["quote_polls"], 4)

    def test_missing_delayed_early_close_and_revisions_are_separate(self):
        self.fixture.at = START + timedelta(hours=1, seconds=5)
        self.fixture.missing.add(("AAPL", OPEN + 3540))
        path, reader = self.reader()
        for _ in range(4):
            self.tick()
            reader.poll(path, ADMITTED, clock=self.fixture.at.timestamp)
            self.fixture.at += timedelta(minutes=1)
        with db(path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM usable_bars WHERE symbol='AAPL'").fetchone()[0], 0)
        self.fixture.missing.clear()
        self.tick()
        accepted_at = self.fixture.at
        reader.poll(path, ADMITTED, clock=accepted_at.timestamp)
        with db(path) as c:
            self.assertEqual(c.execute("SELECT received_at FROM usable_bars WHERE symbol='AAPL'").fetchone()[0],
                             accepted_at.isoformat())
        self.fixture.at = START + timedelta(hours=3, minutes=40)
        self.fixture.volume["AAPL", OPEN] = 25
        with self.make([DAY]).open() as (c, fd):
            result = self.collector.reconcile(c, fd, DAY, OPEN)
            self.assertEqual(result["bars"]["state"], "observed")
        self.fixture.at += timedelta(minutes=1)
        self.assertEqual(reader.poll(path, ADMITTED, clock=self.fixture.at.timestamp)["corrections"], 1)
        with db(path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM experiment_records WHERE kind=?", (CORRECTION,)).fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT v FROM bars WHERE symbol='AAPL'").fetchone()[0], 300)
            self.assertEqual(c.execute("SELECT count(*) FROM usable_bars WHERE symbol='AAPL'").fetchone()[0], 0)
        with self.collector.open() as (c, fd):
            status = self.collector.reconcile(c, fd, DAY, OPEN + 207 * 60)
            self.assertEqual(status["bars"]["window_stop"], "2025-11-28T18:00:00+00:00")
            with self.assertRaisesRegex(ValueError, "regular-session"):
                self.collector.reconcile(c, fd, DAY, OPEN + 210 * 60)

    def test_quotes_deduplicate_and_preserve_reordered_stale_missing_and_disputed(self):
        self.fixture.quote_at = self.fixture.at - timedelta(seconds=1, microseconds=2)
        self.tick()
        first = read_publication(self.inbox, os.geteuid(), "quotes")
        self.fixture.at += timedelta(seconds=5)
        self.tick()
        dup = read_publication(self.inbox, os.geteuid(), "quotes")
        self.assertEqual(dup["quotes"]["AAPL"], first["quotes"]["AAPL"])
        self.assertNotEqual(dup["poll_receipt"], first["poll_receipt"])
        self.fixture.at += timedelta(seconds=5)
        self.fixture.override_quote = {"AAPL": {"bp": 99.0},
                                       "MSFT": {"t": (self.fixture.quote_at - timedelta(seconds=1)).isoformat()},
                                       "TSLA": {"t": (START - timedelta(days=1)).isoformat()},
                                       "SPY": {}}
        self.tick()
        latest = read_publication(self.inbox, os.geteuid(), "quotes")
        self.assertEqual({s: latest["quotes"][s]["quality"] for s in ("AAPL", "MSFT", "SPY", "NVDA")},
                         {"AAPL":"disputed", "MSFT":"reordered", "SPY":"missing", "NVDA":"stale"})
        self.assertNotIn("entry_ok", latest["quotes"]["AAPL"])
        self.assertEqual(latest["quotes"]["AAPL"]["revision_of"], first["quotes"]["AAPL"]["sequence"])
        self.assertEqual(latest["quotes"]["TSLA"]["quality"], "outside_session")
        self.assertNotIn("sequence", latest["quotes"]["TSLA"])
        self.assertEqual(latest["generation"], first["generation"])
        self.assertEqual(verify_journal(self.journal, sha256(self.journal.read_bytes()).hexdigest())["quote_polls"], 3)

    def test_denial_outage_rate_limit_and_durable_cursor_are_visible(self):
        self.fixture.failures = {"quotes": Response(403, b""), "bars": FeedError("transport_unavailable")}
        status = self.tick()
        self.assertEqual(status["quotes"]["state"], "entitlement_denied")
        self.assertEqual(status["bars"]["attempts"], 1)
        self.fixture.at += timedelta(seconds=6)
        self.tick(self.make([DAY]))
        self.assertEqual(len(self.fixture.requests), 2)
        self.fixture.at += timedelta(seconds=4)
        self.fixture.failures["bars"] = Response(429, b"", retry_after="120")
        result = self.tick(self.make([DAY]))["bars"]
        self.assertEqual(result["state"], "rate_limited")
        self.assertEqual(result["next_at"], self.fixture.at.timestamp() + 120)
        with self.collector.open() as (c, _):
            self.assertIsNone(_get(c, "bar_cursor"))
        self.fixture.at += timedelta(seconds=120)
        self.fixture.failures.clear()
        status = self.tick()
        self.assertEqual(status["quotes"]["state"], "entitlement_denied")
        self.assertEqual(status["bars"]["state"], "observed")
        self.assertEqual(self.packet(1)["rows"][0]["acquired_at"], self.fixture.at.isoformat())
        with self.collector.open() as (c, fd):
            probe = self.collector.probe(c, fd, DAY, OPEN)
            self.assertEqual((probe["bars"]["state"], probe["quotes"]["state"]), ("observed", "observed"))

    def test_interrupted_publication_resumes_same_file_cursor_and_receipt(self):
        from market_data_collector import _publish

        def lose_ack(fd, directory, name, blob, *, immutable):
            _publish(fd, directory, name, blob, immutable=immutable)
            if name == "0000000000000001.json":
                raise InterruptedError("synthetic publication interruption")

        with patch("market_data_collector._publish", side_effect=lose_ack), self.assertRaises(InterruptedError):
            self.tick()
        ready = self.inbox / "0000000000000001.json"
        original = ready.read_bytes()
        self.assertEqual(ready.stat().st_nlink, 1)
        self.assertEqual(ready.stat().st_mode & 0o777, 0o440)
        count = len(self.fixture.requests)
        self.assertEqual(self.tick(self.make([DAY]))["state"], "publishing")
        self.assertEqual(len(self.fixture.requests), count)
        self.assertEqual(ready.read_bytes(), original)
        with self.collector.open() as (c, _):
            self.assertEqual(_get(c, "bar_cursor")["next"], OPEN + BAR_CHUNK)
            self.assertEqual(c.execute("SELECT published FROM outbox").fetchone()[0], 1)

    def test_distinct_journal_cannot_race_or_rebind_an_existing_inbox(self):
        other = self.root / "other"
        other.mkdir(mode=0o700)
        challenger = Collector(other / "collector.sqlite", self.inbox, self.collector.provider, synthetic=True)
        with self.collector.open():
            with self.assertRaises(BlockingIOError), challenger.open():
                self.fail("two journals acquired the same inbox")
        self.assertFalse(list(self.inbox.glob("0*.json")))
        with self.assertRaisesRegex(ValueError, "immutable inbox file"), challenger.open():
            self.fail("another journal adopted the same capture-only inbox")
        with self.collector.open():
            pass

    def test_unapproved_dates_do_not_publish_and_reader_rejects_protected_override(self):
        self.tick(self.make([]))
        self.assertFalse(list(self.inbox.glob("0*.json")))
        first = self.fixture.at
        self.fixture.at += timedelta(minutes=1)
        with self.collector.open() as (c, fd):
            self.fixture.volume["AAPL", OPEN] = 25
            self.collector.reconcile(c, fd, DAY, OPEN)
        self.assertEqual(self.packet(1)["rows"][0]["acquired_at"], first.isoformat())
        with self.collector.open() as (c, fd):
            self.assertTrue(self.collector.flush(c, fd))
        self.assertEqual(self.packet(2)["rows"][0]["acquired_at"], self.fixture.at.isoformat())
        for role in ("reserved", "consumed"):
            with self.subTest(role=role):
                target = init(self.root / (role + ".sqlite"), role="research")
                with db(target, True) as c:
                    append(c, "partition", "equity/" + DAY.isoformat(),
                           {"role": "reserved" if role == "reserved" else "development"})
                    if role == "consumed":
                        append(c, "consumption", "equity/" + DAY.isoformat(), {"fixture": True})
                reader = EquityInbox(self.inbox, os.geteuid(), SOURCE, synthetic=True)
                self.assertEqual(reader.poll(target, ADMITTED, clock=self.fixture.at.timestamp)["state"], "retry_wait")
                with db(target) as c:
                    self.assertIsNone(get(c, CURSOR))
                    self.assertEqual(c.execute("SELECT count(*) FROM bars").fetchone()[0], 0)

    def test_bounded_retries_and_storage_keep_unpublished_windows_recoverable(self):
        with self.assertRaisesRegex(FeedError, "journal_size_limit"):
            self.tick(self.make([DAY], database_bytes=1024 * 1024))
        self.assertFalse(self.fixture.requests)
        status = self.tick(self.make([DAY], inbox_bytes=256))
        self.assertEqual(status["bars"]["state"], "inbox_size_limit")
        self.assertFalse(list(self.inbox.glob("0*.json")))
        with self.collector.open() as (c, _):
            self.assertIsNone(_get(c, "bar_cursor"))
            self.assertEqual(c.execute("SELECT count(*) FROM observations WHERE lane='bars'").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT count(*) FROM receipts WHERE lane='bars'").fetchone()[0], 1)
        self.fixture.at += timedelta(seconds=10)
        self.tick()
        self.assertTrue((self.inbox / "0000000000000001.json").exists())

    def test_reconnect_after_long_outage_records_gap_and_starts_current_day(self):
        self.tick()
        next_day = DAY + timedelta(days=10)
        self.fixture.at = START + timedelta(days=10, minutes=15, seconds=20)
        result = self.tick(self.make([DAY]))
        self.assertEqual(result["catchup_gap"]["state"], "catchup_window_exceeded")
        self.assertEqual(result["catchup_gap"]["prior_cursor"]["session"], DAY.isoformat())
        self.assertEqual(result["bars"]["session"], next_day.isoformat())
        self.assertFalse(result["bars"]["publication_approved"])
        with self.collector.open() as (c, _):
            self.assertEqual(_get(c, "inbox_sequence"), 1)
            self.assertEqual(_get(c, "bar_cursor")["session"], next_day.isoformat())

    def test_verifier_detects_inconsistent_raw_bytes_even_with_matching_file_pin(self):
        self.tick()
        with sqlite3.connect(self.journal) as c:
            c.execute("UPDATE payloads SET bytes=? WHERE hash=(SELECT min(hash) FROM payloads)", (b"changed",))
        with self.assertRaisesRegex(ValueError, "retained provider receipt mismatch"):
            verify_journal(self.journal, sha256(self.journal.read_bytes()).hexdigest())

    def test_reclaim_requires_independent_archive_and_ack_preserves_sequence(self):
        self.tick()
        archive = copy_verified(self.journal, self.root / "independent.sqlite")
        pin = sha256(archive.read_bytes()).hexdigest()
        self.fixture.at += timedelta(days=5)
        with self.collector.open() as (c, fd):
            cutoff = self.fixture.at - timedelta(days=3)
            with self.assertRaisesRegex(ValueError, "pin mismatch"):
                self.collector.reclaim(c, fd, archive, "0"*64, cutoff, 1)
            with self.assertRaisesRegex(ValueError, "invalid independently confirmed"):
                self.collector.reclaim(c, fd, archive, pin, cutoff, 2)
            result = self.collector.reclaim(c, fd, archive, pin, cutoff, 1)
            self.assertEqual((result["inbox_packets"], result["quote_polls"]), (1, 1))
            self.assertFalse((self.inbox / "0000000000000001.json").exists())
            self.assertEqual(_get(c, "inbox_sequence"), 1)
            self.assertEqual(c.execute("SELECT count(*) FROM observations WHERE lane='bars'").fetchone()[0], 90)
            self.collector.reconcile(c, fd, DAY, OPEN + 15 * 60)
        self.assertTrue((self.inbox / "0000000000000002.json").exists())
        self.assertEqual(verify_journal(archive, pin)["inbox_packets"], 1)
        self.assertEqual(verify_journal(self.journal, sha256(self.journal.read_bytes()).hexdigest())["inbox_packets"], 1)

    def test_scope_calendar_and_filesystem_pin(self):
        path = self.root / "calendar.json"
        path.write_bytes(encode({"version": CALENDAR_VERSION, "dates": [DAY.isoformat()]}))
        pin = sha256(path.read_bytes()).hexdigest()
        self.assertEqual(development_days(path, pin), {DAY})
        path.chmod(0o666)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            development_days(path, pin)
        self.inbox.chmod(0o770)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            self.tick()


class TransportTests(unittest.TestCase):
    def test_native_deadline_interrupts_blocked_transport(self):
        def blocked(*args, **kwargs):
            time.sleep(1)

        with (patch("collector_alpaca.REQUEST_SECONDS", .025),
              patch("collector_alpaca.http.client.HTTPSConnection", side_effect=blocked)):
            with self.assertRaisesRegex(FeedError, "transport_deadline"):
                AlpacaHTTPS(DataKeys("FIXTURE", "NOT-A-SECRET")).get("quotes", {})

    def test_native_transport_is_fixed_get_and_never_follows_redirect(self):
        connect = Mock()
        reply = Mock(status=302)
        reply.__enter__ = Mock(return_value=reply)
        reply.__exit__ = Mock(return_value=None)
        reply.getheader.return_value = None
        connect.return_value.getresponse.return_value = reply
        with patch("collector_alpaca.http.client.HTTPSConnection", connect):
            value = AlpacaHTTPS(DataKeys("FIXTURE", "NOT-A-SECRET")).get("quotes", {"feed": "iex"})
            self.assertEqual(value.status, 302)
            connect.assert_called_once()
            self.assertEqual(connect.call_args.args, (HOST,))
            self.assertEqual(connect.return_value.request.call_args.args,
                             ("GET", "/v2/stocks/quotes/latest?feed=iex"))
            with self.assertRaises(KeyError):
                AlpacaHTTPS(DataKeys("FIXTURE", "NOT-A-SECRET")).get("orders", {})
        self.assertNotIn("NOT-A-SECRET", repr(DataKeys("FIXTURE", "NOT-A-SECRET")))

    def test_native_body_limit_and_truncated_wire_response(self):
        for declared, body, reason in ((MAX_RESPONSE + 1, b"", "response_size_limit"),
                                        (20, b'{"bars":{}}', "truncated_response")):
            with self.subTest(reason=reason):
                class Wire(BytesIO):
                    status = 200
                    length = declared

                    def getheader(self, name, default=None):
                        return default

                connection = Mock()
                connection.getresponse.return_value = Wire(body)
                with patch("collector_alpaca.http.client.HTTPSConnection", return_value=connection):
                    with self.assertRaisesRegex(FeedError, reason):
                        AlpacaHTTPS(DataKeys("FIXTURE", "NOT-A-SECRET")).get("bars", {})

    def test_feed_rejects_cyclic_pagination_and_keeps_original_bytes(self):
        fixture = Fixture()
        fixture.failures["bars"] = Response(200, b'{"bars":{},"next_page_token":"same"}')
        retained = []
        with self.assertRaisesRegex(FeedError, "pagination_cycle"):
            AlpacaData(fixture, "iex", clock=fixture.clock).fetch(
                "bars", SYMBOLS, retained.append, first=START, stop=START + timedelta(minutes=1))
        self.assertEqual(len(retained), 2)
        self.assertEqual(retained[1].response.body, fixture.failures["bars"].body)

    def test_credentials_file_is_private_and_never_loaded_from_environment(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "fixture.json"
            path.write_bytes(b'{"key_id":"FIXTURE","secret_key":"NOT-A-SECRET"}')
            path.chmod(0o640)
            with self.assertRaisesRegex(ValueError, "private"):
                credentials(path)
            path.chmod(0o400)
            self.assertEqual(credentials(path), DataKeys("FIXTURE", "NOT-A-SECRET"))
