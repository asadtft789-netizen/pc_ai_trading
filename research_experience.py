"""Translate operational ledger facts into attributable research observations."""
import json
import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from experiment_store import append, read
from paper_store import db, get, key, now
from research_memory import install_memory, record_question, remember


def _install(c):
    install_memory(c)
    c.execute("""CREATE TABLE IF NOT EXISTS experience_receipts (
        origin TEXT NOT NULL, kind TEXT NOT NULL, source_key TEXT NOT NULL,
        observation_id TEXT NOT NULL REFERENCES research_evidence(id),
        PRIMARY KEY(origin,kind,source_key))""")


def _receipt(c, origin, kind, source, observation):
    c.execute("""INSERT INTO experience_receipts(origin,kind,source_key,observation_id)
                 VALUES(?,?,?,?)""", (origin, kind, source, observation))


def _rows(c, sql, params):
    return [dict(row) for row in c.execute(sql, params)]


def _money(value):
    """Read decimal ledger text without passing financial evidence through binary floats."""
    amount = Decimal(str(value))
    if not amount.is_finite():
        raise ValueError('nonfinite monetary evidence')
    return amount


def _rule_id(raw):
    try:
        rules = json.loads(raw or '[]')
    except (TypeError, ValueError):
        return None
    if isinstance(rules, list) and len(rules) > 1 and isinstance(rules[1], str):
        return rules[1]
    return None


def _flags(raw):
    try:
        value = json.loads(raw or 'null')
    except (TypeError, ValueError):
        return None
    if isinstance(value, dict) and value and all(type(v) is bool for v in value.values()):
        return value
    return None


def _path_evidence(c, symbol, buys, exits):
    """Only complete bars wholly inside a single-basis holding period qualify."""
    if len(buys) != 1 or not exits:
        return None
    start, end = buys[0]['at'], exits[-1]['at']
    bars = _rows(c, """SELECT interval_start,interval_end,content_hash,h,l FROM usable_bars
                 WHERE symbol=? AND t>=? AND t<=? AND content_hash IS NOT NULL
                 AND julianday(interval_start)>=julianday(?) AND julianday(interval_end)<=julianday(?)
                 AND julianday(interval_end)>julianday(interval_start)
                 ORDER BY t LIMIT 49""", (symbol, start[:10], end[:10] + 'Z', start, end))
    begin = datetime.fromisoformat(start)
    finish = datetime.fromisoformat(end)
    # SQLite Julian-day arithmetic rounds sub-millisecond broker timestamps.
    bars = [b for b in bars if begin <= datetime.fromisoformat(b['interval_start'])
            < datetime.fromisoformat(b['interval_end']) <= finish]
    if not bars or len(bars) > 48:
        return None
    price = _money(buys[0]['price'])
    complete = begin == datetime.fromisoformat(bars[0]['interval_start'])
    for prev, following in zip(bars, bars[1:]):
        complete &= datetime.fromisoformat(prev['interval_end']) == datetime.fromisoformat(following['interval_start'])
    complete &= finish == datetime.fromisoformat(bars[-1]['interval_end'])
    return {'basis_per_share': str(price), 'coverage': 'full' if complete else 'partial',
            'observed_favorable_per_share': str(max(Decimal(0), max(_money(b['h']) for b in bars) - price)),
            'observed_adverse_per_share': str(max(Decimal(0), price - min(_money(b['l']) for b in bars))),
            'bar_hashes': [b['content_hash'] for b in bars]}


