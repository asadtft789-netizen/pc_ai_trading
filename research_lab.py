"""Preregistered development comparisons on a common observed equity panel."""
from datetime import timedelta
from itertools import groupby
from hashlib import sha256
from math import fsum

import numpy as np
import pandas as pd

from backtester import Backtester
from hourly_features import ALL_READY, feature_column, signals
from market_time import MINUTE_INTERVAL, equity_sessions, minute_cuts
import research_gap
from research import REGIMES
from research_spec import StrategySpec


def endpoint(experiment, *, partitioned=False, gap_aware=False):
    """Freeze these exploratory questions and information thresholds before replay."""
    comparisons = {
        "screen": ("original", "cash"),
        "ablation": ("original", "drop_last_canonical_clause"),
        "delay": ("one_extra_completed_interval", "cash"),
        "guard_ablation": ("original_paper_policy", "same_policy_without_guard"),
        "policy_delay": ("paper_policy_one_extra_interval", "original_paper_policy"),
        "refinement": ("one_changed_clause", "frozen_parent"),
        "competing": ("competing_predicate", "frozen_parent"),
        "feature_discovery": ("expression_gate", "same_policy_without_expression_gate"),
        "feature_competing": ("expression_nonpositive_gate", "expression_positive_gate"),
    }
    candidate, control = comparisons[experiment]
    version = (research_gap.VERSION if gap_aware else
               "paired-intraday-adaptive-1" if experiment in ("refinement", "competing", "feature_discovery", "feature_competing")
               else "paired-intraday-development-2" if partitioned else "paired-intraday-development-1")
    declaration = dict(version=version, candidate=candidate, control=control,
                       measure="candidate_minus_control_net_usd", minimum_episodes=20,
                       minimum_differing_timestamps=10, minimum_differing_episodes=10,
                       zero_tolerance_usd=1e-12, execution="next_observed_open_flat_at_session_end")
    if gap_aware:
        declaration.update(execution="observed_open_to_close_1m_after_1m_receipt_grace",
                           sample="paired_complete_scheduled_targets_only", interval_kind=MINUTE_INTERVAL)
    return declaration


def _calendar_masks(panel, origin, coverage, window=None, *, gap_aware=False):
    times = panel.index.get_level_values("timestamp")
    grid = times.unique().sort_values()
    if origin == "synthetic" and "interval_kind" not in panel:
        # Synthetic fixtures use an explicit uniform hourly clock, never imputed bars.
        if len(grid) > 1 and not (np.diff(grid.to_numpy()) == pd.Timedelta(hours=1)).all():
            raise ValueError("missing_synthetic_interval")
        all_rows = pd.Series(True, index=panel.index)
        return all_rows, all_rows
    if not {"interval_start", "interval_end", "interval_kind"} <= set(panel):
        raise ValueError("missing_interval_provenance")
    if not panel.interval_kind.eq(MINUTE_INTERVAL if gap_aware else "XNYS_1m").all():
        raise ValueError("unverified_equity_interval")
    times = times.tz_convert("UTC").as_unit("ns")
    grid = times.unique().sort_values()
    first, last = grid[0], grid[-1]
    excluded = set()
    if window is not None:
        first, last = (pd.Timestamp(window[k]).tz_convert("UTC") for k in ("first", "last"))
        excluded = set(window["protected"])
    days = pd.DatetimeIndex([first, last]).tz_convert("America/New_York")
    sessions = equity_sessions(days[0].date(), days[-1].date() + timedelta(days=1))
    if not excluded <= {day.label for day in sessions}:
        raise ValueError("invalid_protected_session")
    if window is not None:
        runs = [list(group) for allowed, group in groupby(sessions, key=lambda day: day.label not in excluded)
                if allowed]
        coverage["protected_sessions"] = sorted(excluded)
        coverage["permitted_runs"] = [[run[0].label, run[-1].label] for run in runs]
    sessions = tuple(day for day in sessions if day.label not in excluded)
    starts = ({cut: cut - 60 for day in sessions for cut in minute_cuts(day)} if gap_aware else
              {cut: start for day in sessions for start, cut in zip((day.opened, *day.cuts[:-1]), day.cuts)})
    expected = pd.to_datetime(list(starts), unit="s", utc=True).as_unit("ns")
    # A rolling train cut can start/end mid-session. An interior gap, including an
    # interior gap in an edge session, cannot be mistaken for truncation at the cut.
    expected = expected[(expected >= first) & (expected <= last)]
    if not (grid.isin(expected).all() if gap_aware else grid.equals(expected)):
        raise ValueError("incomplete_market_calendar")
    actual_starts = pd.to_datetime([starts[int(t.timestamp())] for t in times], unit="s", utc=True)
    bounds = []
    for name in ("interval_start", "interval_end"):
        values = pd.DatetimeIndex(panel[name])
        if values.tz is None or values.hasnans:
            raise ValueError("invalid_interval_bounds")
        bounds.append(values.tz_convert("UTC").as_unit("ns"))
    if not actual_starts.as_unit("ns").equals(bounds[0]) or not times.equals(bounds[1]):
        raise ValueError("invalid_interval_bounds")
    if origin == "historical":
        if "feed" not in panel:
            raise ValueError("missing_source_identity")
        feeds = panel.feed.fillna("").astype(str).str.strip()
        if feeds.str.lower().isin(["", "unknown", "unspecified"]).any():
            raise ValueError("missing_source_identity")
        coverage["feeds"] = sorted(feeds.unique())
        if "received_at" not in panel:
            raise ValueError("invalid_receipt_time")
        receipts = panel.received_at
        if not isinstance(receipts.dtype, pd.DatetimeTZDtype):
            explicit = receipts.astype(str).str.contains(r"(?:[+-]\d{2}:?\d{2}|Z)$", regex=True)
            if not explicit.all():
                raise ValueError("invalid_receipt_time")
        received = pd.to_datetime(receipts, format="ISO8601", utc=True, errors="coerce")
        if received.isna().any() or (received < times).any():
            raise ValueError("invalid_receipt_time")
        if window is not None and (received > pd.Timestamp(window["available_by"])).any():
            raise ValueError("receipt_after_frozen_cutoff")
        if gap_aware and (received >= times + research_gap.MINUTE).any():
            raise ValueError("receipt_after_minute_decision_deadline")
    if gap_aware:
        all_rows = pd.Series(True, index=panel.index)
        return all_rows, all_rows
    partial_days = {day.label for day in sessions
                    if day.cuts[0] < first.timestamp() or day.cuts[-1] > last.timestamp()}
    coverage["excluded_edge_sessions"] = sorted(partial_days)
    complete_session = pd.Series(~times.tz_convert("America/New_York").strftime("%Y-%m-%d").isin(partial_days),
                                 index=panel.index)
    if not complete_session.any():
        raise ValueError("no_complete_market_sessions")
    return pd.Series(bounds[1] - bounds[0] == pd.Timedelta(hours=1), index=panel.index), complete_session


