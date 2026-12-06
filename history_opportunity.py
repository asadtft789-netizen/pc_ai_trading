"""Standalone sandbox opportunity jobs, with immutable forecast and outcome receipts."""
from hashlib import sha256
import json

import history_features as features
import history_forecast as models
from history_inputs import BOUNDARY, SYMBOLS, digest, encode
import history_quality as quality

VERSION = 'history-opportunity-v1'
ENABLE_KEY = 'opportunity_archive_v1'
SCOPE = 'previously_examined_2025_exploratory'
TABLE = '''CREATE TABLE IF NOT EXISTS opportunity_predictions(
    job TEXT NOT NULL REFERENCES jobs(id), symbol TEXT NOT NULL, decision INTEGER NOT NULL,
    entry INTEGER NOT NULL, settlement INTEGER NOT NULL, fold INTEGER NOT NULL,
    model TEXT NOT NULL, gross_forecast REAL NOT NULL, actual_gross REAL, body TEXT NOT NULL,
    PRIMARY KEY(job,symbol,decision)) WITHOUT ROWID'''
MECHANISMS = {
    'core': 'Do causal price and volatility signals improve forward forecasts over cash and training-only history?',
    'flow': 'Does trade activity and taker buying add predictive information beyond price and volatility?',
    'relative': 'Do synchronized BTC/ETH signals improve forecasts where price-only effects weaken or reverse?',
    'combined': 'Does retaining both mechanisms beat each single-group ablation on matched prediction clocks?',
}
PARENTS = {'core': (), 'flow': ('core',), 'relative': ('core',), 'combined': ('flow', 'relative')}
STRESS_P = .60


def install(connection):
    connection.execute(TABLE)
    for action in ('UPDATE', 'DELETE'):
        connection.execute(f'''CREATE TRIGGER IF NOT EXISTS forecasts_no_{action.lower()} BEFORE {action}
            ON opportunity_predictions BEGIN SELECT RAISE(ABORT,'opportunity memory is immutable'); END''')


def plan(data, archive, horizon, group):
    return dict(version=VERSION, action='opportunity', data=data, archive=archive,
                horizon_hours=horizon, group=group, features=list(features.GROUPS[group]),
                extractor=features.VERSION, forecasters=models.VERSION, scope=SCOPE,
                test_folds=[list(fold) for fold in features.FOLDS], embargo_seconds=features.EMBARGO,
                calibration_seconds=features.CALIBRATION, costs_bps=list(quality.SCENARIOS),
                minimum_stress_probability=STRESS_P, decision_quality=quality.policy(),
                exploratory_family_tests=models.FAMILY_TESTS)


def select(connection, history, archive, diagnoses):
    """Propose finite matched challenges in response to recorded failure modes."""
    catalog = {}
    for job, request, raw in connection.execute("""SELECT j.id,j.request,l.body FROM jobs j
        LEFT JOIN lessons l ON j.id=l.id WHERE json_extract(j.request,'$.version')=?""", (VERSION,)):
        request = json.loads(request)
        if request['archive'] == archive and request['data'] == history['fingerprint']:
            catalog[request['horizon_hours'], request['group']] = job, json.loads(raw) if raw else None
    options = []

    def propose(horizon, group, score, parents, triggers):
        if (horizon, group) not in catalog:
            request = plan(history['fingerprint'], archive, horizon, group)
            options.append((score, request, dict(
                claim=MECHANISMS[group], supporting_records=parents, triggers=triggers, scope=SCOPE,
                counterexample='Matched forecast loss, calibration or absolute cash performance fails to improve.',
                retest='Independently register untouched evidence and freeze the evaluator before seeing outcomes.')))

    for horizon in features.HORIZONS:
        core_id, core = catalog.get((horizon, 'core'), (None, None))
        prior = diagnoses.get('cost_erosion', {})
        prior_cost = prior.get('rows', 0) > 0
        prior_reversal = diagnoses.get('temporal_reversal', {}).get('rows', 0) > 0
        # Prior short-horizon cost failures motivate testing slower opportunities first.
        order = {1: 1, 4: 2, 12: 4, 24: 3} if prior_cost else {1: 4, 4: 3, 12: 2, 24: 1}
        propose(horizon, 'core', 40 + order[horizon], prior.get('examples', []),
                ['archived_cost_erosion'] if prior_cost else ['establish_matched_baselines'])
        if not core or core['status'] in ('infrastructure_failure', 'inconclusive'):
            continue
        flow_id, flow = catalog.get((horizon, 'flow'), (None, None))
        relative_id, relative = catalog.get((horizon, 'relative'), (None, None))
        recent_drift = core['performance_drift']['status'] == 'detected'
        use_relative = recent_drift or (prior_reversal and horizon >= 12)
        first, second = ('relative', 'flow') if use_relative else ('flow', 'relative')
        findings = list(core['causes']) or ['test_added_information']
        if not flow_id and not relative_id:
            propose(horizon, first, 62 + order[horizon], [core_id], findings)
            continue
        first_id, first_result = catalog.get((horizon, first), (None, None))
        if first_result is not None and first_result['status'] not in ('inconclusive', 'infrastructure_failure'):
            added = first_result['incremental'].get('core', {})
            if (added.get('mean') or 0) > 0 or recent_drift or not first_result['decision_quality']['passed']:
                propose(horizon, second, 53 + order[horizon], [core_id, first_id],
                        ['compare_competing_feature_mechanism', *first_result['causes']])
        if all(result and result['status'] not in ('inconclusive', 'infrastructure_failure')
               and ((result.get('incremental', {}).get('core', {}).get('mean') or 0) > 0)
               for result in (flow, relative)):
            propose(horizon, 'combined', 68 + order[horizon], [core_id, flow_id, relative_id],
                    ['matched_both_single_groups_lower_loss'])
    return sorted(options, key=lambda item: -item[0])


