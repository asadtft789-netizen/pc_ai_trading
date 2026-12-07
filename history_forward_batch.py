"""Bounded, chronological discovery on authorized forward observations."""
from collections import Counter, defaultdict
from itertools import combinations, product
from math import sqrt

from history_archive_campaign import NAMES
from history_discovery import MAX_HYPOTHESES
from history_discovery_inputs import FEATURES, MECHANISMS, parse
import history_discovery_search as search
import history_forecast as statistics
from history_features import DAY, np
from history_inputs import SYMBOLS, digest, encode
from history_quality import BPS, SCENARIOS, amount, render
import history_owner_risk as risk

VERSION = 'forward-batch-v2'
DAILY_NEW = 100
NEW_PER_TICK = 32
SHADOW_PER_TICK = 24
TRAINING_ROWS = 504


def _row_panel(rows):
    return search.Panel(np.asarray([row[0] for row in rows]), tuple(row[1] for row in rows),
                        np.asarray([row[2] for row in rows], dtype=float),
                        np.asarray([parse(row[3]) for row in rows], dtype=float).reshape(-1, len(FEATURES)))


def _one_per_clock(data, mask):
    selected = np.flatnonzero(mask)
    if not len(selected):
        return selected
    _, first = np.unique(data.clocks[selected], return_index=True)
    return selected[first]


def _historical(c, manifest, cutoff):
    rows = c.execute('''SELECT r.id,r.terms,coalesce(recent.score,0) FROM hypotheses r
        LEFT JOIN (SELECT j.key AS id,sum(x.increment)/(count(*)+24.0) AS score
            FROM (SELECT f.entry,o.body,.499*(o.gross-peer.gross) AS increment
                  FROM outcomes o JOIN forecasts f USING(entry) JOIN cohorts h ON h.id=f.cohort
                  JOIN outcomes peer ON peer.entry=o.entry AND peer.symbol<>o.symbol
                  WHERE max(o.observed,peer.observed)<=? AND o.gross IS NOT NULL AND peer.gross IS NOT NULL AND
                  json_extract(h.body,'$.document.manifest.source')=? AND json_extract(h.body,'$.document.manifest.origin')=?
                  ORDER BY f.entry DESC,o.symbol LIMIT ?) x, json_each(x.body,'$.candidate_results') j
            WHERE json_extract(j.value,'$.stress_net_bps') IS NOT NULL GROUP BY j.key
            HAVING count(DISTINCT x.entry)>=4 AND sum(CAST(json_extract(j.value,'$.stress_net_bps') AS REAL))>0) recent
        ON recent.id=r.id ORDER BY r.slot''', (cutoff, manifest['source'], manifest['origin'], TRAINING_ROWS)).fetchall()
    return [(key, tuple(map(tuple, parse(raw))), score) for key, raw, score in rows]


