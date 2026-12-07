"""One year of synthetic forward custody and a measured, signed activation path."""
import argparse
from itertools import combinations, product
import json
from math import sin
from pathlib import Path
import resource
from statistics import median
import subprocess
from time import perf_counter

import history_forward as forward
import history_forward_batch as batch
import history_forward_receipts as receipts
from history_inputs import SPAN, SYMBOLS, digest, encode
from history_quality import amount
from test_history_forward_activation import ActivationCases


def _read_cgroup(name):
    membership = next(line.split('::',1)[1] for line in Path('/proc/self/cgroup').read_text().splitlines()
                      if line.startswith('0::'))
    return (Path('/sys/fs/cgroup')/membership.lstrip('/')/name).read_text().strip()


def _limits():
    cpu = _read_cgroup('cpu.max')
    quota, period = map(int,cpu.split())
    memory, swap = int(_read_cgroup('memory.max')), _read_cgroup('memory.swap.max')
    swap_devices = len(Path('/proc/swaps').read_text().splitlines())-1
    if (quota*4 != period or memory != 192*1024**2 or (swap != '0' and swap_devices != 0)
            or _read_cgroup('memory.swap.current') != '0'):
        raise RuntimeError('require enforced 192 MiB RAM, no swap, and 25% CPU cgroup limits')
    return dict(cpu_max=cpu,memory_max=memory,memory_swap_max=swap,host_swap_devices=swap_devices,
                pids_max=_read_cgroup('pids.max'))


def _hypotheses():
    terms = [((name,side,rank),) for name,side,rank in product(batch.NAMES,('high','low'),batch.search.Q)]
    for left,right in combinations((row[0] for row in terms),2):
        if batch.MECHANISMS[left[0]] != batch.MECHANISMS[right[0]]:
            terms.append(tuple(sorted((left,right))))
        if len(terms) == batch.MAX_HYPOTHESES:
            break
    return [(digest([batch.VERSION,row]),index,encode(row),'synthetic_year_fixture') for index,row in enumerate(terms,1)]


def _seed_fixture(item, year):
    # Reserve all development intervals through the normal signed interface.
    item.now = item.start-120
    windows = []
    start = item.start
    left = year
    while left:
        days = min(31,left)
        manifest = item.manifest(start,days)
        doc,sig = item.signed('forward-register',manifest=manifest)
        cohort = forward.register(item.site,item.signers,item.witness,doc,sig,item.rights)
        windows.append((cohort,start,start+days*forward.DAY))
        start += days*forward.DAY
        left -= days
    live_manifest = item.manifest(start,7)
    doc,sig = item.signed('forward-register',manifest=live_manifest)
    live_cohort = forward.register(item.site,item.signers,item.witness,doc,sig,item.rights)
    first = start+forward.alpha.HORIZON+forward.OFFSET
    example,_ = item.observation(live_cohort,first)
    features = forward._features(example['observations'],first,live_manifest)
    catalog = _hypotheses()
    chosen = catalog[:24]
    size = dict.fromkeys(('0','20','40'),'400')
    count = 0
    journal = forward._witness(item.site,item.witness)
    previous = journal.head()
    sequence = previous['sequence']
    seed_start = perf_counter()
    with forward._store() as c,c:
        c.executemany('INSERT INTO hypotheses VALUES(?,?,?,?)',catalog)
        for cohort,left,right in windows:
            for entry in range(left+forward.alpha.HORIZON+forward.OFFSET,right-forward.alpha.HORIZON+1,forward.alpha.HORIZON):
                count += 1
                signal = sin(count*.57)
                panel, labels = {},{}
                for slot,symbol in enumerate(SYMBOLS):
                    polarity = signal*(1 if slot == 0 else -1)
                    panel[symbol] = [None if value is None else value+max(abs(value)*.3,.00001)*
                                     (polarity-.42+sin(index+count*.17)*.38)
                                     for index,value in enumerate(features[symbol])]
                    labels[symbol] = polarity*350+22*sin(count*.33)
                shadow = SYMBOLS[signal<0]
                candidates = {key:dict(terms=forward.inputs.parse(raw),screen=dict(status='screen_pass',behavior=digest(key)),
                                       simulation=dict(adaptive_taken=True,adaptive_notional_usd=size),shadow_symbol=shadow,
                                       predictions={symbol:dict(gross_bps=125.,condition=symbol==shadow,probability_40=.7)
                                                    for symbol in SYMBOLS}) for key,_,raw,_ in chosen}
                cutoff = entry-forward.LEAD
                observation = dict(receipt=dict(document=dict(observations=[dict(symbol=symbol,warmup=[
                    item.bar(cutoff-(forward.alpha.WARMUP+1-i)*SPAN,symbol) for i in range(forward.alpha.WARMUP)])
                    for symbol in SYMBOLS])),features=panel,candidates=candidates,screens=[],batch=batch.VERSION)
                c.execute('INSERT INTO forecasts VALUES(?,?,?,?,?)',(entry,cohort,None,entry-60,encode(observation)))
                c.execute('INSERT INTO seals VALUES(?,?,?)',(entry,entry-59,digest([cohort,entry])))
                for symbol in SYMBOLS:
                    target = [item.bar(at,symbol) for at in range(entry,entry+forward.alpha.HORIZON,SPAN)]
                    gross = labels[symbol]
                    outcome = dict(receipt=dict(document=dict(source=item.source,target=target)),gross_bps=str(gross),
                                   candidate_results=batch.settle(observation,symbol,amount(gross)))
                    c.execute('INSERT INTO outcomes VALUES(?,?,?,?,?)',(entry,symbol,entry+forward.alpha.HORIZON,gross,encode(outcome)))
        projection = forward._project(c,check=True)
    # The aged prefix uses synthetic historical projections. The terminal head
    # authenticates the actual SQLite projection, and all measured writes use the real protocol.
    for index in range(4*count):
        sequence += 1
        state = projection if index == 4*count-1 else digest(['synthetic-aged-projection',sequence])
        intent = journal._append(sequence,'intent',previous=digest(previous),operation='forward_outcome',
                                 identity=digest(['synthetic-year',sequence]),expected_state=state,context={'clock':item.now})
        previous = journal._append(sequence,'head',previous=digest(previous),intent=digest(intent),state=state,aborted=False)
    journal._anchor(previous,start-1)
    counts = dict(age_days=year,aged_forecasts=count,aged_outcomes=2*count,aged_checkpoint_transactions=sequence,
                  hypothesis_slots=len(catalog),database_bytes=forward._path().stat().st_size,
                  materialization_seconds=round(perf_counter()-seed_start,3))
    return live_cohort,first,counts


