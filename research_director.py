"""Evidence-driven selection of development experiments. Runs only in the research role."""
import hashlib
import json
import time
from collections import Counter
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

import pandas as pd

from paper_store import db, get, key, put
from phoenix_tournament import FOCUSES
from research import REGIMES, _input_digest
from research_exam import run_exam
from research_jobs import (BATCH_SECONDS, close_candidate, install_jobs, job_record,
                           register_job, reserve_candidate, run_next, terminal_records)
from research_lab import endpoint, evaluate_experiment
from research_memory import (examine, install_memory, open_questions, priorities,
                             record_question, remember, resolve_question, retrieve)
from research_proposal import select_proposal
from research_spec import NUMERIC_VERSION, PROBE_VERSION, StrategySpec, research_features


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


@lru_cache(maxsize=1)
def implementation():
    checksum = hashlib.sha256()
    for name in ('research_director', 'research_memory', 'research_proposal', 'research_lab',
                 'research_spec', 'research_exam', 'backtester', 'portfolio_policy', 'regime_detector',
                 'hourly_features', 'market_time'):
        checksum.update(Path(__file__).with_name(name + '.py').read_bytes())
    return checksum.hexdigest()


def install(c):
    install_memory(c)
    install_jobs(c)
    c.execute("""CREATE TABLE IF NOT EXISTS director_batches (
        id TEXT PRIMARY KEY, origin TEXT NOT NULL, scope TEXT NOT NULL, deadline REAL NOT NULL,
        observation TEXT NOT NULL REFERENCES research_evidence(id), exam TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS director_proposals (
        slot TEXT PRIMARY KEY REFERENCES research_candidate_slots(id), batch TEXT NOT NULL,
        ordinal INTEGER NOT NULL, lane INTEGER NOT NULL, mode TEXT NOT NULL, variant INTEGER NOT NULL,
        experiment TEXT NOT NULL, parent TEXT, context TEXT NOT NULL, priority INTEGER NOT NULL,
        behavior TEXT, candidate TEXT, provenance TEXT, UNIQUE(batch,ordinal),
        UNIQUE(batch,experiment,behavior))""")
    c.execute("""CREATE TABLE IF NOT EXISTS director_receipts (
        job TEXT PRIMARY KEY REFERENCES research_jobs(id), evidence TEXT NOT NULL REFERENCES research_evidence(id),
        batch TEXT NOT NULL, lane INTEGER NOT NULL, direction TEXT NOT NULL)""")


def _window(path, train, routing, settings, origin):
    symbols = sorted(set(settings.universe.equities) - {'SPY', 'QQQ'})
    if train.empty:
        return train, {}, 'unknown', {'reason': 'missing_development_data', 'rows': 0, 'symbols': symbols}
    panel = train.sort_index()
    times = panel.index.get_level_values('timestamp')
    with db(path) as c:
        quarantine = {r[0] for r in c.execute(
            'SELECT DISTINCT symbol FROM bar_quarantine WHERE t BETWEEN ? AND ?',
            (times.min().isoformat(), times.max().isoformat()))}
    found = set(panel.index.get_level_values('symbol'))
    allowed = sorted(set(symbols) & found - quarantine)
    panel = panel.loc[panel.index.get_level_values('symbol').isin(allowed)]
    dates = panel.index.get_level_values('timestamp').unique().sort_values()
    routes = {t.isoformat(): routing.get(t.isoformat(), 'unknown') for t in dates}
    facts = dict(rows=len(panel), symbols=allowed, unavailable_symbols=sorted(set(symbols)-set(allowed)),
                 quarantined=sorted(quarantine), feed=sorted(set(panel.feed)) if 'feed' in panel else [],
                 train_hash=_input_digest(panel), routing_hash=key(routes), regime_counts=dict(Counter(routes.values())))
    if not len(dates) or 'SPY' in quarantine:
        return panel, {}, 'unknown', dict(facts, reason='missing_or_quarantined_market')
    scope = routes[dates[-1].isoformat()]
    last = panel.xs(dates[-1], level='timestamp')
    facts.update(first=dates[0].isoformat(), last=dates[-1].isoformat(),
                 history_ready=int(last.history_ready.sum()), last_close=last.close.to_dict(),
                 last_volume=last.volume.to_dict())
    if scope not in REGIMES:
        facts['reason'] = 'anchor_regime_unavailable'
    return panel, routes, scope if scope in REGIMES else 'unknown', facts