def _learn_episode(c, origin, cutoff):
    row = c.execute("""SELECT l.id,l.symbol,l.strategy FROM lots l
        WHERE CAST(l.qty AS REAL)=0 AND EXISTS(SELECT 1 FROM outcomes o WHERE o.lot=l.id)
          AND (SELECT max(julianday(o.at)) FROM outcomes o WHERE o.lot=l.id) <= julianday(?)
          AND NOT EXISTS(SELECT 1 FROM experience_receipts r WHERE r.origin=? AND r.kind='episode'
                         AND r.source_key=l.id)
        ORDER BY l.opened,l.id LIMIT 1""", (cutoff, origin)).fetchone()
    if row is None:
        return False
    lot, symbol, owner = row
    fills = _rows(c, """SELECT f.id,f.intent,f.qty,f.price,f.at,i.side,i.strategy AS intent_strategy,
                        i.broker AS broker_order,i.state FROM fills f JOIN intents i ON i.id=f.intent
                        WHERE i.lot=? AND i.symbol=? ORDER BY f.at,f.id""", (lot, symbol))
    outcomes = _rows(c, """SELECT id,qty,entry,exit,gross,at FROM outcomes
                        WHERE lot=? AND symbol=? AND strategy=? ORDER BY at,id""", (lot, symbol, owner))
    buys = [f for f in fills if f['side'] == 'buy' and f['intent_strategy'] == owner]
    exits = [f for f in fills if f['side'] == 'sell']
    # Partial exits stay with the original owner, even when a later exit intent used a new strategy.
    matched = (bool(buys and outcomes) and {o['id'] for o in outcomes} == {f['id'] for f in exits}
               and all(f['intent_strategy'] == owner for f in fills if f['side'] == 'buy')
               and sum(Decimal(f['qty']) for f in buys) == sum(Decimal(f['qty']) for f in exits))
    gross = sum((_money(row['gross']) for row in outcomes), Decimal(0)) if matched else None
    snapshot = c.execute("""SELECT d.t,d.target,d.atr,s.regime,s.feature_version,s.readiness_mask,
            s.history_ready,s.flags,s.rsi,s.content_hash FROM decisions d JOIN decision_snapshots s
            ON d.symbol=s.symbol AND d.t=s.t AND d.strategy=s.strategy
            WHERE s.lot=? AND s.symbol=? AND s.strategy=? AND d.target=1""", (lot, symbol, owner)).fetchone()
    entry = dict(snapshot) if snapshot and buys and datetime.fromisoformat(snapshot['t']) <= datetime.fromisoformat(buys[0]['at']) else None
    if entry and entry['flags']:
        entry['flags'] = _flags(entry['flags'])
    scope = (entry or {}).get('regime') or 'unknown'
    subject = 'gross_episode/' + owner
    kind, direction = 'observation', 'unknown'
    if gross is not None and gross != 0:
        kind, direction = ('win', 'supports') if gross > 0 else ('loss', 'challenges')
    retest = 'Compare independent owned episodes and flat decisions in this regime with costs and an entry-rule ablation.'
    uncertainty = 'One episode. Fees, exit trigger and causal attribution are unknown.'
    facts = {'lot': lot, 'strategy': owner, 'symbol': symbol, 'entry_decision': entry,
             'fills': fills, 'outcomes': outcomes, 'matched_fills': matched,
             'gross_usd': str(gross) if gross is not None else None,
             'fees_usd': None, 'net_usd': None, 'exit_reason': None,
             'holding_path': _path_evidence(c, symbol, buys, exits) if matched else None}
    if not matched or not entry:
        record_question(c, origin, scope, subject, 'entry_attribution',
                        'Recover the original fill chain and decision-time snapshot from independent records.')
    if kind == 'loss':
        record_question(c, origin, scope, subject, 'failure_investigation',
                        'Compare wins and losses under a one-interval entry delay and estimate cost sensitivity.', 4)
        # Conditions below define competing investigations. None identifies the cause of this exit.
        flags = entry.get('flags') if entry else None
        if flags and (flags.get('trend') is False or flags.get('momentum') is False):
            record_question(c, origin, scope, subject, 'entry_signal_association',
                            'Compare the trend and momentum conditions on matched winning and losing episodes.', 0)
        if flags and flags.get('volume') is False:
            record_question(c, origin, scope, subject, 'volume_association',
                            'Ablate volume confirmation at the original decision time, stratifying by regime.', 1)
        if flags and flags.get('quiet') is False:
            record_question(c, origin, scope, subject, 'volatility_association',
                            'Compare matched entry-volatility strata across wins, losses and flat decisions.', 3)
    observation = remember(c, origin=origin, scope=scope, subject=subject, source_id='closed_lot/' + lot,
                           kind=kind, direction=direction, facts=facts, uncertainty=uncertainty, retest=retest)
    _receipt(c, origin, 'episode', lot, observation)
    # Preserve the existing dashboard projection. Older, unattributed text stays outside structured evidence.
    strategy = c.execute('SELECT rule_ids FROM strategies WHERE id=?', (owner,)).fetchone()
    if strategy and origin == 'paper':
        rule_id = _rule_id(strategy['rule_ids'])
        summary = f'Observed {origin} lot {lot}, gross USD {gross}. {uncertainty} {retest} Evidence {observation}.'
        c.execute("""INSERT OR IGNORE INTO lessons(id,lot,rule_id,lesson,created_at)
                     VALUES(?,?,?,?,?)""", (key('lesson', lot), lot, rule_id, summary, now()))
    return True


