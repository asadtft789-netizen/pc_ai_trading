"""Disposable planner throughput fixture. Run under prlimit before imports."""
import json
from pathlib import Path
import resource
from statistics import quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import history_forward as forward
import history_forward_batch as batch
from history_inputs import SYMBOLS, encode
from test_history_forward_batch import planted


def run():
    first = batch.DAY * 30_000
    history = planted(first - 200*forward.alpha.HORIZON, count=200)
    features = {symbol: [1.2 if i == 0 else .87] * len(batch.FEATURES) for i, symbol in enumerate(SYMBOLS)}
    manifest = dict(source='synthetic-perf', origin='synthetic')
    sizes, times, forecast_count = [], [], 0
    started = perf_counter()
    with TemporaryDirectory() as temp, patch.object(forward.owner,'STATE',Path(temp)), forward._store(create=True) as c:
        c.execute('INSERT INTO cohorts VALUES(?,?,?,?)', ('fixture', first,first+150*batch.DAY,'{}'))
        for day in range(150):
            daily_new = 0
            for cycle in range(6):
                entry = first+day*batch.DAY+cycle*forward.alpha.HORIZON+forward.OFFSET
                begin = perf_counter()
                new, result = batch.calculate(c,manifest,entry,features,entry-300,entry-forward.LEAD,history,
                                              lambda requests: {})
                with c:
                    c.executemany('INSERT INTO hypotheses VALUES(?,?,?,?)', new)
                    c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)', (entry,'fixture',None,entry-300,encode(result)))
                times.append(perf_counter()-begin)
                daily_new += len(new)
                forecast_count += len(result['candidates'])
                if not new and daily_new < batch.DAILY_NEW and sum(sizes)+daily_new < batch.MAX_HYPOTHESES:
                    raise RuntimeError('benchmark search exhausted before its registered ceiling')
            sizes.append(daily_new)
            if sum(sizes) == batch.MAX_HYPOTHESES:
                break
        count, unique = c.execute('SELECT count(*),count(DISTINCT terms) FROM hypotheses').fetchone()
        assert (count,unique) == (batch.MAX_HYPOTHESES, batch.MAX_HYPOTHESES) and max(sizes) <= batch.DAILY_NEW
    wall = perf_counter()-started
    return dict(scope='synthetic_planner_and_sqlite_no_capture_or_witness',
                address_space_limit_bytes=resource.getrlimit(resource.RLIMIT_AS)[0],
                peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                distinct_hypotheses=count, simulated_eligible_days=len(sizes), cycles=len(times),
                max_daily_hypotheses=max(sizes), median_hypotheses_on_work_days=sorted(sizes)[len(sizes)//2],
                shadow_forecasts=forecast_count, wall_seconds=round(wall,3),
                hypotheses_per_second=round(count/wall,2), p95_cycle_seconds=round(quantiles(times,n=20)[18],4),
                max_cycle_seconds=round(max(times),4))


if __name__ == '__main__':
    print(json.dumps(run(),sort_keys=True))
