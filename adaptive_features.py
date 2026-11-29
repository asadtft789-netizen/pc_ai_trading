"""Freeze and evaluate Agent 1's bounded mathematical features on the director panel."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd

import feature_expression as engine
from hourly_features import _contiguous_groups
from learning_loop import digest


FAMILIES = ('volume versus its previous mean', 'close-to-open difference',
            'completed close slope', 'standardized completed volume')
VERSION = 'phoenix-adaptive-gate/v2'


@lru_cache(maxsize=1)
def implementation():
    return sha256(Path(engine.__file__).read_bytes()).hexdigest()


def discover(variant):
    """Generate exactly one approved expression after its shared slot is charged."""
    family = variant % len(FAMILIES)
    length = (20, 12, 32)[(variant // len(FAMILIES)) % 3]
    def own(field):
        return dict(op='input', asset='self', field=field)
    def rolling(op, argument, periods):
        return dict(op=op, args=[argument], periods=periods)
    volume, close = own('volume'), own('close')
    trees = (
        dict(op='difference', args=[volume, rolling('mean', rolling('lag', volume, 1), length)]),
        dict(op='difference', args=[close, own('open')]),
        rolling('slope', close, length),
        rolling('standardize', volume, length),
    )
    expression = engine.Expression.from_dict(dict(version=engine.VERSION, expression=trees[family]))
    definition = dict(version=VERSION, expression=expression.to_dict(), evaluator=implementation(),
                      metadata=expression.metadata(), threshold=0,
                      availability='historical_original_receipt_by_cut_plus_120s_or_synthetic_completed_cut')
    return dict(definition, identity=digest(definition), description=FAMILIES[family])


def values(feature, panel, origin):
    definition = {k: v for k, v in feature.items() if k not in ('identity', 'description')}
    if (feature['version'] != VERSION or feature['evaluator'] != implementation()
            or feature['identity'] != digest(definition) or feature['threshold'] != 0):
        raise ValueError('feature differs from frozen expression or evaluator')
    expression = engine.Expression.from_dict(feature['expression'])
    if expression.metadata() != feature['metadata'] or any(asset != 'self' for asset, _ in expression.root.references()):
        raise ValueError('adaptive expression must use registered same-instrument inputs')
    result = pd.Series(np.nan, index=panel.index, dtype=float)
    for interval in _contiguous_groups(panel):
        if 'interval_kind' in interval:
            interval = interval.loc[(interval.interval_end - interval.interval_start).eq(pd.Timedelta(hours=1))]
        if interval.empty:
            continue
        cuts = interval.index.get_level_values('timestamp').tz_convert('UTC').as_unit('ns')
        if origin == 'synthetic' and 'received_at' not in interval:
            receipts = cuts
        else:
            receipts = pd.DatetimeIndex(pd.to_datetime(interval.received_at, utc=True,
                                                        format='ISO8601', errors='coerce')).as_unit('ns')
        # A late or invalid source receipt remains unavailable at the decision.
        available = ~receipts.isna() & (receipts >= cuts) & (receipts <= cuts + pd.Timedelta(seconds=120))
        dependencies = {
            (asset, field): engine.Values(interval[field].to_numpy(dtype=float), receipts.asi8,
                                          np.where(available, engine.READY, engine.MISSING).astype('uint8'))
            for asset, field in expression.root.references()
        }
        observed = engine.evaluate(expression, np.zeros(len(interval), dtype=np.int64), dependencies)
        result.loc[interval.index] = observed.value
    return result
