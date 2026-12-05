"""Evidence-driven selection of development experiments. Runs only in the research role."""
import hashlib
import json
import time
from collections import Counter
from dataclasses import asdict, replace
from functools import lru_cache
from pathlib import Path

import pandas as pd

import adaptive_research as adaptive_memory
import adaptive_exam
import adaptive_features
import research_diagnostics
import research_gap
import research_receipt
from behavior_revision import seen_revision

from experiment_store import ExperimentIntegrityError, append, needed
from historical_validation import development_equity_panel, protected_equity_sessions
from hourly_features import enrich, feature_column
from market_time import MINUTE_INTERVAL
from paper_store import db, get, key, put
from regime_detector import point_in_time_regimes
from phoenix_tournament import FOCUSES
from research import REGIMES, _input_digest
from research_exam import run_exam
from research_jobs import (BATCH_SECONDS, close_candidate, install_jobs, job_record,
                           recover_jobs, register_job, reserve_candidate, run_next, terminal_records)
from research_lab import _calendar_masks, endpoint, evaluate_experiment
from research_memory import (examine, install_memory, open_questions, priorities,
                             record_question, remember, resolve_question, retrieve)
from research_proposal import select_proposal
from research_spec import NUMERIC_VERSION, PROBE_VERSION, StrategySpec, research_features
from strategy_worker import validate_source


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


@lru_cache(maxsize=1)
def implementation():
    checksum = hashlib.sha256()
    for name in ('research_director', 'research_memory', 'research_proposal', 'research_lab',
                 'research_spec', 'research_exam', 'backtester', 'portfolio_policy', 'regime_detector',
                 'hourly_features', 'market_time', 'strategy_worker', 'historical_validation', 'experiment_store',
                 'adaptive_research', 'adaptive_features', 'adaptive_exam', 'behavior_revision', 'research_gap',
                 'research_receipt',
                 'research_diagnostics', 'legacy_research'):
        checksum.update(Path(__file__).with_name(name + '.py').read_bytes())
    checksum.update(adaptive_features.implementation().encode())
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


