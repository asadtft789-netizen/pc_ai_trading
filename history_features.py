"""Versioned causal BTC/ETH features on the sealed 2025 sandbox clock."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isfinite
import os

# The installed sandbox has a single heavy worker and a low process/thread limit.
for variable in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'BLIS_NUM_THREADS'):
    os.environ[variable] = '1'

import numpy as np

from history_inputs import SPAN, SYMBOLS, encode

VERSION = 'btc-eth-causal-5m-v1'
START = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
STOP = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
BARS = (STOP - START) // SPAN
DAY = 86400
HORIZONS = (1, 4, 12, 24)
LOOKBACK = 288
CORE = ('return_1h', 'return_4h', 'return_12h', 'return_24h', 'volatility_1h',
        'volatility_12h', 'bar_range', 'bar_body')
FLOW = ('relative_volume_1h_24h', 'relative_trades_1h_24h', 'taker_share_1h', 'taker_share_4h')
CROSS = ('relative_return_1h', 'relative_return_4h', 'peer_return_12h', 'paired_correlation_4h')
GROUPS = {'core': CORE, 'flow': CORE + FLOW, 'relative': CORE + CROSS, 'combined': CORE + FLOW + CROSS}
NAMES = CORE + FLOW + CROSS
# Earliest test follows four months of expanding training and calibration.
FOLD_SPAN = 42 * DAY
FOLDS = tuple((STOP - n * FOLD_SPAN, STOP - (n - 1) * FOLD_SPAN) for n in range(6, 0, -1))
CALIBRATION = 28 * DAY
EMBARGO = (24 * 12 + 2) * SPAN


@dataclass(frozen=True)
class Sample:
    clock: np.ndarray
    entry: np.ndarray
    settlement: np.ndarray
    asset: np.ndarray
    features: np.ndarray
    gross: np.ndarray

    def partition(self, start, stop):
        """A slice owns its decision and the full delayed-entry label."""
        return (start <= self.clock) & (self.settlement < stop)


def _retained(connection):
    return connection.execute('''SELECT b.symbol,b.t,b.o,b.c,b.raw,
        EXISTS (SELECT 1 FROM conflicts x WHERE x.symbol=b.symbol AND x.t=b.t)
        FROM bars b ORDER BY b.symbol,b.t''')


def load(connection, *, prices=True):
    """Bind original raw observations and disputed bars, even when excluded."""
    panel = np.full((len(SYMBOLS), BARS, 7), np.nan) if prices else None
    symbols = {symbol: idx for idx, symbol in enumerate(SYMBOLS)}
    digest = sha256((VERSION + '\n').encode())
    counts = dict.fromkeys(SYMBOLS, 0)
    disputes = 0
    for symbol, stamp, opening, close, raw, disputed in _retained(connection):
        if symbol not in symbols or not START <= stamp < STOP or stamp % SPAN:
            raise ValueError('opportunity observations must use the sealed 2025 five-minute archive')
        counts[symbol] += 1
        disputes += disputed
        digest.update(encode([symbol, stamp, opening, close, bool(disputed)]).encode())
        digest.update(raw.encode())
        digest.update(b'\n')
        if panel is not None and not disputed:
            original = json.loads(raw)
            if (len(original) != 12 or int(original[0]) != stamp * 10**6
                    or (stamp + SPAN) * 10**6 - int(original[6]) not in (1, 1000)):
                raise ValueError('retained raw bar disagrees with the sealed clock')
            o, h, low, c, volume, trades, taker = (float(original[i]) for i in (1, 2, 3, 4, 5, 8, 9))
            if (not all(isfinite(value) for value in (o, h, low, c, volume, trades, taker))
                    or o != opening or c != close or not 0 < low <= min(o, c) <= max(o, c) <= h
                    or volume < 0 or not 0 <= taker <= volume or trades < 0 or not trades.is_integer()):
                raise ValueError('retained raw bar disagrees with admissible OHLCV')
            panel[symbols[symbol], (stamp - START) // SPAN] = o, h, low, c, volume, trades, taker
    if not all(counts.values()):
        raise ValueError('opportunity evaluation requires both sealed asset streams')
    return dict(sha256=digest.hexdigest(), counts=counts, disputed_bars=disputes), panel


def _prefix(series):
    return np.concatenate(([0.0], np.cumsum(series, dtype=np.float64)))


def _sum(prefix, at, size):
    return prefix[at + 1] - prefix[at + 1 - size]


def _consecutive(breaks, first, last):
    return breaks[last + 1] == breaks[first]


def samples(panel, horizon):
    width = horizon * 12
    indices = np.arange(LOOKBACK, BARS - width - 1)
    entries = indices + 2
    # A single UTC lattice prevents overlapping holdings for each horizon.
    indices = indices[((START // SPAN + entries) % width) == 0]
    present = np.isfinite(panel[:, :, 0])
    joint = _prefix(~present.all(axis=0))
    indices = indices[_consecutive(joint, indices - LOOKBACK, indices)]
    entry = indices + 2
    last = entry + width - 1
    log_close = np.log(np.where(present, panel[:, :, 3], 1.0))
    returns = np.diff(log_close, axis=1, prepend=log_close[:, :1])
    paired = _prefix(returns[0] * returns[1])
    total, squares = [_prefix(v) for v in returns], [_prefix(v * v) for v in returns]
    output = np.empty((len(indices), len(SYMBOLS), len(NAMES)), dtype=np.float64)
    labels = np.full((len(indices), len(SYMBOLS)), np.nan)
    for asset, (opening, high, low, close, volume, trades, taker) in enumerate(panel.transpose(0, 2, 1)):
        own, peer = log_close[asset], log_close[1 - asset]
        at = indices

        def volatility(size):
            mean = _sum(total[asset], at, size) / size
            return np.sqrt(np.maximum(0, _sum(squares[asset], at, size) / size - mean**2))

        def short_activity(values):
            prefix = _prefix(np.nan_to_num(values))
            return np.log1p(_sum(prefix, at, 12) / 12) - np.log1p(_sum(prefix, at, 288) / 288)

        safe_volume, safe_taker = _prefix(np.nan_to_num(volume)), _prefix(np.nan_to_num(taker))

        def taker_share(size):
            denominator = _sum(safe_volume, at, size)
            return np.divide(_sum(safe_taker, at, size), denominator,
                             out=np.full(len(at), .5), where=denominator > 0)

        mean_a, mean_b = (_sum(moments, at, 48) / 48 for moments in total)
        cov = _sum(paired, at, 48) / 48 - mean_a * mean_b
        var_a, var_b = (np.maximum(0, _sum(moment, at, 48) / 48 - mean**2)
                        for moment, mean in zip(squares, (mean_a, mean_b), strict=True))
        scale = np.sqrt(var_a * var_b)
        corr = np.divide(cov, scale, out=np.zeros_like(cov), where=scale > 1e-16)
        output[:, asset] = np.column_stack((
            *(own[at] - own[at - size] for size in (12, 48, 144, 288)),
            volatility(12), volatility(144), np.log(high[at]) - np.log(low[at]),
            own[at] - np.log(opening[at]), short_activity(volume), short_activity(trades),
            taker_share(12), taker_share(48),
            own[at] - own[at - 12] - peer[at] + peer[at - 12],
            own[at] - own[at - 48] - peer[at] + peer[at - 48],
            peer[at] - peer[at - 144], np.clip(corr, -1, 1),
        ))
        settled = _consecutive(_prefix(~present[asset]), at, last)
        labels[settled, asset] = 10_000 * (close[last[settled]] / opening[entry[settled]] - 1)
    if not np.isfinite(output).all() or np.any(np.isinf(labels)):
        raise ValueError('nonfinite opportunity features or targets')
    return Sample(np.repeat(START + (indices + 1) * SPAN, len(SYMBOLS)),
                  np.repeat(START + entry * SPAN, len(SYMBOLS)),
                  np.repeat(START + (last + 1) * SPAN, len(SYMBOLS)),
                  np.tile(np.arange(len(SYMBOLS)), len(indices)), output.reshape(-1, len(NAMES)), labels.ravel())
