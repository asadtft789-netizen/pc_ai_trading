"""Independent review against the published V2.1 cross-market scheduler."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import discovery_scheduler as scheduler
from experiment_store import ExperimentIntegrityError, append
from feature_discovery_panel import freeze_panel, read_panel
from main import research_tick
from market_observations import record_observation
from market_time import equity_sessions
from paper_store import db, get, init

FIRST, LAST = date(2025, 1, 6), date(2025, 4, 4)
AS_OF = pd.Timestamp("2025-04-05T12:00:00Z")
NOW = AS_OF.timestamp()
BUDGET = "development_reserved/2025-04-05"


def bar(c, symbol, utc, price, delay):
    close = pd.Timestamp(utc, unit="s", tz="UTC")
    record_observation(c, symbol, close.isoformat(),
                       {"open": price, "close": price, "high": price + 1, "low": price - 1, "volume": 500,
                        "interval_start": close - pd.Timedelta(hours=1), "interval_end": close,
                        "interval_kind": "UTC_1h" if "/" in symbol else "XNYS_1m",
                        "feed": "v21-verified-synthetic-fixture",
                        "received_at": (close + pd.Timedelta(seconds=delay)).isoformat()})


def archive(root, *, target_hours=None, peer_delay=1):
    path = init(root / "research.sqlite", role="research")
    sessions = equity_sessions(FIRST, LAST + timedelta(days=1))
    start = int(pd.Timestamp(FIRST, tz="UTC").timestamp())
    stop = int(pd.Timestamp(LAST + timedelta(days=1), tz="UTC").timestamp())
    with db(path, True) as c:
        for i, session in enumerate(sessions):
            ends = [end for first, end in zip((session.opened, *session.cuts), session.cuts) if end - first == 3600]
            for j, end in enumerate(ends):
                if target_hours is None or j < target_hours:
                    bar(c, "AAPL", end, 40 + (j + i % 5) / 3, 2)
                bar(c, "SPY", end, 300 + i + j / 4, 3)
        for i, close in enumerate(range(start, stop, 3600)):
            bar(c, "BTC/USD", close, 100 + (i % 17) * .1, peer_delay)
    panel = freeze_panel(path, "AAPL", ("SPY", "BTC/USD"), FIRST, LAST, AS_OF, clock=lambda: NOW)
    return path, panel


def regime(panel):
    # Supply an explicit decision-time regime cohort to isolate preflight.
    return np.where(panel.input("SPY", "close").status == 0, "trend_up", "unknown")


class SchedulerRegressions(unittest.TestCase):
    def test_missing_target_coverage_does_not_debit_shared_budget(self):
        self.assertEqual(characterize(), 0)

    def test_unavailable_peer_abstains_without_shared_budget(self):
        with TemporaryDirectory() as tmp:
            path, panel = archive(Path(tmp), peer_delay=4000)
            with patch("discovery_scheduler._regimes", regime):
                answer = scheduler.advance_regime_discovery(path, panel, origin="historical", clock=lambda: NOW)
            self.assertEqual(answer["reason"], "insufficient_paired_regime_data")
            with db(path) as c:
                self.assertIsNone(get(c, BUDGET))

    def test_real_daemon_hook_separates_origins_and_replays_one_slot(self):
        with TemporaryDirectory() as tmp:
            path, panel = archive(Path(tmp))
            train = pd.DataFrame({"interval_kind": ["XNYS_1m"]}, index=pd.MultiIndex.from_tuples(
                [("AAPL", pd.Timestamp("2025-04-11T18:30Z"))], names=["symbol", "timestamp"]))
            ingest = SimpleNamespace(get_train_test_split=lambda: (train, pd.DataFrame()), diagnostics={})
            settings = SimpleNamespace(universe=SimpleNamespace(equities=["AAPL"], cryptos=["BTC/USD"]))
            original = scheduler.discovery_tick

            def daemon(path, settings, train, *, admission=None):
                return original(path, settings, train, admission=admission, clock=lambda: NOW + 2 * 86400)

            with (patch("research.ingest_observations"), patch("main.observe_new_bars", return_value={}),
                  patch("research_director.direct", return_value={}), patch("campaign_evidence.expire_campaigns", return_value={}),
                  patch("research_experience.sync_experience", return_value={}),
                  patch("discovery_scheduler._regimes", regime), patch("discovery_scheduler.discovery_tick", daemon)):
                first = research_tick(path, settings, ingest, None)["cross_market_discovery"]
                second = research_tick(path, settings, ingest, None)["cross_market_discovery"]
                portable = research_tick(path, settings, ingest, None, research_origin="synthetic")
            self.assertEqual(first, second)
            self.assertEqual(first.get("scope"), "trend_up", first)
            self.assertEqual(first["state"], "completed")
            self.assertNotIn("cross_market_discovery", portable)
            with db(path) as c:
                self.assertEqual(int(get(c, "development_reserved/2025-04-07")), 1)
            with db(path, True) as c:
                append(c, "consumption", "crypto/2025-02-04", {"fixture": True})
            with self.assertRaisesRegex(ExperimentIntegrityError, "protected discovery partitions changed"):
                read_panel(path, panel)


def characterize():
    # Independently fixed target availability: 2 realized label pairs of 5
    # scheduled pairs per ordinary session (40%, below the declared 60%).
    with TemporaryDirectory() as tmp:
        path, panel = archive(Path(tmp), target_hours=3)
        with patch("discovery_scheduler._regimes", regime):
            answer = scheduler.advance_regime_discovery(path, panel, origin="historical", clock=lambda: NOW)
        with db(path) as c:
            charged = get(c, BUDGET)
        print(f"target coverage probe reason={answer.get('reason')} charged={charged}")
        return int(charged is not None)


if __name__ == "__main__":
    if sys.argv[1:] == ["--characterize"]:
        sys.exit(characterize())
    unittest.main()
