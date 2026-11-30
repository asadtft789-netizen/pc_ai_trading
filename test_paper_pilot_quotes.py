"""Validate the actual collector-to-supervisor projection with synthetic input."""
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from collector_alpaca import AlpacaData, encode
from market_data_collector import Collector, read_publication
from paper_pilot import dispatch_status
from supervisor_quote_poll import VALUES, validate_poll
from test_market_data_collector import Fixture, SOURCE


class QuotePollReview(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.inbox = directory / "inbox"
        self.inbox.mkdir(mode=0o750)
        fixture = Fixture()
        feed = AlpacaData(fixture, "iex", clock=fixture.clock)
        collector = Collector(directory / "source.sqlite", self.inbox, feed, synthetic=True)
        with collector.open() as (c, fd):
            collector.tick(c, fd)
        self.poll = read_publication(self.inbox, os.geteuid(), "quotes")
        self.at = fixture.at
        self.generation = collector.generation

    def validate(self, packet=None, at=None, generation=None):
        return validate_poll(self.poll if packet is None else packet, source=SOURCE,
                             generation=generation or self.generation, checked_at=at or self.at)

    def test_actual_collector_projection_stays_observation_only(self):
        result = self.validate()
        self.assertEqual(result["state"], "observed_fresh")
        self.assertEqual(result["authority"], "observation_only")
        self.assertEqual(result["origin_label"], "synthetic")
        self.assertEqual(result["symbols"], ["AAPL", "MSFT", "NVDA", "TSLA"])
        self.assertEqual(dispatch_status()["dispatch"], "blocked")
        with self.assertRaises(ValueError):
            read_publication(self.inbox, os.geteuid() + 1, "quotes")

    def test_old_poll_wrong_generation_and_session_close_refuse(self):
        for changes in ({"generation": "f" * 32}, {"at": self.at + timedelta(seconds=11)},
                        {"at": self.at - timedelta(microseconds=1)}, {"at": self.at + timedelta(hours=3)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.validate(**changes)

    def test_disputed_or_altered_cohort_refuses(self):
        for changes in ({"quality": "missing"}, {"revision_of": 1}, {"bid": "100.00"},
                        {"sequence": self.poll["quotes"]["MSFT"]["sequence"]},
                        {"receipt": "not-a-receipt"},
                        {"event_at": self.at.isoformat().replace("+00:00", ".000000001+00:00")}):
            packet = deepcopy(self.poll)
            packet["quotes"]["AAPL"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.validate(packet)

    def test_matching_content_digest_does_not_make_wide_quotes_eligible(self):
        packet = deepcopy(self.poll)
        quote = packet["quotes"]["AAPL"]
        quote["ask"] = "102"
        quote["observation_sha256"] = sha256(encode({key: quote[key] for key in VALUES})).hexdigest()
        with self.assertRaisesRegex(ValueError, "portfolio quote policy"):
            self.validate(packet)