def _incremental(connection, request, sample, forecast, clock, actual, mask):
    changes = {}
    evaluable = forecast.rows[mask]
    for parent in PARENTS[request['group']]:
        control = digest(plan(request['data'], request['archive'], request['horizon_hours'], parent))
        rows = connection.execute('''SELECT symbol,decision,fold,gross_forecast,actual_gross FROM opportunity_predictions
            WHERE job=? AND actual_gross IS NOT NULL''', (control,))
        retained = {(group, stamp, fold): (estimate, outcome) for group, stamp, fold, estimate, outcome in rows}
        matches, errors = [], []
        for i, (row, fold) in enumerate(zip(evaluable, forecast.fold[mask], strict=True)):
            past = retained.get((SYMBOLS[sample.asset[row]], sample.clock[row], fold))
            if past is not None:
                if past[1] != actual[i]:
                    raise ValueError('matched ablation realized outcomes disagree')
                matches.append(i)
                errors.append((past[0] - actual[i])**2)
        error = (forecast.gross[mask][matches] - actual[matches])**2
        result = models.contrast(clock[matches], features.np.asarray(errors) - error)
        changes[parent] = dict(result, parent=control, matched_predictions=len(matches))
    return changes


def _quality(sample, forecast, returns, panel):
    np = features.np
    stress = models.net(forecast.gross, 40)
    scores = stress * forecast.probabilities[:, 1]
    positive = (stress > 0) & (forecast.probabilities[:, 1] >= STRESS_P)
    winners = {}
    for idx in np.flatnonzero(positive):
        row = forecast.rows[idx]
        stamp = sample.entry[row]
        incumbent = winners.get(stamp)
        if incumbent is None or scores[idx] > scores[incumbent]:
            winners[stamp] = idx
    episodes = {symbol: [] for symbol in SYMBOLS}
    selection = np.zeros(len(forecast.rows), dtype=bool)
    selection[list(winners.values())] = True
    for idx in np.flatnonzero(np.isfinite(returns)):
        row = forecast.rows[idx]
        asset = sample.asset[row]
        stamp = int(sample.entry[row])
        start = (stamp - features.START) // features.SPAN
        end = (sample.settlement[row] - features.START) // features.SPAN
        # An account resets in July. Exclude labels straddling its boundary.
        if sample.clock[row] < BOUNDARY <= sample.settlement[row]:
            continue
        path = tuple((features.START + offset * features.SPAN, panel[asset, offset, 0], panel[asset, offset, 3])
                     for offset in range(start, end)) if selection[idx] else ()
        half = 'earlier' if stamp < BOUNDARY else 'later'
        episodes[SYMBOLS[asset]].append((stamp, '', half, '', bool(selection[idx]), False, returns[idx],
                                        path, features.SPAN))
    return quality.assess(episodes, quality.policy(), 'opportunity'), selection, scores


