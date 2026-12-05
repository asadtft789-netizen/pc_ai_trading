from datetime import datetime, timedelta, timezone
import unittest

from collector_alpaca import AlpacaData, FeedError, Response, encode
from review_future_provider import collect_day, compare


class ProviderReviewTests(unittest.TestCase):
    def test_independent_get_uses_raw_iex_and_follows_pagination(self):
        opened = datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc)
        closed = opened + timedelta(minutes=31)
        bar = {"t": opened.isoformat(), "o": 10, "h": 12, "l": 9, "c": 11, "v": 5}
        replies = iter([Response(200, encode({"bars": {"AAPL": [bar]}, "next_page_token": "next"})),
                        Response(200, encode({"bars": {"MSFT": [bar]}})),
                        Response(200, encode({"bars": {}}))])
        requests = []

        class Transport:
            def get(self, lane, query):
                requests.append((lane, query))
                return next(replies)

        evidence = []
        provider = AlpacaData(Transport(), "iex", clock=lambda: closed)
        actual = collect_day(provider, opened, closed, evidence.append)
        self.assertEqual({symbol for symbol, _ in actual}, {"AAPL", "MSFT"})
        self.assertEqual(len(evidence), 3)
        self.assertEqual(requests[1][1]["page_token"], "next")
        self.assertEqual(requests[2][1]["start"], (opened + timedelta(minutes=30)).isoformat())
        for lane, query in requests:
            self.assertEqual((lane, query["feed"], query["timeframe"], query["adjustment"]),
                             ("bars", "iex", "1Min", "raw"))

    def test_denied_provider_stops_instead_of_corroborating(self):
        class Transport:
            def get(self, lane, query):
                return Response(403, b"", "fixture-only")

        closed = datetime(2026, 12, 14, 21, tzinfo=timezone.utc)
        retained = []
        provider = AlpacaData(Transport(), "iex", clock=lambda: closed)
        with self.assertRaisesRegex(FeedError, "entitlement_denied"):
            collect_day(provider, closed - timedelta(minutes=30), closed, retained.append)
        self.assertEqual(len(retained), 1)

    def test_shared_gap_and_revision_remain_visible_but_disagreement_holds(self):
        bar, gap = ("AAPL", 1), ("AAPL", 2)
        expected, retained = {bar, gap}, {bar: {"first", "revised"}}
        matched = compare(expected, retained, {bar: "revised"})
        self.assertEqual((matched["state"], matched["both_missing"], matched["disputed"]),
                         ("corroborated", [gap], [bar]))
        for result in ({}, {bar: "unseen"}, {bar: "revised", gap: "provider-only"}):
            with self.subTest(result=result):
                self.assertEqual(compare(expected, retained, result)["state"], "hold")
        self.assertEqual(compare(expected, {}, {})["state"], "hold")