def _window(path, train, routing, settings, origin, *, gap_aware=False):
    symbols = sorted(set(settings.universe.equities) - {'SPY', 'QQQ'})
    if train.empty:
        return train, {}, 'unknown', {'reason': 'missing_development_data', 'rows': 0, 'symbols': symbols}
    panel = train.sort_index()
    if origin == 'historical':
        if 'interval_kind' not in panel:
            return panel.iloc[:0], {}, 'unknown', dict(reason='missing_interval_provenance', rows=0, symbols=symbols)
        panel = panel.loc[panel.interval_kind.eq(MINUTE_INTERVAL if gap_aware else 'XNYS_1m')]
        if panel.empty:
            return panel, {}, 'unknown', dict(reason='missing_development_data', rows=0, symbols=symbols)
        panel, window = development_equity_panel(path, panel)
        if panel.empty:
            return panel, {}, 'unknown', dict(reason='no_unreserved_development_data', rows=0, symbols=symbols)
        # Historical receipts can arrive after bar close, but must exist at the frozen replay cutoff.
        # Prefer the original receipt for the same observation, so a repeat download cannot move it.
        times = panel.index.get_level_values('timestamp')
        if not gap_aware and 'received_at' in panel:
            with db(path) as c:
                original = {(row['symbol'], pd.Timestamp(row['t'])): row['received_at']
                        for row in c.execute("""SELECT b.symbol,b.t,b.received_at FROM usable_bars b
                        JOIN experiment_records p ON p.kind='partition'
                          AND p.id='equity/'||substr(b.t,1,10) AND p.body='{"role":"development"}'
                        WHERE b.t BETWEEN ? AND ? AND b.interval_kind='XNYS_1m'
                          AND NOT EXISTS (SELECT 1 FROM experiment_records e
                              WHERE e.kind='consumption' AND e.id=p.id)""",
                                             (times.min().isoformat(), times.max().isoformat()))}
            panel = panel.assign(received_at=[original.get(index, receipt)
                                             for index, receipt in panel.received_at.items()])
        received = pd.to_datetime(panel.get('received_at', pd.Series(dtype=str)),
                                  utc=True, format='ISO8601', errors='coerce')
        cutoff = pd.Timestamp.now(tz='UTC')
        if not received.empty and not received.isna().any() and (gap_aware or received.max() <= cutoff):
            cutoff = received.max()
        window['available_by'] = cutoff.isoformat()
        facts = dict(rows=len(panel), symbols=symbols, development_window=window)
        minute_source = {}
        try:
            if gap_aware:
                if received.empty or received.isna().any() or (received < times).any():
                    raise ValueError('invalid_receipt_time')
                timely = received < times + research_gap.MINUTE
                panel, received = panel.loc[timely], received.loc[timely]
                minute_source['late_feature_minutes'] = int((~timely).sum())
            cohort = panel.loc[panel.index.get_level_values('symbol').isin([*symbols, 'SPY'])]
            if cohort.empty or 'SPY' not in cohort.index.get_level_values('symbol'):
                raise ValueError('anchor_regime_unavailable')
            if (not gap_aware and
                    len(cohort) != cohort.index.get_level_values('timestamp').nunique() * (len(symbols) + 1)):
                raise ValueError('incomplete_cohort')
            _calendar_masks(cohort, origin, {}, window, gap_aware=gap_aware)
            panel = panel.assign(received_at=received.map(lambda stamp: stamp.isoformat()))
            if gap_aware:
                anchor = panel.xs('SPY', level='symbol')
                minute_source.update(anchor_hash=_input_digest(anchor), anchor_receipt_hash=key(anchor.received_at.tolist()))
        except ValueError as exc:
            return panel, {}, 'unknown', dict(facts, reason=str(exc))
        # Recompute readiness and routing using only unreserved observations.
        panel = enrich(panel)
        labels, _ = point_in_time_regimes(panel)
        routing = {t.isoformat(): label for t, label in labels.groupby(level='timestamp').first().items()}
    times = panel.index.get_level_values('timestamp')
    quarantine = set()
    if not gap_aware:  # Distributed minute intake has already excluded each disputed original.
        with db(path) as c:
            quarantine = {r[0] for r in c.execute(
                'SELECT DISTINCT symbol,t FROM bar_quarantine WHERE t BETWEEN ? AND ?',
                (times.min().isoformat(), times.max().isoformat()))
                          if origin != 'historical' or r[1][:10] not in window['protected']}
    found = set(panel.index.get_level_values('symbol'))
    allowed = sorted(set(symbols) & found - quarantine)
    panel = panel.loc[panel.index.get_level_values('symbol').isin(allowed)]
    dates = panel.index.get_level_values('timestamp').unique().sort_values()
    routes = {t.isoformat(): routing.get(t.isoformat(), 'unknown') for t in dates}
    facts = dict(rows=len(panel), symbols=symbols, available_symbols=allowed, unavailable_symbols=sorted(set(symbols)-set(allowed)),
                 quarantined=sorted(quarantine), feed=sorted(set(panel.feed)) if 'feed' in panel else [],
                 train_hash=_input_digest(panel), routing_hash=key(routes), regime_counts=dict(Counter(routes.values())))
    if origin == 'historical':
        facts['development_window'] = window
        facts['receipt_hash'] = key(panel.received_at.tolist())
    if not len(dates) or 'SPY' in quarantine:
        return panel, {}, 'unknown', dict(facts, reason='missing_or_quarantined_market')
    scope = routes[dates[-1].isoformat()]
    signal_cut = dates[-1]
    if gap_aware:
        cuts = research_gap.target_cuts(panel, symbols)
        warm = panel.history_ready.groupby(level='timestamp').sum().reindex(cuts).eq(len(symbols))
        ready = [cut for cut in cuts[warm] if routes[cut.isoformat()] in REGIMES]
        facts.update(minute_source, decision_timestamps=len(ready), complete_target_timestamps=len(cuts))
        if not ready:
            return panel, routes, 'unknown', dict(facts, reason='no_ready_minute_windows')
        signal_cut = ready[-1]
        scope = routes[signal_cut.isoformat()]
        facts['observed_regime_at'] = signal_cut.isoformat()
    last = panel.xs(signal_cut, level='timestamp')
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
            append(c, 'exploratory_result', job['id'],
                   dict(state=job['state'], reason=job['reason'], result=job['result'],
                        attempts=job['attempts'], origin=req['origin']))
            facts = dict(job_id=job['id'], candidate_id=req['candidate_id'], state=job['state'],
                         observation_id=req['observation'], result=result, failure=job['reason'])
            subject = key('claim', req['candidate_id'], req['experiment'], req['protocol']['endpoint'],
                          req['protocol']['risk'], req['protocol']['symbols'], req['protocol'].get('parent_policy'),
                          req['protocol']['implementation'])
            if req.get('planner') == adaptive_memory.VERSION:
                subject = 'adaptive/' + req['hypothesis_id']
            retest = result.get('retest', 'Repeat on a complete frozen input after worker recovery.')
            eid = remember(c, origin=req['origin'], scope=req['scope'], subject=subject,
                           source_id=job['id'], evidence_set=req['input_id'], lane=job['lane'],
                           kind='experiment', facts=facts, direction=direction, retest=retest,
                           uncertainty=result.get('uncertainty', 'No measured outcome is available.'))
            c.execute("""INSERT INTO director_receipts(job,evidence,batch,lane,direction)
                         VALUES(?,?,?,?,?)""", (job['id'], eid, job['batch'], job['lane'], direction))
            if req.get('planner') == adaptive_memory.VERSION:
                adaptive_memory.outcome(c, job, req, eid)
            if _unsuccessful(c, req['origin'], req['scope'], req['input_id'], job['lane']) >= 3:
                record_question(c, req['origin'], req['scope'], FOCUSES[job['lane']], 'unchanged_evidence',
                                'Collect different observations and examine coverage before another proposal.',
                                job['lane'])
            # Only a frozen same-claim retest on a later disjoint window can close a coverage gap.
            if direction != 'unknown':
                for q in c.execute("""SELECT id FROM research_questions WHERE origin=? AND scope=?
                            AND subject=? AND resolution IS NULL AND reason='knowledge_gap'""",
                                   (req['origin'], req['scope'], subject)).fetchall():
                    previous = c.execute("""SELECT j.request FROM director_receipts r
                        JOIN research_jobs j ON j.id=r.job JOIN research_evidence e ON e.id=r.evidence
                        WHERE e.origin=? AND e.scope=? AND e.subject=? AND e.direction='unknown'
                        ORDER BY e.rowid DESC LIMIT 1""", (req['origin'], req['scope'], subject)).fetchone()
                    if previous and json.loads(previous[0])['protocol']['end'] < req['protocol']['start']:
                        resolve_question(c, q['id'], eid, 'Frozen comparison had sufficient coverage on disjoint data.')
        put(c, 'director_result_sequence', job['terminal_seq'])