def _proposals(seen, leaders, capacity):
    # First explore all bar mechanisms. Once there are measured leaders, give
    # them the first 70% of slots and interleave the independent search space.
    roots = [(name, side, rank) for name in NAMES for side, rank in (('high', 60), ('low', 40))]
    selected = []

    def add(terms, reason, parent=None, limit=capacity):
        key = tuple(sorted(terms))
        if len(selected) < limit and key not in seen:
            seen.add(key)
            selected.append((key, reason, parent))

    for root in roots:
        add((root,), 'broad_mechanism')
    preferred = max(len(selected), capacity * 7 // 10)
    for key, terms, _ in leaders[:8]:
        if len(selected) >= preferred:
            break
        for index, (feature, side, pivot) in enumerate(terms):
            for rank in sorted(search.Q, key=lambda q: abs(q - pivot)):
                add((*terms[:index], (feature, side, rank), *terms[index+1:]), 'refine_measured_mechanism', key, preferred)
        if len(terms) < 3:
            mechanisms = {MECHANISMS[t[0]] for t in terms}
            for element in roots:
                if MECHANISMS[element[0]] not in mechanisms:
                    add((*terms, element), 'test_competing_mechanism', key, preferred)
    universe = tuple(product(NAMES, ('high', 'low'), search.Q))
    for term in universe:
        add((term,), 'alternative_mechanism')
    if len(selected) < capacity:
        for left, right in combinations(universe, 2):
            if MECHANISMS[left[0]] != MECHANISMS[right[0]]:
                add((left, right), 'alternative_interaction')
            if len(selected) >= capacity:
                break
    return selected


def _comparison(data):
    by_clock = defaultdict(list)
    for clock, gross in zip(data.clocks, data.actual, strict=True):
        if np.isfinite(gross):
            by_clock[int(clock)].append(float(gross))
    return np.asarray([np.mean(by_clock[int(clock)]) if len(by_clock[int(clock)]) == len(SYMBOLS) else np.nan
                       for clock in data.clocks])


def _screen(terms, fit, check, cutoff, matched, split):
    left_mask, right_mask = search.select(terms, fit, cutoff), search.select(terms, check, cutoff)
    behavior = digest([np.packbits(left_mask).tobytes().hex(), np.packbits(right_mask).tobytes().hex()])
    fit_rows = _one_per_clock(fit, left_mask)
    check_rows = _one_per_clock(check, right_mask)
    realized = check.actual[check_rows]
    peer = matched[check_rows]
    clocks = check.clocks[check_rows]
    paired = np.isfinite(realized) & np.isfinite(peer)
    early, late = paired & (clocks < split), paired & (clocks >= split)
    support = min(int(early.sum()), int(late.sum()))
    result = dict(status='sparse', fit=int(np.isfinite(fit.actual[fit_rows]).sum()),
                  earlier=int(early.sum()), later=int(late.sum()), unpaired=int((~paired).sum()), behavior=behavior)
    if result['fit'] < search.MIN_SCREEN or support < search.MIN_SCREEN // 2:
        return result
    gross = statistics.net(realized, 40)
    margins = [float(gross[index].mean()) for index in (early, late)]
    increments = [float((gross-statistics.net(peer, 40))[index].mean()) for index in (early, late)]
    result.update(net40_bps=margins, matched_increment_bps=increments)
    if min(margins) <= 0:
        result['status'] = 'cost_erosion' if max(margins) <= 0 else 'unstable'
    elif min(increments) <= 0:
        result['status'] = 'no_increment_over_market'
    else:
        result.update(status='screen_pass', score=min(*margins, *increments) * support / (support + 32))
    return result


def calculate(c, manifest, entry, current, now, cutoff_clock, rows, positions):
    rows = sorted(rows, key=lambda row: (row[0], row[1]))
    clocks = sorted({row[0] for row in rows})
    history = _historical(c, manifest, cutoff_clock)
    day = now // DAY * DAY
    spent, = c.execute('''SELECT coalesce(sum(coalesce(json_array_length(body,'$.screens'),0)),0)
                           FROM forecasts WHERE submitted>=? AND submitted<?''', (day, day+DAY)).fetchone()
    common = dict(batch=VERSION, training_rows=len(rows), training_clocks=len(clocks), features=current,
                  screens=[], candidates={}, verdict='exploratory_only', validation='requires_separate_independent_study',
                  dependence_group=digest([manifest['source'], manifest['origin'], entry]), processing_day=day, daily_new_before=spent)
    # One fit clock, twelve earlier check clocks and twelve later check clocks
    # cannot be manufactured by sharing one market cycle across many strategies.
    if len(clocks) < search.MIN_SCREEN * 2:
        common['screen_state'] = 'insufficient_prior_market_clocks'
        return [], common
    middle, later = clocks[len(clocks)//2], clocks[3*len(clocks)//4]
    fit = _row_panel([r for r in rows if r[0] < middle])
    check = _row_panel([r for r in rows if r[0] >= middle])
    matched, cutoff = _comparison(check), search.thresholds(fit)
    champions = sorted((r for r in history if r[2] > 0), key=lambda r: (-r[2], r[0]))
    available = min(NEW_PER_TICK, DAILY_NEW-spent, MAX_HYPOTHESES-len(history))
    common['screen_state'] = ('lifetime_budget_exhausted' if len(history) >= MAX_HYPOTHESES
                              else 'daily_budget_exhausted' if available <= 0 else 'screened')
    seen = {terms for _, terms, _ in history}
    proposed = _proposals(seen, champions, available) if available > 0 else []
    new = []
    screened, fingerprints = [], set()

    def inspect(key, terms):
        screen = _screen(terms, fit, check, cutoff, matched, later)
        if screen['behavior'] in fingerprints:
            screen['status'] = 'behavioral_duplicate'
        fingerprints.add(screen['behavior'])
        return screen

    # Compare new ideas against up to eight existing measured leaders, then
    # refresh recent ideas; there is no independent assessment in this loop.
    for key, terms, prior in (champions[:8] + list(reversed(history[-16:]))):
        if any(row[0] == key for row in screened):
            continue
        screen = inspect(key, terms)
        screened.append((key, terms, screen, prior))
    for terms, reason, parent in proposed:
        key = digest([VERSION, terms])
        screen = inspect(key, terms)
        common['screens'].append(dict(id=key, reason=reason, parent=parent, **screen))
        new.append((key, len(history)+len(new)+1, encode(terms), reason))
        screened.append((key, terms, screen, 0))
    shortlisted = sorted((r for r in screened if r[2]['status'] == 'screen_pass'),
                         key=lambda row: (-row[2]['score'], -row[3], row[0]))[:SHADOW_PER_TICK]
    future = search.Panel(np.full(len(SYMBOLS), now), SYMBOLS, np.full(len(SYMBOLS), np.nan),
                          np.asarray([current[symbol] for symbol in SYMBOLS], dtype=float))
    # Fit forecasts using all known labels only after the chronological screen.
    live = _row_panel(rows)
    live_cutoff = search.thresholds(live)
    requests = {}
    for key, terms, screen, prior in shortlisted:
        trained = search.select(terms, live, live_cutoff)
        trained_rows = _one_per_clock(live, trained)
        if int(np.isfinite(live.actual[trained_rows]).sum()) < search.MIN_SCREEN:
            continue
        one = np.zeros(len(live.clocks), dtype=bool)
        one[trained_rows] = True
        estimate, p20, p40 = search._fit_signal(live, one)
        active = search.select(terms, future, live_cutoff)
        forecasts = {symbol: dict(gross_bps=estimate if active[i] else 0., condition=bool(active[i]),
                                  probability_20=p20 if active[i] else None, probability_40=p40 if active[i] else None)
                     for i, symbol in enumerate(SYMBOLS)}
        shadow = next((symbol for i, symbol in enumerate(SYMBOLS) if active[i]), None)
        if p40 < .60 or statistics.net(estimate, 40) <= 0:
            shadow = None
        common['candidates'][key] = dict(terms=terms, screen=screen, predictions=forecasts,
                                         shadow_symbol=shadow, simulation=None)
        if shadow:
            requests[key] = shadow
    for key, position in positions(requests).items():
        common['candidates'][key]['simulation'] = position
    return new, common


def settle(forecast, symbol, gross):
    results = {}
    for key, candidate in forecast.get('candidates', {}).items():
        prediction = candidate['predictions'][symbol]
        position = candidate['simulation'] if candidate['shadow_symbol'] == symbol else None
        pnl = None
        net = error = None
        if gross is not None:
            error = render(gross-amount(prediction['gross_bps']))
            net = risk._net(gross, 40) if candidate['shadow_symbol'] == symbol else None
            if position and position['adaptive_taken']:
                pnl = {str(cost): render(amount(position['adaptive_notional_usd'][str(cost)]) * risk._net(gross, cost)/BPS)
                       for cost in SCENARIOS}
        state = ('unresolved' if gross is None else 'no_entry' if net is None
                 else 'cost_adjusted_loss' if net <= 0 else 'cost_adjusted_gain')
        results[key] = dict(state=state, prediction_error_bps=error, stress_net_bps=None if net is None else render(net),
                            simulated_pnl_usd=pnl)
    return results


def summary(c, candidate=None):
    groups = {}
    for source, origin, entry, gross, raw in c.execute('''SELECT json_extract(h.body,'$.document.manifest.source'),
        json_extract(h.body,'$.document.manifest.origin'),o.entry,o.gross,j.value FROM outcomes o
        JOIN forecasts f USING(entry) JOIN cohorts h ON h.id=f.cohort, json_each(o.body,'$.candidate_results') j
        WHERE (? IS NULL OR j.key=?) ORDER BY o.entry,o.symbol''', (candidate, candidate)):
        group = groups.setdefault((source, origin), dict(states=Counter(), pnl={str(cost): amount(0) for cost in SCENARIOS},
            market_clocks=0, scored=0, last_entry=None, errors=0., zero=0.))
        item = parse(raw)
        group['states'][item['state']] += 1
        if item['prediction_error_bps'] is not None:
            if group['last_entry'] != entry:
                group['last_entry'] = entry
                group['market_clocks'] += 1
            group['scored'] += 1
            group['errors'] += float(item['prediction_error_bps'])**2
            group['zero'] += gross**2
        if item['simulated_pnl_usd'] is not None:
            for cost in group['pnl']:
                group['pnl'][cost] += amount(item['simulated_pnl_usd'][cost])
    sources = []
    for (source, origin), group in sorted(groups.items()):
        count = group['scored']
        sources.append(dict(source=source, origin=origin, scored_forecasts=count, market_clocks=group['market_clocks'],
            outcomes=dict(group['states']), sum_separate_shadow_pnl_usd={cost: render(value) for cost, value in group['pnl'].items()},
            rmse_bps=sqrt(group['errors']/count) if count else None, zero_rmse_bps=sqrt(group['zero']/count) if count else None))
    screens = dict(c.execute('''SELECT json_extract(j.value,'$.status'),count(*)
        FROM forecasts f JOIN seals USING(entry),json_each(f.body,'$.screens') j
        WHERE (? IS NULL OR json_extract(j.value,'$.id')=?) GROUP BY 1''', (candidate, candidate)))
    return dict(candidate=candidate, result_rows=sum(sum(group['states'].values()) for group in groups.values()),
                screens=screens, by_source=sources, independence='shared market clocks, no independent inference')
