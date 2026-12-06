"""Read-only V2.3 failure attribution and immutable operator benchmark facts."""
import json

from history_inputs import BOUNDARY, SYMBOLS, digest, encode

REPORTED = dict(
    schema='history-v23-operator-benchmark-v1', origin='operator_reported',
    reference_release='fe879ad6bff9c8152e8d7c018e0ce61a31264522',
    benchmark_runtime_revision_verified=False,
    scope='previously_examined_2025', combinations_tested=16, model_predictions=66144,
    beat_zero_return_rmse=0, profitable_in_both_periods=0, economic_gate_passes=0,
    elapsed_seconds='87.312', peak_ram_mib='98.18', temporary_database='not_retained',
    receipt_level_evidence='unavailable', committed_autonomous_cycle=False,
)
REPORTED_ID = digest(REPORTED)
VERSION = 'history-opportunity-v1'
ARCHIVE_KEY = 'opportunity_archive_v1'
CONDITIONS = ('period', 'symbol', 'trend_4h', 'volatility_12h', 'taker_flow_1h', 'selection')


def benchmark(connection):
    row = connection.execute('SELECT body FROM prior WHERE id=?', (REPORTED_ID,)).fetchone()
    if row is None:
        return None
    if row[0] != encode(REPORTED):
        raise ValueError('operator benchmark does not match its retained identity')
    return dict(evidence_id=REPORTED_ID, report=REPORTED)


def record(connection):
    connection.execute('INSERT OR IGNORE INTO prior VALUES(?,?)', (REPORTED_ID, encode(REPORTED)))
    return benchmark(connection)


def explanation(connection):
    return dict(
        benchmark=benchmark(connection),
        known=['No reported model improved on the zero-return RMSE baseline.',
               'No reported model demonstrated positive returns in both periods or passed the cash gate.'],
        hypotheses=['Point forecasts may have added variance without aligned predictive information.',
                    'The probability scores or rankings may be uninformative specifically near cost-covering events.',
                    'Effects may be conditional on liquidity, actual buying pressure or market state.'],
        unavailable=['The temporary benchmark database was not retained. Its residuals, probabilities, ranks and regimes cannot be reconstructed from aggregates.'],
        scope='historical diagnostics only', next='test incremental information on a separately registered prospective partition',
    )


def _archive(connection):
    row = connection.execute('SELECT v FROM meta WHERE k=?', (ARCHIVE_KEY,)).fetchone()
    return json.loads(row[0]) if row is not None else None


def _condition(features):
    trend, vol, taker = features[1], features[5], features[10]
    return (
        'up' if trend >= .005 else 'down' if trend <= -.005 else 'mixed',
        'elevated' if vol >= .004 else 'lower',
        'buy' if taker >= .60 else 'sell' if taker <= .40 else 'balanced',
    )


def _rate(mask, values, np):
    return float(values[mask].mean()) if mask.any() else None


def _metrics(values, np, net):
    # Column order matches the append in diagnose(). Diagnose settled rows only.
    actual, expected, historical, lo, hi, p20, p40, b20, b40, _ = values.T
    count = len(values)
    expected_energy = float((expected**2).mean())
    alignment = float((actual * expected).mean())
    risk = dict(n=count, actual_mean_bps=float(actual.mean()), forecast_mean_bps=float(expected.mean()),
                forecast_sd_bps=float(expected.std()), outcome_sd_bps=float(actual.std()),
                rmse_forecast_bps=float(np.sqrt(((expected - actual)**2).mean())),
                rmse_zero_bps=float(np.sqrt((actual**2).mean())),
                rmse_training_history_bps=float(np.sqrt(((historical - actual)**2).mean())),
                mse_extra_vs_zero_bps2=expected_energy - 2 * alignment,
                forecast_energy_bps2=expected_energy, outcome_alignment_bps2=alignment,
                retrospective_zero_origin_slope=alignment / expected_energy if expected_energy > 1e-12 else None,
                interval_coverage=float(((lo <= actual) & (actual <= hi)).mean()))
    cost = {}
    for round_trip, probability, baseline in ((20, p20, b20), (40, p40, b40)):
        actual_net = net(actual, round_trip)
        outcome = actual_net > 0
        bins = []
        for i in range(5):
            low, high = i / 5, (i + 1) / 5
            mask = (probability >= low) & ((probability < high) if i < 4 else (probability <= high))
            if mask.any():
                bins.append(dict(lower=low, n=int(mask.sum()), forecast=_rate(mask, probability, np),
                                 actual=_rate(mask, outcome, np)))
        cost[str(round_trip)] = dict(
            mean_expected_net_bps=float(net(expected, round_trip).mean()),
            mean_realized_net_bps=float(actual_net.mean()), cover_rate=float(outcome.mean()),
            mean_probability=float(probability.mean()), brier=float(((probability - outcome)**2).mean()),
            training_history_brier=float(((baseline - outcome)**2).mean()), reliability=bins,
        )
    return dict(risk, costs=cost)