def _unsuccessful(c, origin, scope, input_id, lane):
    return c.execute("""SELECT count(*) FROM research_evidence e
        JOIN director_receipts r ON r.evidence=e.id JOIN research_jobs j ON j.id=r.job
        WHERE e.origin=? AND e.scope=? AND e.evidence_set=? AND e.lane=?
        AND e.direction!='supports' AND j.state='completed'""", (origin, scope, input_id, lane)).fetchone()[0]


def _context(c, origin, scope):
    # A paper outcome can motivate a historical question. It always keeps its own evidence identity.
    origins = ('historical', 'paper', 'shadow') if origin == 'historical' else (origin,)
    from research_outcomes import paper_evidence_subject, paper_question_is_active

    lessons, questions = [], []
    for source in origins:
        private_paper = source == 'paper' and get(c, 'state_role') == 'research'
        for row in retrieve(c, source, scope, limit=6):
            citations = [e['id'] for e in row['evidence']
                         if not private_paper or paper_evidence_subject(c, e['id'], scope)]
            if citations or not private_paper:
                lessons.append(dict(origin=source, subject=row['subject'],
                                    status='observational' if private_paper else row['status'], citations=citations))
        questions.extend(q for q in open_questions(c, source, scope, 8)
                         if not private_paper or paper_question_is_active(c, q['id'], scope))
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


def _initial(c, batch, origin, scope, observation, report, deadline, input_id, protocol=None):
    c.execute("""INSERT INTO director_batches(id,origin,scope,observation,exam,deadline)
                 VALUES(?,?,?,?,?,?)""", (batch, origin, scope, observation, encode(report), deadline))
    lessons, questions = _context(c, origin, scope)
    ranks = _rank(c, origin, scope, questions, report['ok'] and examine(c, origin, scope)['ok'])
    unused = set(range(5))
    slots = []
    if protocol is not None:
        diagnostics = research_diagnostics.questions(c, origin, scope, protocol)
        recent = adaptive_memory.records(c, adaptive_memory.RECEIPT, origin=origin, scope=scope, limit=64)
        if 'receipt_policy' in protocol:
            recent = [(ident, row) for ident, row in recent
                      if needed(c, 'exploratory_registration', ident)['protocol'].get('receipt_policy')
                      == protocol['receipt_policy']]
        yield_by_action = adaptive_memory.meta(c, origin, scope)
    for ordinal in range(5):
        mode = _mode(c, origin)
        lane = sorted(unused, key=lambda i: (ranks[i] if mode == 'exploration' else -ranks[i], i))[0]
        unused.remove(lane)
        if _unsuccessful(c, origin, scope, input_id, lane) >= 3:
            continue
        history = c.execute("""SELECT count(*) FROM director_proposals p JOIN director_batches b ON b.id=p.batch
                               WHERE p.lane=? AND b.origin=? AND b.scope=? AND p.experiment='screen'""",
                            (lane, origin, scope)).fetchone()[0]
        question = next((q for q in questions if q['lane'] in (None, lane)), None)
        context = dict(lessons=lessons, question=question, rank=ranks[lane],
                       rationale='underexplored alternative' if mode == 'exploration'
                       else 'test the current regime or an unresolved weakness')
        variant = history + (7 if mode == 'exploration' else 0)
        experiment, parent, priority = 'screen', None, ranks[lane]
        if protocol is not None:
            passed = report.get('adaptive', {}).get('ok', False)
            options = adaptive_memory.study_options(c, recent, lane, protocol,
                                                    discovery=True, question=question) if passed else [
                                                        adaptive_memory.Option('screen', lane)]
            if passed:
                options = [replace(option, question=option.question + research_diagnostics.weight(
                    diagnostics, question, lane, option.action)) for option in options]
            decision, factors = adaptive_memory.pick(options, yield_by_action, mode)
            experiment, parent = decision.action, decision.parent
            if passed:
                question = research_diagnostics.for_action(diagnostics, question, lane, experiment)
                context['question'] = question
            sources = adaptive_memory.motivation(c, origin, scope, question)
            citations = [row['id'] for row in sources]
            if parent:
                citations.insert(0, needed(c, adaptive_memory.RECEIPT, parent)['evidence_id'])
            context['selection'] = dict(factors, action=experiment, parent=parent,
                                        sources=citations, exam_passed=passed)
            priority += factors['score']
        slot = _plan(c, batch, ordinal, origin, lane, variant, mode, experiment, parent, context, priority, deadline)
        if slot:
            slots.append(slot)
    return slots


