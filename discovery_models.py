"""Deterministic, bounded training and calibration for the V2 development study."""
import numpy as np


def _sigmoid(score):
    return 1 / (1 + np.exp(-np.clip(score, -35, 35)))


def _design(x):
    return np.column_stack((np.ones(len(x)), x))


def _logistic(x, y, penalty):
    beta = np.zeros(x.shape[1])
    regularizer = np.full(len(beta), penalty)
    regularizer[0] = 1e-6

    def objective(b):
        score = x @ b
        return np.mean(np.logaddexp(0, score) - y * score) + np.dot(regularizer, b * b) / 2

    for _ in range(40):
        p = _sigmoid(x @ beta)
        gradient = x.T @ (p - y) / len(y) + regularizer * beta
        if np.max(np.abs(gradient)) < 1e-8:
            return beta
        curvature = x.T @ ((p * (1 - p))[:, None] * x) / len(y) + np.diag(regularizer)
        step = np.linalg.solve(curvature, gradient)
        old = objective(beta)
        for power in range(16):
            trial = beta - step * 0.5 ** power
            if objective(trial) < old:
                beta = trial
                break
        else:
            if np.max(np.abs(gradient)) < 1e-6:
                return beta
            raise ArithmeticError("logistic step did not converge")
    raise ArithmeticError("logistic iteration limit")


def _stump(x, y):
    best = (float(np.sum((y - y.mean()) ** 2)), None)
    minimum = max(5, len(y) // 10)
    for column in range(x.shape[1]):
        for threshold in np.quantile(x[:, column], [0.25, 0.5, 0.75]):
            left = x[:, column] <= threshold
            if min(np.count_nonzero(left), np.count_nonzero(~left)) < minimum:
                continue
            low, high = y[left].mean(), y[~left].mean()
            error = np.sum((np.where(left, low, high) - y) ** 2)
            if error < best[0]:
                best = (error, (column, threshold, low, high))
    return best[1]


def evaluate(kind, penalty, x, returns, calibration, calibration_returns, test, *, confidence):
    """Fit exclusively on x, calibrate on the later disjoint calibration block."""
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-10] = 1

    def transform(matrix):
        return np.clip((matrix - center) / scale, -8, 8)

    x, calibration, test = map(transform, (x, calibration, test))
    shape = {"center": center.tolist(), "scale": scale.tolist()}
    if kind == "logistic":
        labels = (returns > 0).astype(float)
        if len(np.unique(labels)) < 2:
            return None
        beta = _logistic(_design(x), labels, penalty)
        score = _design(calibration) @ beta
        target = (calibration_returns > 0).astype(float)
        if len(np.unique(target)) < 2:
            return None
        # L2 on the one calibration slope. An inverted calibration slope
        # indicates this block supplies no usable directional confidence.
        calibrator = _logistic(_design(score[:, None]), target, 0.01)
        if calibrator[1] <= 0:
            return None
        probability = _sigmoid(_design((_design(test) @ beta)[:, None]) @ calibrator)
        shape.update(coefficients=(beta[1:] / scale).tolist(), calibration=calibrator.tolist())
        return probability, probability >= confidence, probability <= 1 - confidence, shape

    if kind == "ridge":
        matrix = _design(x)
        regularizer = np.array([0, *([penalty] * x.shape[1])])
        beta = np.linalg.solve(matrix.T @ matrix / len(x) + np.diag(regularizer),
                               matrix.T @ returns / len(x))

        def predict(rows):
            return _design(rows) @ beta

        shape["coefficients"] = (beta[1:] / scale).tolist()
    else:
        split = _stump(x, returns)

        def predict(rows):
            if split is None:
                return np.full(len(rows), returns.mean())
            column, threshold, low, high = split
            return np.where(rows[:, column] <= threshold, low, high)

        shape["split"] = None if split is None else [
            int(split[0]), float(split[1] * scale[split[0]] + center[split[0]]),
            float(split[2]), float(split[3])
        ]
    residuals = np.abs(calibration_returns - predict(calibration))
    radius = float(np.quantile(residuals, confidence, method="higher"))
    prediction = predict(test)
    shape["residual_radius"] = radius
    return prediction, prediction > radius, prediction < -radius, shape