def _arm(panel, signal, days, settings):
    """Run the frozen exploratory next-open proxy, restarting flat each session.

    Calendar/provenance validation belongs to evaluate_experiment. This endpoint
    deliberately uses the diagnostic OHLC engine; Backtester.run selects a
    different session quote proxy for interval-tagged inputs. Neither proxy is
    broker-confirmed execution or prospective campaign evidence.
    """
    max_session_drawdown = 0.0
    sessions, episodes = {}, {}
    replay = Backtester(settings)
    for day, rows in panel.assign(signal=signal.astype(int)).groupby(days, sort=True):
        session_pnl = 0.0
        if rows.signal.any():
            metrics = replay._legacy_ohlc(rows)
            if metrics.get("_reason") not in (None, "zero_trades"):
                raise ValueError(metrics["_reason"])
            if not np.isfinite([metrics["pnl"], metrics["max_drawdown"]]).all():
                raise ValueError("nonfinite_replay")
            session_pnl = metrics["pnl"]
            for trade in metrics["trades"]:
                # One position can open at this instant across the competing symbols.
                episodes[trade["entry_time"]] = (trade["symbol"], trade["exit_time"], trade["exit_price"])
            max_session_drawdown = min(max_session_drawdown, metrics["max_drawdown"])
        sessions[str(day)] = session_pnl
    arm = dict(net_usd=fsum(sessions.values()), episodes=len(episodes), worst_session_drawdown=max_session_drawdown,
               execution_model='exploratory_legacy_next_open_proxy')
    return arm, sessions, episodes