def _experience_intervention(c, questions):
    modes = {'abstention_counterfactual': 'guard_ablation', 'volume_association': 'guard_ablation',
             'entry_signal_association': 'guard_ablation', 'failure_investigation': 'policy_delay',
             'regime_shift': 'policy_delay', 'volatility_association': 'policy_delay'}
    for question in questions:
        intervention = modes.get(question['reason'])
        if question['origin'] != 'paper' or intervention is None:
            continue
        strategy = question['subject'].partition('/')[2]
        row = c.execute('SELECT source,rule_ids FROM strategies WHERE id=?', (strategy,)).fetchone()
        if row is None:
            continue
        try:
            guard = json.loads(row['rule_ids'])[0]
            feature_column(guard)
            validate_source(row['source'])
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        return question, intervention, dict(strategy_id=strategy, source=row['source'], guard=guard)
    return None


def _next(c, batch, origin, scope, deadline, input_id, *, allow_paper_policy=True):
    """Select a counterfactual, including a second distinct test after repeated failure."""
    later = c.execute("""SELECT p.ordinal,p.experiment,p.parent,r.direction FROM director_proposals p
        LEFT JOIN director_receipts r ON p.slot=r.job WHERE p.batch=? AND p.ordinal>=5
        ORDER BY p.ordinal DESC LIMIT 1""", (batch,)).fetchone()
    if later and (later['ordinal'] == 6 or later['direction'] in (None, 'supports')):
        return None
    if c.execute("""SELECT 1 FROM director_proposals p JOIN research_candidate_slots s ON s.id=p.slot
                    LEFT JOIN research_jobs j ON j.id=s.job WHERE p.batch=?
                    AND (s.state='reserved' OR j.state IN ('queued','retry','running'))""", (batch,)).fetchone():
        return None
    lessons, questions = _context(c, origin, scope)
    mode = _mode(c, origin)
    intervention = (_experience_intervention(c, questions)
                    if allow_paper_policy and origin == 'historical' and not later else None)
    if intervention:
        question, experiment, policy = intervention
        lane = question['lane'] if question['lane'] is not None else 4
        if _unsuccessful(c, origin, scope, input_id, lane) < 3:
            context = dict(lessons=lessons, question=question, parent_policy=policy,
                           rationale='test the frozen policy implicated by the paper observation')
            return _plan(c, batch, 5, origin, lane, 0, mode, experiment, None, context, 10, deadline)
    rows = c.execute("""SELECT r.job,r.evidence,r.direction,p.lane,p.variant,p.priority,
        l.supporting>0 AND l.challenging>0 AS contested
        FROM director_receipts r JOIN director_proposals p ON p.slot=r.job
        JOIN research_evidence e ON e.id=r.evidence JOIN research_lessons l
        ON l.origin=e.origin AND l.scope=e.scope AND l.subject=e.subject
        JOIN research_jobs j ON j.id=r.job
        WHERE r.batch=? AND p.ordinal<5 AND j.state='completed' ORDER BY p.lane""", (batch,)).fetchall()
    rows = [r for r in rows if _unsuccessful(c, origin, scope, input_id, r['lane']) < 3]
    if later:
        rows = [r for r in rows if r['job'] == later['parent'] and r['direction'] != 'supports']
    if not rows:
        return None

    def rank(row):
        return (row['contested'], row['direction'] != 'unknown',
                -row['priority'] if mode == 'exploration' else row['priority'])

    chosen = max(rows, key=rank)
    experiment = 'delay' if chosen['direction'] == 'supports' else 'ablation'
    if later:
        experiment = 'ablation' if later['experiment'] == 'delay' else 'delay'
    parent_req = job_record(c, chosen['job'])['request']
    if experiment == 'ablation' and not any(k in parent_req['spec']['when'] for k in ('all', 'any')):
        if later:
            return None
        experiment = 'delay'
    context = dict(lessons=lessons, question=next((q for q in questions if q['lane']==chosen['lane']), None),
                   parent_evidence=chosen['evidence'], rationale='test timing sensitivity' if experiment=='delay'
                   else 'isolate the contribution and coverage of one condition')
    return _plan(c, batch, 6 if later else 5, origin, chosen['lane'], chosen['variant'], mode, experiment, chosen['job'],
                 context, chosen['priority'], deadline)