def _rank(pairs, np, net):
    if not pairs:
        return dict(pairs=0, reason='no_aligned_non_tied_settled_pairs')
    preferred, alternative = np.array(pairs).T
    return dict(pairs=len(preferred), realized_win_rate=float((preferred > alternative).mean()),
                top_net_bps={str(cost): float(net(preferred, cost).mean()) for cost in (20, 40)},
                other_net_bps={str(cost): float(net(alternative, cost).mean()) for cost in (20, 40)},
                top_beats_cash_at_40_fraction=float((net(preferred, 40) > 0).mean()))


def diagnose(connection):
    import history_features as features
    from history_forecast import net

    result = explanation(connection)
    archive = _archive(connection)
    if not archive:
        return dict(result, status='forecast_receipts_unavailable', measured_by_job={})
    jobs = connection.execute('''SELECT j.id,j.request,l.body FROM jobs j JOIN lessons l USING(id)
        WHERE j.status='completed' AND json_extract(j.request,'$.version')=?
        ORDER BY json_extract(j.request,'$.horizon_hours'),j.id''', (VERSION,)).fetchall()
    if not jobs:
        return dict(result, status='forecast_receipts_unavailable', measured_by_job={})
    actual_archive, panel = features.load(connection)
    if archive != actual_archive:
        raise ValueError('historical diagnostic archive identity mismatch')
    np = features.np
    reports, conditions, last_horizon = {}, {}, None
    for job, req, lesson_body in jobs:
        request, lesson = json.loads(req), json.loads(lesson_body)
        horizon = request['horizon_hours']
        if request['archive'] != archive or digest(request) != job:
            raise ValueError('historical forecast request does not match its archive or identity')
        if horizon != last_horizon:
            sample = features.samples(panel, horizon)
            conditions = {(int(timestamp), SYMBOLS[asset]): _condition(row)
                          for timestamp, asset, row in zip(sample.clock, sample.asset, sample.features, strict=True)}
            last_horizon = horizon
        vectors, categories, pairs, missing = [], [], [], 0
        pending = {}
        stored = connection.execute('''SELECT symbol,decision,fold,model,gross_forecast,actual_gross,body
            FROM opportunity_predictions WHERE job=? ORDER BY decision,symbol''', (job,))
        for symbol, clock, fold, model, predicted, actual, body in stored:
            if clock != pending.get('clock'):
                pending = {'clock': clock}
            prediction, trained = json.loads(body), lesson['models'][str(fold)]
            if model != trained['model_id']:
                raise ValueError('historical forecast does not match its fitted model')
            if actual is None:
                missing += 1
                continue
            lo, hi = prediction['interval_gross_bps']
            probabilities = prediction['cost_cover_probability']
            baseline20, baseline40 = trained['historical_cost_probability']
            asset = SYMBOLS.index(symbol)
            score = prediction['opportunity_score']
            category = conditions.get((clock, symbol))
            if category is None:
                raise ValueError('historical forecast has no matching causal sample')
            vectors.append((actual, predicted, prediction['historical_gross_bps'], lo, hi,
                            probabilities['20'], probabilities['40'], baseline20[asset], baseline40[asset], score))
            categories.append(('earlier' if clock < BOUNDARY else 'later', symbol, *category,
                               'selected' if prediction['selected'] else 'abstained'))
            other = pending.get('asset')
            if other is not None and score != other[0]:
                pairs.append((actual, other[1]) if score > other[0] else (other[1], actual))
            pending['asset'] = score, actual
        if len(vectors) != lesson['settled'] or len(vectors) + missing != lesson['predictions']:
            raise ValueError('historical forecast population disagrees with its committed lesson')
        groups = {}
        if vectors:
            matrix, kinds = np.array(vectors), np.array(categories)
            for i, dimension in enumerate(CONDITIONS):
                breakdown = {}
                for value in sorted(set(kinds[:, i])):
                    mask = kinds[:, i] == value
                    item = _metrics(matrix[mask], np, net)
                    if dimension != 'period':
                        item['by_period'] = {
                            phase: _metrics(matrix[mask & (kinds[:, 0] == phase)], np, net)
                            for phase in sorted(set(kinds[mask, 0]))
                        }
                    breakdown[value] = item
                groups[dimension] = breakdown
        reports[job] = dict(
            horizon_hours=horizon, model_scope=request['group'], settled=len(vectors), missing=missing,
            overall=_metrics(matrix, np, net) if vectors else None, conditional=groups,
            ranking=_rank(pairs, np, net), cash_gate=lesson.get('decision_quality'),
        )
    return dict(result, status='separate_retained_forecasts_measured', measured_by_job=reports,
                notes=['Metrics describe these committed receipts and do not reconstruct the lost benchmark.',
                       'The zero-origin slope diagnoses shrinkage and is never used to refit or rank new strategies.',
                       'Condition splits are descriptive and share the same previously examined archive.'])