def _receive(c):
    """Commit each lesson and the independent consumer watermark together."""
    cursor = int(get(c, 'director_result_sequence', 0))
    for job in terminal_records(c, after=cursor):
        req = job['request']
        if req.get('producer') == 'wp5-director':
            result = job['result'] or {}
            direction = result.get('direction', 'unknown')
            facts = dict(job_id=job['id'], candidate_id=req['candidate_id'], state=job['state'],
                         observation_id=req['observation'], result=result, failure=job['reason'])
            subject = key('claim', req['candidate_id'], req['experiment'], req['protocol']['endpoint'],
                          req['protocol']['risk'], req['protocol']['symbols'], req['protocol']['implementation'])
            retest = result.get('retest', 'Repeat on a complete frozen input after worker recovery.')
            eid = remember(c, origin=req['origin'], scope=req['scope'], subject=subject,
                           source_id=job['id'], evidence_set=req['input_id'], lane=job['lane'],
                           kind='experiment', facts=facts, direction=direction, retest=retest,
                           uncertainty=result.get('uncertainty', 'No measured outcome is available.'))
            c.execute("""INSERT INTO director_receipts(job,evidence,batch,lane,direction)
                         VALUES(?,?,?,?,?)""", (job['id'], eid, job['batch'], job['lane'], direction))
            if direction != 'supports':
                n = c.execute("""SELECT count(*) FROM director_receipts
                                 WHERE batch=? AND lane=? AND direction!='supports'""",
                              (job['batch'], job['lane'])).fetchone()[0]
                if n >= 3:
                    record_question(c, req['origin'], req['scope'], FOCUSES[job['lane']], 'unchanged_evidence',
                                    'Collect different observations and examine coverage before another proposal.',
                                    job['lane'])
            # Only a frozen same-claim retest on a later disjoint window can close a coverage gap.
            if direction != 'unknown':
                for q in open_questions(c, req['origin'], req['scope'], 64):
                    if q['reason'] != 'knowledge_gap' or q['subject'] != subject:
                        continue
                    previous = c.execute("""SELECT j.request FROM director_receipts r
                        JOIN research_jobs j ON j.id=r.job JOIN research_evidence e ON e.id=r.evidence
                        WHERE e.origin=? AND e.scope=? AND e.subject=? AND e.direction='unknown'
                        ORDER BY e.rowid DESC LIMIT 1""", (req['origin'], req['scope'], subject)).fetchone()
                    if previous and json.loads(previous[0])['protocol']['end'] < req['protocol']['start']:
                        resolve_question(c, q['id'], eid, 'Frozen comparison had sufficient coverage on disjoint data.')
        put(c, 'director_result_sequence', job['terminal_seq'])


def _context(c, origin, scope):
    # A paper outcome can motivate a historical question. It always keeps its own evidence identity.
    origins = ('historical', 'paper', 'shadow') if origin == 'historical' else (origin,)
    lessons, questions = [], []
    for source in origins:
        for row in retrieve(c, source, scope, limit=6):
            lessons.append(dict(origin=source, subject=row['subject'], status=row['status'],
                                citations=[e['id'] for e in row['evidence']]))
        questions.extend(open_questions(c, source, scope, 8))
    return lessons, sorted(questions, key=lambda q: -q['priority'])