def _next_adaptive(c, batch, origin, scope, deadline, input_id, passed, protocol):
    allow_paper_policy = 'receipt_policy' not in protocol
    if not passed:
        return _next(c, batch, origin, scope, deadline, input_id, allow_paper_policy=allow_paper_policy)
    if c.execute("""SELECT 1 FROM director_proposals p JOIN research_candidate_slots s ON s.id=p.slot
        LEFT JOIN research_jobs j ON j.id=s.job WHERE p.batch=?
        AND (s.state='reserved' OR j.state IN ('queued','running','retry'))""", (batch,)).fetchone():
        return None
    late = c.execute("""SELECT p.ordinal,p.experiment,r.direction FROM director_proposals p
        LEFT JOIN director_receipts r ON r.job=p.slot WHERE p.batch=? AND p.ordinal>=5
        ORDER BY p.ordinal DESC LIMIT 1""", (batch,)).fetchone()
    if late and (late['ordinal'] == 6 or late['direction'] in (None, 'supports')):
        return None
    ordinal = 6 if late else 5
    mode = _mode(c, origin)
    lessons, questions = _context(c, origin, scope)
    diagnostics = research_diagnostics.questions(c, origin, scope, protocol)
    candidates = {}
    options = []
    for row in c.execute("""SELECT p.lane,p.variant,r.job,r.evidence,r.direction,j.request,l.supporting,l.challenging
        FROM director_proposals p JOIN director_receipts r ON r.job=p.slot
        JOIN research_jobs j ON j.id=r.job JOIN research_evidence e ON e.id=r.evidence
        JOIN research_lessons l ON l.origin=e.origin AND l.scope=e.scope AND l.subject=e.subject
        WHERE p.batch=? AND p.ordinal<5 AND j.state='completed' ORDER BY p.ordinal""", (batch,)):
        request = json.loads(row['request'])
        if _unsuccessful(c, origin, scope, input_id, row['lane']) >= 3:
            continue
        related = next((q for q in questions if q['lane'] in (None, row['lane'])), None)
        candidates[row['job']] = (row, related)
        if request.get('discovered_feature'):
            actions = ('feature_competing',)
        else:
            actions = ('competing', 'refinement', 'feature_discovery')
        for action in actions:
            if late and late['experiment'] == action:
                continue
            if action == 'feature_discovery':
                if row['lane'] != 1:
                    continue
            elif action != 'feature_competing' and not adaptive_memory.optimizable(request['spec'], action):
                continue
            if c.execute("""SELECT 1 FROM director_proposals WHERE batch=? AND parent=? AND experiment=?""",
                         (batch, row['job'], action)).fetchone():
                continue
            contrary = row['supporting'] and row['challenging']
            # A head-to-head contrast is useful for contradictions; a failed screen
            # is still a valid parent for a targeted single-change comparison.
            options.append(adaptive_memory.Option(action, row['lane'], row['job'],
                novelty=4 if action == 'feature_competing' else 3 if action == 'feature_discovery' else 1,
                question=adaptive_memory.question_weight(action, related, request['candidate_id'])
                + research_diagnostics.weight(diagnostics, related, row['lane'], action),
                failures=_unsuccessful(c, origin, scope, input_id, row['lane']),
                uncertainty=5 if contrary and action == 'competing'
                else 5 if action == 'feature_competing' and row['direction'] != 'unknown'
                else 3 if action == 'refinement' or row['direction'] != 'unknown' else 1))
    intervention = (_experience_intervention(c, questions)
                    if allow_paper_policy and origin == 'historical' and not late else None)
    if intervention:
        question, experiment, policy = intervention
        lane = question['lane'] if question['lane'] is not None else 4
        if _unsuccessful(c, origin, scope, input_id, lane) < 3:
            options.append(adaptive_memory.Option(experiment, lane, question=4, uncertainty=4))
    choice, factors = adaptive_memory.pick(options, adaptive_memory.meta(c, origin, scope), mode)
    if choice is None:
        return None
    if choice.parent is None:
        question, experiment, policy = intervention
        sources = adaptive_memory.motivation(c, origin, scope, question)
        context = dict(lessons=lessons, question=question, parent_policy=policy,
                       rationale='evaluate the original attributable decision policy',
                       selection=dict(factors, action=experiment, sources=[r['id'] for r in sources]))
        return _plan(c, batch, ordinal, origin, choice.lane, 0, mode, experiment, None,
                     context, factors['score'], deadline)
    row, question = candidates[choice.parent]
    question = research_diagnostics.for_action(diagnostics, question, choice.lane, choice.action)
    sources = adaptive_memory.motivation(c, origin, scope, question)
    context = dict(lessons=lessons, question=question, parent_evidence=row['evidence'],
                   rationale='compare one declared change with a frozen parent on matched events',
                   selection=dict(factors, action=choice.action, parent=choice.parent,
                                  sources=[row['evidence'], *[x['id'] for x in sources]], exam_passed=True))
    return _plan(c, batch, ordinal, origin, choice.lane, row['variant'], mode, choice.action, choice.parent,
                 context, factors['score'], deadline)


