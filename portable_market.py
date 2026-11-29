"""Versioned, deterministic synthetic observations for the real research tick."""
from datetime import date
from functools import cached_property

import numpy as np
import pandas as pd

from hourly_features import enrich
from market_time import equity_sessions

FIXTURE = "synthetic:phoenix-portable-xnys-v1"
SYMBOLS = ("AAPL", "MSFT", "SPY")
START = date(2025, 12, 1)
STEPS = 13


class SyntheticMarket:
    def __init__(self):
        history = equity_sessions(date(2025, 9, 8), START)
        active = equity_sessions(START, date(2025, 12, 19))[:STEPS - 1]
        self.sessions = history + active
        self.history_days = len(history)
        self.stop = [history[-1].cuts[-1], *(day.cuts[-1] for day in active)]
        self.clock = [active[0].opened - 60, *(cut + 15 for cut in self.stop[1:])]
        self.diagnostics = {"source": FIXTURE, "origin": "synthetic", "interval": "completed_session_ohlcv"}

    @cached_property
    def frame(self):
        """Materialize at most one three-symbol, fixed-size feature panel for this process."""
        cuts = np.array([cut for day in self.sessions for cut in day.cuts])
        opens = [cut for day in self.sessions for cut in (day.opened, *day.cuts[:-1])]
        timestamps = pd.to_datetime(cuts, unit="s", utc=True)
        frames = []
        offset = np.arange(len(cuts))
        for i, symbol in enumerate(SYMBOLS):
            pulse = (offset + i) % 4
            trend = offset * (0.035 if symbol == "SPY" else 0.013)
            prices = 100 + i * 10 + trend + np.take([0.0, -0.3, 1.8, 0.25], pulse)
            opening = prices + np.take([-0.15, 0.1, -0.15, 0.1], pulse)
            volume = np.take([3500.0, 350.0, 1850.0, 1200.0], pulse) + i * 50
            idx = pd.MultiIndex.from_product([[symbol], timestamps], names=["symbol", "timestamp"])
            frames.append(pd.DataFrame({
                "open": opening, "close": prices, "high": np.maximum(opening, prices) + 0.21,
                "low": np.minimum(opening, prices) - 0.21, "volume": volume, "feed": FIXTURE,
                "interval_kind": "XNYS_1m", "interval_start": pd.to_datetime(opens, unit="s", utc=True),
                "interval_end": timestamps, "received_at": (timestamps + pd.Timedelta(seconds=5)).map(
                    pd.Timestamp.isoformat),
            }, index=idx))
        return enrich(pd.concat(frames))

    def at(self, step):
        """Use only received observations and preserve the same feature past on replay."""
        times = self.frame.index.get_level_values("timestamp")
        boundary = pd.Timestamp(self.sessions[self.history_days + step - 3].cuts[-1], unit="s", tz="UTC")
        end = pd.Timestamp(self.stop[step], unit="s", tz="UTC")
        train = self.frame.loc[times <= boundary]
        test = self.frame.loc[(times > boundary) & (times <= end)]
        if step == 0:
            writes = train, test
        else:
            previous = pd.Timestamp(self.stop[step - 1], unit="s", tz="UTC")
            writes = self.frame.loc[(times > previous) & (times <= end)], test.iloc[:0]
        return train, test, writes


class FixtureFeed:
    """Use the production ingestor's consumer interface with deterministic input."""
    def __init__(self, market, step):
        self.train, self.test, self.writes = market.at(step)
        self.diagnostics = market.diagnostics

    def get_train_test_split(self):
        return self.train, self.test