def _learn_decision(c, origin, cutoff):
    r = c.execute("""SELECT d.symbol,d.t,d.strategy,d.target,d.regime,s.content_hash,
                     s.feature_version,s.history_ready,s.readiness_mask,s.flags
                     FROM decisions d LEFT JOIN decision_snapshots s
                     ON s.symbol=d.symbol AND s.t=d.t AND s.strategy=d.strategy
                     WHERE (d.target=0 OR d.target IS NULL) AND julianday(d.t)<=julianday(?) AND NOT EXISTS(
                       SELECT 1 FROM experience_receipts x WHERE x.origin=? AND x.kind='decision'
                       AND x.source_key=json_array(d.symbol,d.t))
                     ORDER BY d.t,d.symbol LIMIT 1""", (cutoff, origin)).fetchone()
    if r is None:
        return False
    flat = r['target'] == 0
    facts = dict(r)
    if facts['flags']:
        facts['flags'] = _flags(facts['flags'])
    scope = r['regime'] or 'unknown'
    subject = 'decision/' + (r['strategy'] or 'no_strategy')
    source = c.execute('SELECT json_array(?,?)', (r['symbol'], r['t'])).fetchone()[0]
    facts['decision_id'] = source
    reason = 'abstention_counterfactual' if flat else 'decision_unavailable'
    retest = ('Replay the same subsequent eligible observations with and without the guard and include trading costs.'
              if flat else 'Revisit after recovering the strategy, original receipt and ready decision-time inputs.')
    observation = remember(c, origin=origin, scope=scope, subject=subject,
                           source_id='decision/' + source, kind='abstention' if flat else 'observation',
                           direction='unknown', facts=facts, retest=retest,
                           uncertainty='No realized opportunity outcome or counterfactual fill is known.')
    record_question(c, origin, scope, subject, reason, retest, 3 if flat else None)
    _receipt(c, origin, 'decision', source, observation)
    return True


def _learn_batch(c, origin, cutoff):
    batch = c.execute("""SELECT consumer,cut,results FROM development_batches b WHERE julianday(b.cut)<=julianday(?) AND NOT EXISTS(
                     SELECT 1 FROM experience_receipts r WHERE r.origin=? AND r.kind='batch'
                     AND r.source_key=json_array(b.consumer,b.cut))
                     ORDER BY cut,consumer LIMIT 1""", (cutoff, origin)).fetchone()
    if batch is None:
        return False
    scope, cut, raw = batch
    source = c.execute('SELECT json_array(?,?)', (scope, cut)).fetchone()[0]
    records = json.loads(raw)
    obs = remember(c, origin=origin, scope=scope, subject='development_batch', source_id='batch/' + source,
                   kind='observation', direction='unknown', facts={'cut': cut, 'lane_records': len(records)},
                   retest='Use a different development sample after checking feature readiness and costs.',
                   uncertainty='Historical selection and shared samples limit generalization.')
    for result in records:
        if not isinstance(result, dict) or result.get('status') != 'rejected':
            continue
        lane = result.get('candidate')
        if (type(lane) is not int or not 0 <= lane < 5
                or any(type(result.get(k)) not in (int, float) or not math.isfinite(result[k])
                       for k in ('pnl', 'trades', 'drawdown'))):
            record_question(c, origin, scope, source, 'missing_lane_measurement',
                            'Recover the frozen lane identity and validated numerical result.')
            continue
        remember(c, origin=origin, scope=scope, subject='proposal_lane/' + str(lane),
                 source_id=key('screen', scope, cut, lane), kind='rejection', direction='challenges',
                 facts={'cut': cut, 'consumer': scope, 'candidate': lane, 'pnl': result['pnl'],
                        'trades': result['trades'], 'drawdown': result['drawdown']},
                 lane=lane, evidence_set=key('batch', scope, cut),
                 uncertainty='Legacy screen identifies batch and lane. Candidate and changed feature attribution may be missing.',
                 retest='Freeze the specification, vary one parameter and replay the same development observations against the control.')
    _receipt(c, origin, 'batch', source, obs)
    return True