def evaluate_experiment(request, frame, features, routing, settings, *, expression_values=None, seen_signal=None):
    """Inspect only the registered development input. Authoritative campaigns are external."""
    experiment = request["experiment"]
    protocol = request["protocol"]
    window = protocol.get("development_window")
    gap_aware = protocol.get("endpoint", {}).get("version") == research_gap.VERSION
    declaration = endpoint(experiment, partitioned=window is not None, gap_aware=gap_aware)
    if protocol.get("endpoint") != declaration:
        raise ValueError("experiment endpoint differs from registration")
    spec = StrategySpec.from_dict(request["spec"])
    origin = request.get("origin", protocol.get("origin"))
    if origin not in ("synthetic", "historical") or (window is not None and origin != "historical"):
        raise ValueError("unsupported development input origin")
    if gap_aware and (origin != "historical" or window is None):
        raise ValueError("gap-aware replay needs frozen historical development partitions")
    coverage = {}
    result = dict(outcome="inconclusive", direction="unknown", origin=origin, reason=None,
                  coverage=coverage, candidate=None, control=None, counterfactual=None,
                  uncertainty="Descriptive development replay with dependent episodes and next-open price proxies. "
                              "Signal associations do not establish a mechanism.",
                  retest="Repeat the frozen comparison on independently acquired complete sessions with verified costs.")
    if gap_aware:
        result.update(uncertainty="Descriptive paired replay conditional on observed targets. Missing intervals may "
                      "be informative. Adjacent windows and sessions are dependent. OHLC prices and costs are proxies.",
                      retest="Repeat on independently acquired sessions with higher completeness and verified costs.")
    try:
        if request["scope"] not in REGIMES:
            raise ValueError("unknown_scope")
        symbols = set(protocol["symbols"])
        eligible = set(settings.universe.equities) - {"SPY", "QQQ"}
        if not symbols or not symbols <= eligible:
            raise ValueError("ineligible_cohort")
        if frame.empty or frame.index.names != ["symbol", "timestamp"] or frame.index.has_duplicates:
            raise ValueError("invalid_market_panel")
        keep = frame.index.get_level_values("symbol").isin(symbols)
        panel = frame.loc[keep].sort_index()
        if features.index.has_duplicates or not panel.index.isin(features.index).all():
            raise ValueError("missing_feature_rows")
        times = panel.index.get_level_values("timestamp")
        if (not isinstance(times, pd.DatetimeIndex) or times.tz is None or times.hasnans
                or not len(times) or (not gap_aware and len(panel) != times.nunique() * len(symbols))):
            raise ValueError("incomplete_cohort")
        coverage.update(events=len(panel), timestamps=times.nunique(), symbols=sorted(symbols))
        if not {"open", "close"} <= set(panel):
            raise ValueError("missing_price")
        prices = panel[["open", "close"]]
        if (any(not pd.api.types.is_numeric_dtype(prices[name]) or pd.api.types.is_bool_dtype(prices[name])
                or pd.api.types.is_complex_dtype(prices[name]) for name in prices)
                or prices.isna().any().any() or not np.isfinite(prices).all().all() or not prices.gt(0).all().all()):
            raise ValueError("invalid_price")
        full, included = _calendar_masks(panel, origin, coverage, window, gap_aware=gap_aware)
        panel = panel.loc[included]
        full = full.loc[included]
        times = panel.index.get_level_values("timestamp")
        coverage["replay_events"] = len(panel)
        local_days = times.tz_convert("America/New_York").date
        in_scope = pd.Series([routing.get(t.isoformat(), "unknown") for t in times], index=panel.index)
        coverage["unknown_regime_events"] = int((~in_scope.isin(REGIMES)).sum())
        eligible_event = in_scope.eq(request["scope"]) & full
        if gap_aware:
            cuts = research_gap.target_cuts(panel, symbols)
            coverage['complete_target_timestamps'] = len(cuts)
            coverage['censored_target_timestamps'] = times.nunique() - len(cuts)
            eligible_event &= times.isin(cuts)
        else:
            segments = [panel.index.get_level_values("symbol")]
            if window is not None:
                excluded = np.array(window["protected"], dtype=str)
                labels = np.array(pd.DatetimeIndex(local_days).strftime("%Y-%m-%d"), dtype=str)
                # A declared protected partition starts a new warm-up segment.
                segments.append(np.searchsorted(excluded, labels))
            known = in_scope.isin(REGIMES)
            if (known.groupby(segments).cummax() & ~known).any():
                raise ValueError("missing_routing_after_warmup")
            # The final interval of a session cannot lead to the following day's open.
            last = pd.Series(times, index=panel.index).groupby([segments[0], local_days]).transform("max")
            eligible_event &= times != last
        values = features.loc[panel.index]
        if experiment in ("guard_ablation", "policy_delay"):
            parent = protocol["parent_policy"]
            ready = panel.history_ready & panel.readiness_mask.eq(ALL_READY)
            raw = signals(parent["source"], panel).astype("boolean").where(ready)
            original = raw & panel[feature_column(parent["guard"])].astype("boolean").where(ready)
            control = raw if experiment == "guard_ablation" else original
        else:
            original = spec.signals(values)
            if experiment in ("refinement", "competing"):
                control = StrategySpec.from_dict(request["control_spec"]).signals(values)
            elif experiment in ("feature_discovery", "feature_competing"):
                if expression_values is None or not panel.index.isin(expression_values.index).all():
                    raise ValueError("expression_evidence_unavailable")
                expression = expression_values.loc[panel.index]
                gate = expression.gt(0).astype("boolean").where(expression.notna())
                ready_gate = original.notna() & gate.notna()
                if experiment == "feature_competing":
                    control = (original & gate).where(ready_gate)
                    original = (original & ~gate).where(ready_gate)
                else:
                    control = original
                    original = (original & gate).where(ready_gate)
            else:
                control = (spec.ablation().signals(values) if experiment == "ablation"
                           else pd.Series(False, index=panel.index))
        complete = original.notna() & control.notna()
        coverage.update(eligible_events=int(eligible_event.sum()),
                        paired_ready_events=int((eligible_event & complete).sum()),
                        unavailable_events=int((eligible_event & ~complete).sum()))
        if not gap_aware and (eligible_event & complete.groupby(segments).cummax() & ~complete).any():
            raise ValueError("missing_features_after_warmup")
        coverage["ready_by_symbol"] = {s: int(n) for s, n in
                                       (eligible_event & complete).groupby(level="symbol").sum().items()}
        jointly_ready = complete.groupby(level="timestamp").transform("all")
        if gap_aware and experiment in ('delay', 'policy_delay'):
            previous_ready = research_gap.previous_minute(jointly_ready & in_scope.eq(request['scope']))
            jointly_ready &= previous_ready.groupby(level='timestamp').transform('all')
        coverage["jointly_ready_events"] = int((eligible_event & jointly_ready).sum())
        if not coverage["jointly_ready_events"]:
            raise ValueError("no_common_cohort_readiness")
        eligible_event &= jointly_ready
        decision = (eligible_event & complete & original.fillna(False)).astype(bool)
        control = (eligible_event & complete & control.fillna(False)).astype(bool)
        candidate = decision
        if experiment in ("delay", "policy_delay"):
            if gap_aware:
                source_signal = complete & in_scope.eq(request['scope']) & original.fillna(False)
                candidate = research_gap.previous_minute(source_signal) & eligible_event
            else:
                candidate = decision.groupby([panel.index.get_level_values("symbol"), local_days]).shift(
                    fill_value=False) & eligible_event & complete
        if seen_signal is not None:
            bits = pd.concat([candidate, control, eligible_event], axis=1).to_numpy(dtype='uint8')
            signature = sha256(bits.tobytes()).hexdigest()
            result['decision_signature'] = signature
            if seen_signal(signature):
                raise ValueError("duplicate_decisions")
        disagreements = candidate.ne(control).groupby(level="timestamp").any()
        coverage["differing_timestamps"] = int(disagreements.sum())
        arm = research_gap.arm if gap_aware else _arm
        days = local_days[eligible_event.to_numpy()] if gap_aware else local_days
        candidate_metrics, candidate_days, candidate_episodes = arm(panel, candidate, days, settings)
        control_metrics, control_days, control_episodes = arm(panel, control, days, settings)
        entry_times = candidate_episodes.keys() | control_episodes.keys()
        coverage["differing_episodes"] = sum(candidate_episodes.get(t) != control_episodes.get(t)
                                            for t in entry_times)
        differences = {day: v - control_days[day] for day, v in candidate_days.items()}
        delta = fsum(differences.values())
        # Store a bounded set of identifiable opposite-sign sessions, including their magnitudes.
        result.update(candidate=candidate_metrics, control=control_metrics, net_difference_usd=delta,
                      positive_sessions=sum(x > 0 for x in differences.values()),
                      negative_sessions=sum(x < 0 for x in differences.values()),
                      worst_session=min(differences.items(), key=lambda item: item[1]),
                      best_session=max(differences.items(), key=lambda item: item[1]))
        if experiment == "delay":
            undelayed, _, _ = arm(panel, decision, days, settings)
            result["counterfactual"] = dict(variation="without_extra_delay", metrics=undelayed)
        elif experiment in ("ablation", "guard_ablation", "policy_delay", "refinement",
                            "competing", "feature_discovery", "feature_competing"):
            result["counterfactual"] = dict(variation=declaration["control"], metrics=control_metrics)
        episodes = candidate_metrics["episodes"]
        if experiment in ("guard_ablation", "policy_delay", "refinement", "competing", "feature_discovery", "feature_competing"):
            episodes = max(episodes, control_metrics["episodes"])
        if (episodes < declaration["minimum_episodes"]
                or coverage["differing_episodes"] < declaration["minimum_differing_episodes"]
                or coverage["differing_timestamps"] < declaration["minimum_differing_timestamps"]):
            raise ValueError("insufficient_differing_decisions_or_episodes")
        if abs(delta) <= declaration["zero_tolerance_usd"]:
            raise ValueError("indistinguishable_net_result")
        result.update(outcome="supported" if delta > 0 else "rejected",
                      direction="supports" if delta > 0 else "challenges", reason="development_endpoint")
    except ValueError as exc:
        result["reason"] = str(exc)
    return result
