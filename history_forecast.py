"""Small fold-local forecasters and paired exploratory diagnostics."""
from dataclasses import dataclass

from history_features import CALIBRATION, DAY, EMBARGO, FOLDS, GROUPS, NAMES, np

VERSION = 'ridge-logistic-temporal-calibration-v1'
COSTS = (20, 40)
FAMILY_TESTS = 96  # Four horizons, four feature sets, at most six claims each.
WEEK = 7 * DAY
BLOCKS = (2, 4)
RESAMPLES = 8191
MIN_WEEKS = 24
MIN_TRAIN = 60
MIN_CALIBRATION = 30
EARLY_LATE = 8


def net(gross, cost):
    # Half the round-trip fee is levied on each side's actual notional.
    return gross - cost * (1 + gross / 20_000)


def sigmoid(scores):
    return 1 / (1 + np.exp(-np.clip(scores, -35, 35)))


def _logistic(design, labels):
    prior = (labels.sum() + .5) / (len(labels) + 1)
    coefficients = np.zeros(design.shape[1])
    coefficients[0] = np.log(prior / (1 - prior))
    if labels.min() == labels.max():
        return coefficients
    penalty = np.eye(len(coefficients)) * 2
    penalty[0, 0] = 1e-6
    for _ in range(16):
        score = sigmoid(design @ coefficients)
        weight = score * (1 - score)
        step = np.linalg.solve(design.T @ (weight[:, None] * design) + penalty,
                               design.T @ (labels - score) - penalty @ coefficients)
        coefficients += np.clip(step, -2, 2)
        if np.max(np.abs(step)) < 1e-7:
            break
    return coefficients


def _design(values, center, scale):
    return np.column_stack((np.ones(len(values)), np.clip((values - center) / scale, -8, 8)))


@dataclass(frozen=True)
class Forecasts:
    rows: np.ndarray
    fold: np.ndarray
    gross: np.ndarray
    lower: np.ndarray
    upper: np.ndarray
    probabilities: np.ndarray
    historical: np.ndarray
    historical_probs: np.ndarray
    models: dict


def forecast(sample, group):
    columns = [NAMES.index(name) for name in GROUPS[group]]
    settled = np.isfinite(sample.gross)
    folds, models = [], {}
    for number, (start, stop) in enumerate(FOLDS, 1):
        calibration_stop = start - EMBARGO
        calibration_start = calibration_stop - CALIBRATION
        train = sample.partition(0, calibration_start - EMBARGO) & settled
        calibrate = sample.partition(calibration_start, calibration_stop) & settled
        rows = np.flatnonzero(sample.partition(start, stop))
        support = dict(train=int(train.sum()), calibrate=int(calibrate.sum()), predict=len(rows))
        models[number] = dict(test_start=start, test_stop=stop, calibration_start=calibration_start,
                              calibration_stop=calibration_stop, train_label_cutoff=calibration_start - EMBARGO,
                              samples=support)
        if support['train'] < MIN_TRAIN or support['calibrate'] < MIN_CALIBRATION or not len(rows):
            models[number]['state'] = 'insufficient_temporal_support'
            continue
        values = sample.features[train][:, columns]
        center = np.mean(values, axis=0)
        scale = np.std(values, axis=0)
        scale = np.where(scale > 1e-12, scale, 1)
        training = _design(values, center, scale)
        calibration = _design(sample.features[calibrate][:, columns], center, scale)
        testing = _design(sample.features[rows][:, columns], center, scale)
        target = sample.gross[train]
        target_cal = sample.gross[calibrate]
        ridge_penalty = np.eye(training.shape[1]) * 8
        ridge_penalty[0, 0] = 0
        ridge = np.linalg.solve(training.T @ training + ridge_penalty, training.T @ target)
        gross = testing @ ridge
        # Earlier out-of-fit residuals, used as empirical intervals under dependence.
        qlo, qhi = np.quantile(target_cal - calibration @ ridge, [.05, .95])
        classifiers, prob, rates = {}, [], []
        asset = sample.asset[rows]
        historical = np.array([target[sample.asset[train] == k].mean()
                               if np.any(sample.asset[train] == k) else target.mean() for k in (0, 1)])
        for cost in COSTS:
            target_binary = net(target, cost) > 0
            binary_cal = net(target_cal, cost) > 0
            logistic = _logistic(training, target_binary)
            logits = calibration @ logistic
            adjustment = _logistic(np.column_stack((np.ones(len(logits)), logits)), binary_cal)
            if adjustment[1] < 0:
                adjustment = np.array([np.log((binary_cal.sum() + .5) / ((~binary_cal).sum() + .5)), 0.0])
            prob.append(sigmoid(adjustment[0] + adjustment[1] * (testing @ logistic)))
            prior = (target_binary.sum() + .5) / (len(target_binary) + 1)
            rates.append([((target_binary[sample.asset[train] == k].sum() + .5)
                            / ((sample.asset[train] == k).sum() + 1))
                          if np.any(sample.asset[train] == k) else prior for k in (0, 1)])
            classifiers[str(cost)] = dict(coefficients=logistic.tolist(), calibration=adjustment.tolist(),
                                          calibration_positive=int(binary_cal.sum()))
        # Covering 40 bps is nested inside covering 20 bps.
        probabilities = np.column_stack((prob[0], np.minimum(prob[1], prob[0])))
        models[number].update(state='forecasted', center=center.tolist(), scale=scale.tolist(), ridge=ridge.tolist(),
                              residual_quantiles=[float(qlo), float(qhi)], logistic=classifiers,
                              historical_gross_bps=historical.tolist(), historical_cost_probability=rates)
        folds.append((rows, np.full(len(rows), number), gross, gross + qlo, gross + qhi, probabilities,
                      historical[asset], np.array(rates).T[asset]))
    if not folds:
        return Forecasts(np.empty(0, dtype=int), np.empty(0, dtype=int), *(np.empty(0) for _ in range(3)),
                         np.empty((0, 2)), np.empty(0), np.empty((0, 2)), models)
    return Forecasts(*(np.concatenate(column, axis=0) for column in zip(*folds, strict=True)), models)