def _learn_rejection(c, origin, cutoff):
    row = c.execute("""SELECT s.id,s.regime,t.cut,t.phase,t.metrics FROM strategies s JOIN trials t
                  ON t.strategy=s.id WHERE s.status='rejected' AND t.phase='development_validation' AND julianday(t.cut)<=julianday(?)
                  AND NOT EXISTS(SELECT 1 FROM experience_receipts r WHERE r.origin=?
                  AND r.kind='validation' AND r.source_key=json_array(t.strategy,t.cut,t.phase))
                  ORDER BY t.cut,s.id LIMIT 1""", (cutoff, origin)).fetchone()
    if row is None:
        return False
    scope = row['regime'] or 'unknown'
    source = c.execute('SELECT json_array(?,?,?)', (row['id'], row['cut'], row['phase'])).fetchone()[0]
    subject = 'development_validation/' + row['id']
    metrics = json.loads(row['metrics'])
    obs = remember(c, origin=origin, scope=scope, subject=subject, source_id='validation/' + source,
                   kind='rejection', direction='challenges',
                   facts={'candidate': row['id'], 'cut': row['cut'], 'phase': row['phase'],
                          'metrics': {k: metrics[k] for k in ('pnl','total_trades','max_drawdown') if k in metrics}},
                   retest='Challenge the result with feature ablation and cost stresses on independent development data.',
                   uncertainty='Selected after historical screening. This result describes the tested window only.')
    _receipt(c, origin, 'validation', source, obs)
    return True