def _materialize(path, slot, batch, origin, scope, observation, protocol, deadline, provider):
    with db(path) as c:
        plan = dict(c.execute('SELECT * FROM director_proposals WHERE slot=?', (slot,)).fetchone())
        parent = job_record(c, plan['parent']) if plan['parent'] else None
    extra = {}
    try:
        context = json.loads(plan['context'])
        parent_policy = context.get('parent_policy')
        receipt = 'receipt_policy' in protocol
        if parent_policy:
            guard = parent_policy['guard']
            spec = StrategySpec(dict(feature='flag_' + guard, op='eq', value=True))
            provenance = dict(provider='deterministic', model='frozen-paper-policy', remote_requests=0, cost_usd=0)
            protocol = dict(protocol, parent_policy=parent_policy)
        elif parent:
            spec = StrategySpec.from_dict(parent['request']['spec'])
            provenance = dict(parent['request']['proposal'], reuse_parent=parent['id'])
        elif receipt:
            spec, provenance = research_receipt.proposal(plan['lane'], plan['variant'])
        else:
            spec, provenance = select_proposal(plan['lane'], plan['variant'], provider)
        action = plan['experiment']
        behavior = spec.behavior
        candidate = spec.identity
        if protocol.get('planner') and parent_policy:
            candidate = key('paper-policy', parent_policy)
            behavior = key('paper-policy-behavior', parent_policy)
        minute = protocol.get('minute_comparison') == research_gap.VERSION
        declaration = (research_receipt.endpoint(action, plan['lane']) if receipt else
                       endpoint(action, partitioned='development_window' in protocol, gap_aware=minute))
        hypothesis = (f"In {scope}, test whether {FOCUSES[plan['lane']]} has positive "
                      f"net difference for {declaration['candidate']} versus {declaration['control']}.")
        if action in ('refinement', 'competing'):
            baseline = spec
            offset = plan['variant']
            spec, edit = adaptive_memory.modification(baseline, action, offset)
            extra.update(control_spec=baseline.to_dict(), comparison_id=baseline.identity, modification=edit)
            candidate = spec.identity
            behavior = key('paired-behavior', spec.behavior, baseline.behavior)
            hypothesis = (f"In {scope}, changing {encode(edit['before'])} to {encode(edit['after'])} "
                          "improves matched exploratory net outcomes.")
        if action == 'feature_discovery':
            feature = (research_receipt.discover(plan['variant']) if receipt else
                       adaptive_features.discover(plan['variant'], minute=minute))
            candidate = key('expression-gate', feature['identity'], spec.identity)
            behavior = key('expression-behavior', feature['identity'], spec.behavior)
            extra.update(comparison_id=spec.identity, discovered_feature=feature)
            hypothesis = (f"In {scope}, requiring {feature['description']} to exceed zero "
                          "improves the same exploratory policy without that feature gate.")
        if action == 'feature_competing':
            feature = parent['request']['discovered_feature']
            candidate = key('expression-nonpositive-gate', feature['identity'], spec.identity)
            behavior = key('expression-nonpositive-behavior', feature['identity'], spec.behavior)
            extra.update(comparison_id=parent['request']['candidate_id'], discovered_feature=feature)
            hypothesis = (f"In {scope}, requiring {feature['description']} to be nonpositive improves "
                          "matched exploratory outcomes relative to requiring it to be positive.")
        if parent and parent['request'].get('hypothesis_id'):
            extra['parent_hypothesis'] = parent['request']['hypothesis_id']
        if receipt:
            if not research_receipt.spec_features(spec.to_dict()) <= research_receipt.BASE_FEATURES:
                raise ValueError('proposal requires unavailable receipt-aware features')
            behavior = key('receipt-behavior', declaration['horizon_minutes'], behavior)
        request = dict(registration_id=slot, producer='wp5-director', origin=origin, scope=scope, observation=observation,
                       input_id=protocol['input_id'], candidate_id=candidate, behavior=behavior,
                       lane=plan['lane'], mode=plan['mode'], spec=spec.to_dict(), proposal=provenance,
                       hypothesis=hypothesis, experiment=action, parent_job=plan['parent'], context=context,
                       protocol=dict(protocol, endpoint=declaration), **extra)
        if protocol.get('planner'):
            request.update(planner=adaptive_memory.VERSION, hypothesis_id=adaptive_memory.hypothesis_id(request))
    except (KeyError, ValueError, TypeError, OverflowError, ImportError):
        with db(path, True) as c:
            close_candidate(c, slot, 'invalid')
        return
    with db(path, True) as c:
        slot_state = c.execute('SELECT state FROM research_candidate_slots WHERE id=?', (slot,)).fetchone()
        if slot_state is None or slot_state['state'] != 'reserved':
            return
        duplicate = c.execute("""SELECT slot FROM director_proposals
            WHERE batch=? AND experiment=? AND behavior=?""", (batch, plan['experiment'], behavior)).fetchone()
        c.execute('UPDATE director_proposals SET candidate=?,provenance=? WHERE slot=?',
                  (candidate, encode(dict(provenance, duplicate_of=duplicate[0] if duplicate else None)), slot))
        if duplicate or (protocol.get('planner') and seen_revision(c, request)):
            close_candidate(c, slot, 'duplicate')
            return
        c.execute('UPDATE director_proposals SET behavior=? WHERE slot=?', (behavior, slot))
        if register_job(c, slot, request, lane=plan['lane'], batch=batch, priority=plan['priority'],
                        deadline=deadline, slot_id=slot):
            append(c, 'exploratory_registration', slot, request)
            if protocol.get('planner'):
                adaptive_memory.register(c, request)
                append(c, adaptive_memory.PLAN, slot, {
                    'origin': origin, 'scope': scope, 'batch': batch, 'job': slot,
                    'action': request['experiment'], 'hypothesis_id': request['hypothesis_id'],
                    'selection': context.get('selection', {}), 'mode': request['mode'],
                })