def _calendar_means(clock, difference, calendar=None):
    # Aggregate BTC/ETH jointly by UTC day and use the entire fixed test calendar.
    start, stop = calendar if calendar is not None else (FOLDS[0][0], FOLDS[-1][1])
    length = (stop - start) // DAY
    day = (clock - start) // DAY
    daily_sum = np.bincount(day, weights=difference, minlength=length)
    daily_count = np.bincount(day, minlength=length)
    daily = np.divide(daily_sum, daily_count, out=np.zeros(length), where=daily_count > 0).reshape(-1, 7)
    counts = (daily_count > 0).reshape(-1, 7).sum(axis=1)
    return np.divide(daily.sum(axis=1), counts, out=np.full(len(counts), np.nan), where=counts >= 5)


def contrast(clock, difference, *, calendar=None, family=FAMILY_TESTS):
    """Centered circular moving-block bootstrap of paired UTC weekly losses."""
    weekly = _calendar_means(clock, difference, calendar)
    eligible = np.isfinite(weekly)
    values = weekly[eligible]
    result = dict(weeks=len(values), mean=float(values.mean()) if len(values) else None,
                  p=None, adjusted_p=None, block_p={}, alpha=.05)
    if len(values) < MIN_WEEKS:
        return result
    mean = values.mean()
    # No inference from a flat series or from a weak assumption on tiny samples.
    if np.std(values) <= 1e-12 or mean <= 0:
        result['p'] = result['adjusted_p'] = 1.0
        return result
    centered = np.where(eligible, weekly - mean, 0)
    size = len(centered)
    for block in BLOCKS:
        random = np.random.default_rng(524263 + block)
        exceed, uninformative = 0, 0
        for first in range(0, RESAMPLES, 128):
            length = min(128, RESAMPLES - first)
            starts = random.integers(0, size, (length, (size + block - 1) // block))
            positions = ((starts[:, :, None] + np.arange(block)) % size).reshape(length, -1)[:, :size]
            amount = eligible[positions].sum(axis=1)
            exceed += int(np.count_nonzero((centered[positions].sum(axis=1) >= mean * amount) & (amount > 0)))
            uninformative += int(np.count_nonzero(amount == 0))
        result['block_p'][str(block)] = (1 + exceed + uninformative) / (1 + RESAMPLES)
    result['p'] = max(result['block_p'].values())
    result['adjusted_p'] = min(1.0, family * result['p'])
    return result


def performance_drift(clock, improvement, coverage):
    weekly = _calendar_means(clock, improvement)
    coverage_weeks = _calendar_means(clock, coverage.astype(float))
    limits = (slice(-2 * EARLY_LATE, -EARLY_LATE), slice(-EARLY_LATE, None))
    readings = []
    for limit in limits:
        skill, intervals = weekly[limit], coverage_weeks[limit]
        readings.append(dict(weeks=int(np.isfinite(skill).sum()),
                             mse_improvement=float(np.nanmean(skill)) if np.isfinite(skill).any() else None,
                             interval_coverage=float(np.nanmean(intervals)) if np.isfinite(intervals).any() else None))
    earlier, later = readings
    sufficient = min(item['weeks'] for item in readings) >= 6
    drift = sufficient and ((earlier['mse_improvement'] > 0 >= later['mse_improvement'])
                            or (earlier['interval_coverage'] - later['interval_coverage'] >= .15
                                and later['interval_coverage'] < .75))
    return dict(status='detected' if drift else 'not_detected' if sufficient else 'insufficient',
                comparison='preceding_eight_vs_latest_eight_UTC_weeks', earlier=earlier, later=later)