def _monitor_drift(c, origin, as_of):
    """Compare gross means by closed episode, with the exit defining its window."""
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    end = epoch + timedelta(days=((as_of - epoch).days // 28) * 28)
    mid = end - timedelta(days=14)
    start = end - timedelta(days=28)
    # Group all partial exits before assigning a closed lot to a period.
    rows = c.execute("""WITH closed_lots AS (
              SELECT l.strategy,l.id AS lot,l.symbol,max(o.at) AS closed
              FROM lots l JOIN outcomes o ON o.lot=l.id AND o.symbol IS l.symbol AND o.strategy=l.strategy
              JOIN strategies s ON s.id=l.strategy WHERE CAST(l.qty AS REAL)=0 AND s.status IN ('champion','retired')
              GROUP BY l.strategy,l.id HAVING julianday(max(o.at))>=julianday(?)
              AND julianday(max(o.at))<julianday(?))
              SELECT l.strategy,l.lot,l.closed,o.gross FROM closed_lots l JOIN outcomes o
                ON o.lot=l.lot AND o.symbol IS l.symbol AND o.strategy=l.strategy
              ORDER BY l.strategy,l.lot,o.at,o.id""", (start.isoformat(), end.isoformat()))
    # SUM on SQLite TEXT coerces exact ledger amounts to binary REAL. Keep each
    # partial exit in Decimal and assign its complete lot to the final exit window.
    episodes = {}
    for r in rows:
        identity = (r['strategy'], r['lot'], r['closed'])
        episodes[identity] = episodes.get(identity, Decimal(0)) + _money(r['gross'])
    cohorts = {}
    for (strategy, lot, closed), gross in episodes.items():
        old, recent = cohorts.setdefault(strategy, ([], []))
        (old if datetime.fromisoformat(closed) < mid else recent).append((lot, gross))
    detected = 0
    for strategy, (old, recent) in cohorts.items():
        earlier = sum((g for _, g in old), Decimal(0)) / len(old) if old else None
        later = sum((g for _, g in recent), Decimal(0)) / len(recent) if recent else None
        status = 'inconclusive'
        if min(len(old), len(recent)) >= 20:
            status = 'investigate' if earlier > 0 and later <= Decimal('0.8') * earlier else 'observed'
        source = key('gross-drift-v1', strategy, end.isoformat())
        if origin == 'paper':
            if read(c, 'drift_review', source) is None:
                append(c, 'drift_review', source, dict(origin='broker_paper_gross', strategy=strategy,
                       start=start.isoformat(), end=end.isoformat(), counts=[len(old), len(recent)],
                       gross_means=[str(x) if x is not None else None for x in (earlier, later)], status=status))
            elif read(c, 'drift_review', source)['status'] != status:
                continue
        if status != 'investigate' or c.execute(
                "SELECT 1 FROM experience_receipts WHERE origin=? AND kind='drift' AND source_key=?",
                (origin, source)).fetchone():
            continue
        row = c.execute('SELECT regime FROM strategies WHERE id=?', (strategy,)).fetchone()
        scope = row['regime'] or 'unknown'
        subject = 'gross_expectancy/' + strategy
        retest = 'Compare independent complete windows with fees, regime mix and exposure held constant.'
        obs = remember(c, origin=origin, scope=scope, subject=subject, source_id=source, kind='degradation',
                       direction='challenges', retest=retest, uncertainty='Overlapping windows, shifting exposure and missing fees limit attribution.',
                       facts={'strategy': strategy, 'first_start': start.isoformat(), 'second_start': mid.isoformat(),
                              'end': end.isoformat(), 'counts': [len(old), len(recent)],
                              'earlier_lots': [(lot, str(gross)) for lot, gross in old],
                              'recent_lots': [(lot, str(gross)) for lot, gross in recent],
                              'earlier_mean_gross_usd': str(earlier), 'recent_mean_gross_usd': str(later)})
        record_question(c, origin, scope, subject, 'regime_shift', retest, 3)
        _receipt(c, origin, 'drift', source, obs)
        if origin == 'paper':
            c.execute("""INSERT OR IGNORE INTO reflections(id,subject,message,at) VALUES(?,?,?,?)""",
                      (source, strategy, 'Mean realized gross declined across two fixed 14-day windows. See ' + obs, now()))
        detected += 1
    return detected


def sync_experience(path, *, origin=None, limit=16, as_of=None):
    """Consume bounded independent batches. A synthetic run labels every record explicitly."""
    if origin not in (None, 'synthetic') or type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError('invalid experience origin or batch limit')
    end = as_of or datetime.now(timezone.utc)
    if end.tzinfo is None:
        raise ValueError('as_of requires an offset')
    counts = {}
    with db(path, True) as c:
        _install(c)
        private_research = origin is None and get(c, 'state_role') == 'research'
        for name, consume, domain in (('episodes', _learn_episode, 'paper'), ('decisions', _learn_decision, 'paper'),
                                      ('batches', _learn_batch, 'historical'), ('validations', _learn_rejection, 'historical')):
            counts[name] = 0
            # Private paper outcomes come only from the verified supervisor channel.
            if private_research and name == 'episodes':
                continue
            if private_research and name == 'decisions':
                domain = 'historical'
            for _ in range(limit):
                if not consume(c, origin or domain, end.isoformat()):
                    break
                counts[name] += 1
        counts['degradation'] = 0 if private_research else _monitor_drift(c, origin or 'paper', end)
    return counts