def _rank(c, origin, scope, questions, adaptive):
    adjustments = priorities(c, origin, scope) if adaptive else dict.fromkeys(range(5), 0)
    favored = {'trend_up': 0, 'trend_down': 4, 'vol_expansion': 3, 'range_quiet': 2}
    return {lane: (4 if favored.get(scope) == lane else 0) + adjustments[lane]
            + max((q['priority']//10 for q in questions if q['lane'] == lane), default=0)
            for lane in range(5)}


def _plan(c, batch, ordinal, origin, lane, variant, mode, experiment, parent, context, priority, deadline):
    slot = key('proposal', batch, ordinal)
    timestamp = time.time()
    if timestamp >= deadline or not reserve_candidate(c, slot, now=timestamp, deadline=deadline):
        return None
    c.execute("""INSERT INTO director_proposals(slot,batch,ordinal,lane,variant,mode,experiment,parent,
                 context,priority) VALUES(?,?,?,?,?,?,?,?,?,?)""",
              (slot, batch, ordinal, lane, variant, mode, experiment, parent, encode(context), priority))
    put(c, 'director_allocation/' + origin, int(get(c, 'director_allocation/' + origin, 0)) + 1)
    return slot


def _mode(c, origin):
    return 'exploration' if int(get(c, 'director_allocation/' + origin, 0)) % 10 in (2, 5, 8) else 'targeted'


def _initial(c, batch, origin, scope, observation, report, deadline):
    c.execute("""INSERT INTO director_batches(id,origin,scope,observation,exam,deadline)
                 VALUES(?,?,?,?,?,?)""", (batch, origin, scope, observation, encode(report), deadline))
    lessons, questions = _context(c, origin, scope)
    ranks = _rank(c, origin, scope, questions, report['ok'] and examine(c, origin, scope)['ok'])
    unused = set(range(5))
    slots = []
    for ordinal in range(5):
        mode = _mode(c, origin)
        lane = sorted(unused, key=lambda i: (ranks[i] if mode == 'exploration' else -ranks[i], i))[0]
        unused.remove(lane)
        history = c.execute("""SELECT count(*) FROM director_proposals p JOIN director_batches b ON b.id=p.batch
                               WHERE p.lane=? AND b.origin=? AND b.scope=? AND p.experiment='screen'""",
                            (lane, origin, scope)).fetchone()[0]
        question = next((q for q in questions if q['lane'] in (None, lane)), None)
        context = dict(lessons=lessons, question=question, rank=ranks[lane],
                       rationale='underexplored alternative' if mode == 'exploration'
                       else 'test the current regime or an unresolved weakness')
        variant = history + (7 if mode == 'exploration' else 0)
        slot = _plan(c, batch, ordinal, origin, lane, variant, mode, 'screen', None, context, ranks[lane], deadline)
        if slot:
            slots.append(slot)
    return slots


def _next(c, batch, origin, scope, deadline):
    """Select one bounded follow-up using recorded outcomes and their source receipts."""
    if c.execute('SELECT 1 FROM director_proposals WHERE batch=? AND ordinal=5', (batch,)).fetchone():
        return None
    if c.execute("""SELECT 1 FROM director_proposals p JOIN research_candidate_slots s ON s.id=p.slot
                    LEFT JOIN research_jobs j ON j.id=s.job WHERE p.batch=?
                    AND (s.state='reserved' OR j.state IN ('queued','retry','running'))""", (batch,)).fetchone():
        return None
    lessons, questions = _context(c, origin, scope)
    mode = _mode(c, origin)
    rows = c.execute("""SELECT r.job,r.evidence,r.direction,p.lane,p.variant,p.priority
        FROM director_receipts r JOIN director_proposals p ON p.slot=r.job WHERE r.batch=?
        AND (SELECT count(*) FROM director_receipts a WHERE a.batch=r.batch AND a.lane=r.lane
             AND a.direction!='supports')<3 ORDER BY p.lane""", (batch,)).fetchall()
    if not rows:
        return None
    def rank(row):
        contested = any(row['evidence'] in lesson['citations'] and lesson['status'] == 'mixed'
                        for lesson in lessons)
        known = row['direction'] != 'unknown'
        return (contested, known, -row['priority'] if mode == 'exploration' else row['priority'])
    chosen = max(rows, key=rank)
    # Even a sparse screen can test whether removing a condition restores coverage.
    experiment = 'delay' if chosen['direction'] == 'supports' else 'ablation'
    parent_req = job_record(c, chosen['job'])['request']
    if experiment == 'ablation' and not any(k in parent_req['spec']['when'] for k in ('all', 'any')):
        experiment = 'delay'
    context = dict(lessons=lessons, question=next((q for q in questions if q['lane']==chosen['lane']), None),
                   parent_evidence=chosen['evidence'], rationale='test timing sensitivity' if experiment=='delay'
                   else 'isolate the contribution and coverage of one condition')
    return _plan(c, batch, 5, origin, chosen['lane'], chosen['variant'], mode, experiment, chosen['job'],
                 context, chosen['priority'], deadline)


def _materialize(path, slot, batch, origin, scope, observation, protocol, deadline, provider):
    with db(path) as c:
        plan = dict(c.execute('SELECT * FROM director_proposals WHERE slot=?', (slot,)).fetchone())
        parent = job_record(c, plan['parent']) if plan['parent'] else None
    try:
        if parent:
            spec = StrategySpec.from_dict(parent['request']['spec'])
            provenance = dict(parent['request']['proposal'], reuse_parent=parent['id'])
        else:
            spec, provenance = select_proposal(plan['lane'], plan['variant'], provider)
        behavior = spec.behavior
        declaration = endpoint(plan['experiment'])
        request = dict(producer='wp5-director', origin=origin, scope=scope, observation=observation,
                       input_id=protocol['input_id'], candidate_id=spec.identity, behavior=behavior,
                       lane=plan['lane'], mode=plan['mode'], spec=spec.to_dict(), proposal=provenance,
                       hypothesis=f"In {scope}, test whether {FOCUSES[plan['lane']]} has positive "
                                  f"net difference for {declaration['candidate']} versus {declaration['control']}.",
                       experiment=plan['experiment'], parent_job=plan['parent'], context=json.loads(plan['context']),
                       protocol=dict(protocol, endpoint=declaration))
    except (KeyError, ValueError, TypeError, OverflowError):
        with db(path, True) as c:
            close_candidate(c, slot, 'invalid')
        return
    with db(path, True) as c:
        duplicate = c.execute("""SELECT slot FROM director_proposals
            WHERE batch=? AND experiment=? AND behavior=?""", (batch, plan['experiment'], behavior)).fetchone()
        c.execute('UPDATE director_proposals SET candidate=?,provenance=? WHERE slot=?',
                  (spec.identity, encode(dict(provenance, duplicate_of=duplicate[0] if duplicate else None)), slot))
        if duplicate:
            close_candidate(c, slot, 'duplicate')
            return
        c.execute('UPDATE director_proposals SET behavior=? WHERE slot=?', (behavior, slot))
        register_job(c, slot, request, lane=plan['lane'], batch=batch, priority=plan['priority'],
                     deadline=deadline, slot_id=slot)


def direct(path, settings, train, routing, *, origin='historical', provider=None, admission=None):
    """Run a six-slot maximum batch on the inherited development split; replay is idempotent."""
    if origin not in ('synthetic', 'historical'):
        raise ValueError('invalid development origin')
    with db(path, True) as c:
        install(c)
        _receive(c)
    panel, routes, scope, facts = _window(path, train, routing, settings, origin)
    input_id = key('development-input', origin, facts)
    protocol = dict(input_id=input_id, implementation=implementation(), symbols=facts['symbols'],
                    risk=asdict(settings.risk), feature_version=NUMERIC_VERSION, probes=PROBE_VERSION,
                    start=facts.get('first'), end=facts.get('last'), evidence_class='exploratory',
                    sample='training split only', market_observation=facts)
    batch = key('director-batch', origin, scope, protocol)
    with db(path, True) as c:
        observation = remember(c, origin=origin, scope=scope, subject='market conditions',
                               source_id=input_id, kind='observation', direction='unknown', facts=facts,
                               retest='Refresh completed, source-identified observations and anchor history.')
        if scope == 'unknown':
            qid = record_question(c, origin, scope, 'market conditions', 'knowledge_gap',
                                  'Acquire usable equities and a ready SPY regime before screening.')
            return dict(state='waiting', reason=facts['reason'], question=qid, observation=observation)
    if admission and not admission.eligible():
        return dict(state='waiting', reason='available_memory', observation=observation)
    # The fixed examination runs in a separate disposable database outside the operational transaction.
    report = run_exam()
    with db(path, True) as c:
        existing = c.execute('SELECT deadline FROM director_batches WHERE id=?', (batch,)).fetchone()
        deadline = existing[0] if existing else time.time() + BATCH_SECONDS
        slots = [] if existing else _initial(c, batch, origin, scope, observation, report, deadline)
    for slot in slots:
        _materialize(path, slot, batch, origin, scope, observation, protocol, deadline, provider)
    features = None
    def evaluate(request):
        nonlocal features
        if request['input_id'] != input_id:
            raise ValueError('frozen input mismatch')
        if features is None:
            features = research_features(panel)
        return evaluate_experiment(request, panel, features, routes, settings)

    for _ in range(13):  # Six jobs with one transient retry each, plus final receipt drain.
        if admission and not admission.eligible():
            break
        job = run_next(path, evaluate, batch=batch)
        with db(path, True) as c:
            _receive(c)
            follow = _next(c, batch, origin, scope, deadline) if job is None else None
        if follow:
            _materialize(path, follow, batch, origin, scope, observation, protocol, deadline, provider)
        elif job is None:
            break
    with db(path) as c:
        states = dict(c.execute('SELECT state,count(*) FROM research_jobs WHERE batch=? GROUP BY state', (batch,)))
        count = c.execute('SELECT count(*) FROM director_receipts WHERE batch=?', (batch,)).fetchone()[0]
        next_q = open_questions(c, origin, scope, 1)
    return dict(batch=batch, observation=observation, jobs=states, lessons=count,
                state='development', next_question=next_q[0]['id'] if next_q else None)
