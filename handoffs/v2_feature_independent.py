"""Independent adversarial replay of the published Agent 1 V2 engine."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from experiment_store import ExperimentIntegrityError, append
from feature_discovery_panel import MarketPanel, freeze_panel, read_panel
from feature_expression import MISSING, NAT, READY, VERSION, Expression, evaluate
from market_observations import record_observation
from paper_store import db, init

FIRST, LAST = date(2025, 3, 3), date(2025, 4, 2)
AS_OF = pd.Timestamp("2025-04-03T00:00Z")
# XNYS on March 11 was on daylight time. 13:30 UTC open, first full bar 14:30 UTC.
END = int(pd.Timestamp("2025-03-11T14:30Z").timestamp())
PEER = int(pd.Timestamp("2025-03-11T14:00Z").timestamp())
NS = 10**9


def stamp(seconds):
    return pd.Timestamp(seconds, unit="s", tz="UTC")


def bar(c, symbol, end, close, *, available=None, shift=0):
    start, stop = stamp(end + shift - 3600), stamp(end + shift)
    record_observation(c, symbol, stamp(end).isoformat(),
                       {"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 50,
                        "feed": "agent4-independent-test", "interval_start": start, "interval_end": stop,
                        "interval_kind": "UTC_1h" if symbol == "BTC/USD" else "XNYS_1m",
                        "received_at": stamp(available if available is not None else end + 1).isoformat()})


def ratio():
    def leaf(asset):
        return {"op": "input", "asset": asset, "field": "close"}

    return Expression.from_dict({"version": VERSION,
                                 "expression": {"op": "ratio", "args": [leaf("BTC/USD"), leaf("self")]}})


class PublishedFeatureReplay(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def panel(self, name, *, future=None, peer=80, late=0, shift=0, protected=False):
        path = init(self.root / f"{name}.sqlite")
        with db(path, True) as c:
            bar(c, "AAPL", END, 32)
            # Prior observed peer at the upcoming cut may not substitute for a
            # missing or late scheduled peer interval.
            bar(c, "BTC/USD", PEER - 3600, 155)
            if peer is not None:
                bar(c, "BTC/USD", PEER, peer, available=END + late, shift=shift)
            if future is not None:
                bar(c, "BTC/USD", PEER + 3600, future)
                bar(c, "AAPL", END + 3600, future / 2)
            if protected:
                append(c, "consumption", "crypto/2025-03-11", {"fixture": True})
        identity = freeze_panel(path, "AAPL", ("BTC/USD",), FIRST, LAST, AS_OF, clock=AS_OF.timestamp)
        return path, identity, read_panel(path, identity)

    def evaluate(self, body):
        panel = MarketPanel(body)
        i, = (panel.ends == END).nonzero()[0]
        expression = ratio()
        result = evaluate(expression, panel.segments, panel.inputs(expression))
        return result.value[i], result.availability[i], result.status[i]

    def test_cross_market_price_and_cutoff_against_explicit_arithmetic(self):
        for name, future in (("prefix", None), ("full", 100), ("changed", 20000)):
            with self.subTest(name=name):
                _, _, body = self.panel(name, future=future, late=120)
                value, available, status = self.evaluate(body)
                self.assertEqual((value, available, status), (2.5, (END + 120) * NS, READY))
        for name, settings in (("late", {"late": 121}), ("late-changed", {"late": 121, "peer": 10000}),
                               ("gap", {"peer": None}), ("consumed", {"protected": True})):
            with self.subTest(name=name):
                _, _, body = self.panel(name, **settings)
                value, available, status = self.evaluate(body)
                self.assertTrue(pd.isna(value))
                self.assertEqual((available, status), (NAT, MISSING))

    def test_bad_interval_metadata_is_rejected_and_new_protection_invalidates_old_panel(self):
        with self.assertRaisesRegex(ExperimentIntegrityError, "scheduled completed bar"):
            self.panel("shifted", shift=60)
        path, identity, _ = self.panel("before")
        with db(path, True) as c:
            append(c, "consumption", "crypto/2025-03-11", {"fixture": True})
        with self.assertRaisesRegex(ExperimentIntegrityError, "protected discovery partitions changed"):
            read_panel(path, identity)


if __name__ == "__main__":
    unittest.main()
