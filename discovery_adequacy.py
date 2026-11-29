"""Descriptive information and search accounting for V2.1 development."""
from collections import Counter
from math import fsum
from statistics import median

MIN_COMPLETED_TRADES = 20
DIAGNOSTIC_BLOCKS = (3, 5, 10)
VERSION = "phoenix-exploratory-adequacy/1"


def trade_adequacy(rows):
    """Report a legacy screen from existing aggregate pairs of trade count and PnL."""
    samples = tuple(rows)
    for trades, pnl in samples:
        if type(trades) is not int or trades < 0:
            raise ValueError("invalid completed trade count")
        if type(pnl) not in (int, float) or not abs(pnl) < float("inf"):
            raise ValueError("invalid evaluated net PnL")
    count = len(samples)
    counts = [trades for trades, _ in samples]
    sufficient = sum(trades >= MIN_COMPLETED_TRADES for trades in counts)
    return dict(version=VERSION, evaluations=count, minimum_completed_trades=MIN_COMPLETED_TRADES,
                below_minimum=count - sufficient, at_or_above_minimum=sufficient,
                average_completed_trades=fsum(counts) / count if count else None,
                max_completed_trades=max(counts) if count else None,
                positive_pnl=sum(pnl > 0 for _, pnl in samples),
                zero_pnl=sum(pnl == 0 for _, pnl in samples),
                negative_pnl=sum(pnl < 0 for _, pnl in samples),
                independently_qualified_evaluations=None, use="legacy diagnostic only")


def _summary(values):
    if not values:
        return None
    return {"count": len(values), "mean": fsum(values) / len(values),
            "median": median(values), "minimum": min(values), "maximum": max(values)}


def _interval_diagnostics(deltas, windows):
    """Never compress a calendar gap into an apparently adjacent observation."""
    valid = [delta for _, delta in deltas if delta is not None]
    test_windows = [[delta for day, delta in deltas if start <= day <= end and delta is not None]
                    for start, end in windows]
    leave_one_out = []
    for omitted in range(len(test_windows)):
        others = [item for i, window in enumerate(test_windows) if i != omitted for item in window]
        if others:
            leave_one_out.append(fsum(others) / len(others))
    blocks = {}
    for length in DIAGNOSTIC_BLOCKS:
        averages = []
        incomplete = 0
        tail = 0
        for start, end in windows:
            window = [delta for day, delta in deltas if start <= day <= end]
            whole = len(window) - len(window) % length
            tail += len(window) - whole
            for i in range(0, whole, length):
                block = window[i:i + length]
                if any(delta is None for delta in block):
                    incomplete += 1
                else:
                    averages.append(fsum(block) / length)
        blocks[str(length)] = dict(window_block_summaries=_summary(averages),
                                   incomplete_blocks=incomplete, leftover_sessions=tail)
    return dict(matched_session_deltas=_summary(valid), windows=[_summary(x) for x in test_windows],
                leave_one_window_out=_summary(leave_one_out), blocks=blocks, interval=None)


def summarize(study):
    """Pair per-session losses and net proxy differences without inferential claims."""
    windows = [item["test_window"] for item in study["schedule"]]
    flow = {}
    primary_cost = max(study["manifest"]["design"]["costs_bps"])
    for name, trial in study["trials"].items():
        rows = trial["records"]
        forecast = trial["forecast"]
        deltas = {baseline: [] for baseline in trial["forecast"]["matched"]}
        economic = []
        for r in rows:
            actual = r["actual"]
            predicted = r["prediction"]
            rule = r["rule_long"]
            target = None if actual is None else (int(actual > 0) if trial["target"] == "positive return" else actual)
            for baseline, tracking in deltas.items():
                known = target is not None and predicted is not None and r[baseline] is not None
                # Positive loss difference favors the model.
                delta = ((r[baseline] - target) ** 2 - (predicted - target) ** 2) if known else None
                tracking.append((r["day"], delta))
            matched = actual is not None and predicted is not None and rule is not None
            proxy = ((actual - primary_cost / 10_000) * (int(r["action"] == "long") - int(rule))) if matched else None
            economic.append((r["day"], proxy))

        completed = sum(r["action"] == "long" and r["actual"] is not None for r in rows)
        unknown_long = sum(r["action"] == "long" and r["actual"] is None for r in rows)
        matched_dates = sum(delta is not None for _, delta in economic)
        matched_longs = sum(r["action"] == "long" and delta is not None
                            for r, (_, delta) in zip(rows, economic, strict=True))
        flow[name] = dict(
            forecast_status=trial["status"], primary_comparison=trial["descriptive_comparison"],
            scheduled_sessions=forecast["scheduled"], scored_sessions=forecast["scored"],
            action_counts=dict(Counter(r["action"] for r in rows)),
            completed_proxy_longs=completed, unknown_long_outcomes=unknown_long,
            economic_matched_sessions=matched_dates, matched_completed_proxy_longs=matched_longs,
            economic_information=("exploratory_trade_floor_met" if matched_longs >= MIN_COMPLETED_TRADES
                                  else "inconclusive_fewer_than_20_completed_proxy_longs"),
            skill={baseline: _interval_diagnostics(tracking, windows) for baseline, tracking in deltas.items()},
            cost_bps=primary_cost, economic_diagnostics=_interval_diagnostics(economic, windows),
        )
    comparisons = [data for trial in study["trials"].values() for data in trial["forecast"]["matched"].values()]
    return dict(version=VERSION, study=study["identity"], models=flow,
                search={**study["search"], "statuses": dict(Counter(v["status"] for v in study["trials"].values())),
                        "comparison_statuses": dict(Counter(v["primary_comparison"] for v in flow.values())),
                        "planned_baseline_comparisons": len(comparisons),
                        "baseline_comparisons_with_matched_sessions": sum(item["sessions"] > 0 for item in comparisons),
                        "shared_evaluation_schedule": windows, "independent_comparisons": None,
                        "false_discovery_rate": None, "selected_model": None},
                uncertainty="Exploratory dispersion and sensitivity only. Calendar blocks and expanding fits are "
                            "dependent. Model selection and repeated feature search can create false discoveries.")