def _move_packet(item, outbox, stem, record):
    body,sig = record
    packet = receipts.publish(outbox,stem,(encode(body)+'\n').encode('ascii'),sig)
    subprocess.run(['rsync','-rt','--ignore-existing',str(packet),str(item.root/'forward-inbox')+'/'],check=True)


def _cases(item, year, cycles):
    cohort,first,measure = _seed_fixture(item,year)
    outbox = item.root/'qualification-outbox'
    outbox.mkdir(mode=0o700)
    predict,settle,proof = [],[],[]
    candidates = labels = 0
    for test in range(cycles):
        # Jump one lattice after settlement so the next pre-entry clock is still in the future.
        entry = first+test*2*forward.alpha.HORIZON
        item.now = entry-12*60
        started = perf_counter()
        _move_packet(item,outbox,f'observe-{entry}',item.observation(cohort,entry))
        forecast = item.tick()
        assert forecast['state']=='forecast_sealed' and forecast['witnessed_at']<entry,forecast
        predict.append(perf_counter()-started)
        candidates += forecast['sealed_candidates']
        item.now = entry+forward.alpha.HORIZON
        started = perf_counter()
        for symbol in SYMBOLS:
            _move_packet(item,outbox,f'outcome-{entry}-{symbol}',item.outcome(cohort,entry,symbol))
        settled = item.tick()
        assert {row['symbol'] for row in settled['processed'] if row['state']=='settled'}==set(SYMBOLS),settled
        settle.append(perf_counter()-started)
        labels += len(settled['processed'])
        started = perf_counter()
        item.tick()
        proof.append(perf_counter()-started)
    assert candidates, 'the qualified path must seal candidate predictions'
    def timings(values):
        return [round(value,3) for value in values]
    return dict(measure,cycles=cycles,sealed_candidate_forecasts=candidates,settled_symbol_receipts=labels,
                forecast_seconds=timings(predict),settlement_pair_seconds=timings(settle),idle_verify_seconds=timings(proof),
                median_forecast_seconds=round(median(predict),3),median_settlement_pair_seconds=round(median(settle),3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--days',type=int,default=365)
    parser.add_argument('--cycles',type=int,default=3)
    args = parser.parse_args()
    resource_limits = _limits()
    item = ActivationCases()
    item.setUp()
    try:
        result = _cases(item,args.days,args.cycles)
    finally:
        item.doCleanups()
    print(json.dumps(dict(result,limits=resource_limits,peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                          cgroup_memory_peak_bytes=int(_read_cgroup('memory.peak')),
                          cgroup_memory_events=dict(line.split() for line in _read_cgroup('memory.events').splitlines())),sort_keys=True))


if __name__ == '__main__':
    main()