def direct(path, settings, train, routing, *, origin='historical', provider=None, admission=None, adaptive=False,
           gap_aware=False, receipt_aware=False):
    """Run a seven-slot maximum batch on the inherited development split; replay is idempotent."""
    if (origin not in ('synthetic', 'historical') or ((gap_aware or receipt_aware) and origin != 'historical')
            or (receipt_aware and (gap_aware or not adaptive))):
        raise ValueError('invalid development origin')
    with db(path, True) as c:
        install(c)
        exam = adaptive_exam.periodic(c, implementation()) if adaptive else None
    recover_jobs(path)
    with db(path, True) as c:
        _receive(c)
    study = None
    if receipt_aware:
        symbols = sorted(set(settings.universe.equities) - {'SPY', 'QQQ'})
        study = research_receipt.prepare(path, train, symbols)
        scope, facts = study.scope, study.facts
    else:
        panel, routes, scope, facts = _window(path, train, routing, settings, origin, gap_aware=gap_aware)
    input_id = key('development-input', origin, facts)
    protocol = dict(input_id=input_id, implementation=implementation(), symbols=facts['symbols'],
                    risk=asdict(settings.risk), feature_version=NUMERIC_VERSION, probes=PROBE_VERSION,
                    start=facts.get('first'), end=facts.get('last'), evidence_class='exploratory',
                    sample='training split only', market_observation=facts)
    if 'development_window' in facts:
        protocol['development_window'] = facts['development_window']
    if gap_aware:
        protocol.update(minute_comparison=research_gap.VERSION, sample='paired minute development targets')
    if receipt_aware:
        protocol.update(receipt_policy=research_receipt.policy(), sample='paired receipt-aware development targets',
                        feature_version=research_receipt.FEATURE_VERSION)
    coverage = (dict(horizons=facts.get('horizons', {}), decision_timestamps=facts.get('decision_timestamps', 0),
                     recovered_late_decisions=facts.get('recovered_late_decisions', 0)) if receipt_aware else {})
    if adaptive:
        protocol['planner'] = adaptive_memory.VERSION
    batch = key('director-batch', origin, scope, protocol)
    with db(path, True) as c:
        observation = remember(c, origin=origin, scope=scope, subject='market conditions',
                               source_id=input_id, kind='observation', direction='unknown', facts=facts,
                               retest='Refresh completed, source-identified observations and anchor history.')
        if scope == 'unknown':
            qid = record_question(c, origin, scope, 'market conditions', 'knowledge_gap',
                                  'Acquire enough original receipts and complete target windows before screening.'
                                  if receipt_aware else 'Acquire usable equities and a ready SPY regime before screening.')
            return dict(state='waiting', reason=facts['reason'], question=qid, observation=observation, **coverage)
    if admission and not admission.eligible():
        return dict(state='waiting', reason='available_memory', observation=observation)
    # Persisted batches can resume reserved proposals after worker interruption.
    with db(path) as c:
        existing = c.execute('SELECT 1 FROM director_batches WHERE id=?', (batch,)).fetchone()
    if adaptive:
        report = dict(ok=exam['ok'], adaptive=exam)
    else:
        # The legacy fixed examination runs once per batch outside a write transaction.
        report = None if existing else run_exam()
    with db(path, True) as c:
        existing = c.execute('SELECT deadline FROM director_batches WHERE id=?', (batch,)).fetchone()
        if existing:
            deadline = existing[0]
            slots = [row[0] for row in c.execute('''SELECT p.slot FROM director_proposals p
                JOIN research_candidate_slots s ON s.id=p.slot
                WHERE p.batch=? AND s.state='reserved' AND s.job IS NULL ORDER BY p.ordinal''', (batch,))]
        else:
            deadline = time.time() + BATCH_SECONDS
            slots = _initial(c, batch, origin, scope, observation, report, deadline, input_id,
                             protocol if adaptive else None)
    for slot in slots:
        _materialize(path, slot, batch, origin, scope, observation, protocol, deadline, provider)
    features = None
    def evaluate(request):
        nonlocal features
        with db(path) as c:
            registered = needed(c, 'exploratory_registration', request['registration_id'])
            window = registered['protocol'].get('development_window')
            if window is not None:
                days = [pd.Timestamp(window[k]).tz_convert('America/New_York').date()
                        for k in ('first', 'last')]
                if window['protected'] != protected_equity_sessions(c, *days):
                    raise ExperimentIntegrityError('protected development partitions changed')
        if registered != request or request['input_id'] != input_id:
            raise ExperimentIntegrityError('frozen input mismatch')
        def seen_signal(signature):
            with db(path) as c:
                return c.execute("""SELECT 1 FROM research_jobs WHERE state='completed'
                    AND id<>? AND json_extract(request,'$.input_id')=?
                    AND json_extract(request,'$.scope')=?
                    AND json_extract(request,'$.origin')=?
                    AND json_extract(request,'$.protocol.endpoint')=?
                    AND json_extract(request,'$.protocol.risk')=?
                    AND json_extract(result,'$.decision_signature')=?
                    AND json_extract(result,'$.reason')!='duplicate_decisions' LIMIT 1""",
                    (request['registration_id'], input_id, scope, request['origin'],
                     encode(request['protocol']['endpoint']), encode(request['protocol']['risk']),
                     signature)).fetchone() is not None

        if study is not None:
            return research_receipt.evaluate(request, study, settings, seen_signal)
        if features is None:
            features = research_features(panel)
        expression = adaptive_features.values(request['discovered_feature'], panel, origin) \
            if 'discovered_feature' in request else None
        kwargs = dict(expression_values=expression, seen_signal=seen_signal) if adaptive else {}
        return evaluate_experiment(request, panel, features, routes, settings, **kwargs)

    for _ in range(17):  # Seven jobs with one transient retry each, plus final receipt drain.
        if admission and not admission.eligible():
            break
        job = run_next(path, evaluate, batch=batch)
        with db(path, True) as c:
            _receive(c)
            follow = None
            if job is None:
                follow = (_next_adaptive(c, batch, origin, scope, deadline, input_id, report['adaptive']['ok'], protocol)
                          if adaptive else _next(c, batch, origin, scope, deadline, input_id))
        if follow:
            _materialize(path, follow, batch, origin, scope, observation, protocol, deadline, provider)
        elif job is None:
            break
    with db(path) as c:
        states = dict(c.execute('SELECT state,count(*) FROM research_jobs WHERE batch=? GROUP BY state', (batch,)))
        count = c.execute('SELECT count(*) FROM director_receipts WHERE batch=?', (batch,)).fetchone()[0]
        next_q = open_questions(c, origin, scope, 1)
    return dict(batch=batch, observation=observation, jobs=states, lessons=count,
                state='development', next_question=next_q[0]['id'] if next_q else None, **coverage)