def evaluate(connection, request, identity):
    horizon, group = request.get('horizon_hours'), request.get('group')
    if type(horizon) is not int or horizon not in features.HORIZONS or group not in features.GROUPS or (
            encode(request) != encode(plan(request['data'], request['archive'], horizon, group))):
        raise ValueError('invalid frozen opportunity registration')
    archive, panel = features.load(connection)
    if archive != request['archive']:
        raise ValueError('raw historical archive does not match the frozen opportunities registration')
    sample = features.samples(panel, horizon)
    forecast = models.forecast(sample, group)
    returns = sample.gross[forecast.rows]
    known = features.np.isfinite(returns)
    actual = returns[known]
    clock = sample.clock[forecast.rows][known]
    model_loss = (forecast.gross[known] - actual)**2
    hist_loss = (forecast.historical[known] - actual)**2
    covered = (forecast.lower[known] <= actual) & (actual <= forecast.upper[known])
    contrasts = {
        'ridge_vs_zero': models.contrast(clock, actual**2 - model_loss),
        'ridge_vs_historical': models.contrast(clock, hist_loss - model_loss),
    }
    probability = {}
    for idx, cost in enumerate(models.COSTS):
        label = models.net(actual, cost) > 0
        estimated = forecast.probabilities[known, idx]
        brier = (label - estimated)**2
        baseline = (label - forecast.historical_probs[known, idx])**2
        contrasts[f'cost_{cost}_brier_vs_historical'] = models.contrast(clock, baseline - brier)
        reliability = []
        for lower in (0, .2, .4, .6, .8):
            rows = (lower <= estimated) & (estimated < lower + .2 if lower < .8 else estimated <= 1)
            if rows.any():
                reliability.append(dict(low=lower, count=int(rows.sum()), forecast=float(estimated[rows].mean()),
                                        realized=float(label[rows].mean())))
        probability[str(cost)] = dict(brier=float(brier.mean()) if len(brier) else None,
                                      historical_brier=float(baseline.mean()) if len(baseline) else None,
                                      zero_return_brier=float(label.mean()) if len(label) else None,
                                      reliability=reliability)
    incremental = _incremental(connection, request, sample, forecast, clock, actual, known)
    drift = models.performance_drift(clock, hist_loss - model_loss, covered)
    gate, selected, ranking = _quality(sample, forecast, returns, panel)
    missing_selected = int((selected & ~known).sum())
    tests = (*contrasts.values(), *incremental.values())
    sufficient = all(test['adjusted_p'] is not None for test in tests)
    rigorous = sufficient and all(test['adjusted_p'] <= .05 for test in tests)
    reasons = list(gate['reasons'])
    if not sufficient:
        reasons.append('insufficient_aligned_weeks')
    elif not rigorous:
        reasons.append('predictive_increment_not_established')
    if drift['status'] == 'detected':
        reasons.append('performance_drift')
    elif drift['status'] == 'insufficient':
        reasons.append('insufficient_drift_monitoring')
    if missing_selected:
        reasons.append('selected_target_unavailable')
    status = ('inconclusive' if not sufficient else 'rejected' if reasons
              else 'exploratory_cost_adjusted_candidate')
    fold_ids = {number: digest([identity, number, model]) for number, model in forecast.models.items()}
    decision_signature = sha256()
    for item in forecast.rows[selected]:
        decision_signature.update(encode([int(sample.entry[item]), int(sample.asset[item])]).encode())
    signature = decision_signature.hexdigest()
    matches = []
    if selected.any():
        matches = [job for (job,) in connection.execute('''SELECT l.id FROM lessons l JOIN jobs j ON j.id=l.id
            WHERE json_extract(j.request,'$.version')=? AND json_extract(j.request,'$.horizon_hours')=?
            AND json_extract(l.body,'$.decision_signature')=?''', (VERSION, horizon, signature))]
    if matches:
        reasons.append('duplicate_economic_decisions')
        if status == 'exploratory_cost_adjusted_candidate':
            status = 'rejected'
    result = dict(
        status=status, causes=reasons, decision_quality=gate, horizon_hours=horizon, feature_group=group,
        decision_signature=signature, duplicate_of=matches, observations=archive,
        predictions=len(returns), settled=int(known.sum()), missing_target=int((~known).sum()),
        selected_signals=int(selected.sum()), missing_selected_targets=missing_selected,
        calibration_interval_nominal=.90,
        empirical_interval_coverage=float(covered.mean()) if len(covered) else None,
        prediction_loss=dict(model=float(model_loss.mean()) if len(actual) else None,
                             historical=float(hist_loss.mean()) if len(actual) else None,
                             zero=float((actual**2).mean()) if len(actual) else None),
        probability=probability, contrasts=contrasts, incremental=incremental, performance_drift=drift,
        models={str(number): dict(model, model_id=fold_ids[number]) for number, model in forecast.models.items()},
        next_evidence='fresh_independent_registration_required', family_tests=models.FAMILY_TESTS,
        validation='unvalidated_previously_examined', packet='walk_forward_replay'
    )

    def receipts():
        for index, row in enumerate(forecast.rows):
            estimate = float(forecast.gross[index])
            actual_gross = float(returns[index]) if known[index] else None
            costs = ('0', '20', '40')
            body = dict(origin=SCOPE, state='settled' if known[index] else 'target_unavailable',
                        expected_net_bps={cost: models.net(estimate, int(cost)) for cost in costs},
                        actual_net_bps={cost: models.net(actual_gross, int(cost)) if known[index] else None
                                        for cost in costs},
                        interval_gross_bps=[float(forecast.lower[index]), float(forecast.upper[index])],
                        cost_cover_probability={str(cost): float(forecast.probabilities[index, position])
                                                for position, cost in enumerate(models.COSTS)},
                        historical_gross_bps=float(forecast.historical[index]),
                        opportunity_score=float(ranking[index]), selected=bool(selected[index]))
            fold = int(forecast.fold[index])
            yield (identity, SYMBOLS[sample.asset[row]], int(sample.clock[row]), int(sample.entry[row]),
                   int(sample.settlement[row]), fold, fold_ids[fold], estimate, actual_gross, encode(body))

    return result, receipts()
