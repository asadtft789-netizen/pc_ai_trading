"""Bridge an accounted Agent 1 discovery job to a later V2 research replay."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd

from experience_execution import Arm, DISCOVERY_RULE, StrategyAdapter
from experience_tape import DiscoveredValue, amount, aware
from feature_discovery import EXPORT, export_feature
from feature_discovery_panel import MarketPanel, read_panel
from feature_expression import Expression, READY, evaluate
from learning_loop import digest, require
from paper_store import db
from portfolio_lineage import SourceStamp
from research_jobs import job_record


def discovery_arm(path, job_id, name, schema):
    """Freeze exact export provenance and the committed time of its fitted threshold."""
    exported = export_feature(path, job_id)
    with db(path) as conn:
        job = job_record(conn, job_id)
        terminal = conn.execute("SELECT at FROM research_job_events WHERE seq = ? AND job = ? AND state = 'completed'",
                                (job["terminal_seq"], job_id)).fetchone()
    require(terminal is not None and exported["version"] == EXPORT, "discovery job lacks committed evidence")
    expression = Expression.from_dict(exported["definition"])
    cutoff = datetime.fromisoformat(exported["as_of"])
    trained = datetime.fromtimestamp(terminal[0], timezone.utc)
    require(aware(cutoff) and cutoff <= trained, "discovery settlement predates its data cutoff")
    rule = {"version": DISCOVERY_RULE, "schema": schema, "target": exported["target"],
            "op": exported["threshold"]["operator"], "hex_threshold": exported["threshold"]["value"],
            "frozen_at": trained.isoformat(),
            "binding": {"definition": expression.to_dict(), "units": expression.metadata()["units"],
                        "evaluation": exported["evaluator"], "training_panel": exported["panel"],
                        "export": digest(exported), "job": job_id}}
    return Arm(name, rule)


def discovery_ticks(path, panel_id, arm, ticks, *, quality):
    """Attach separately timed expression values from a later approved development panel.

    Reuse the frozen expression without looking at later labels, searching or
    refitting. Its new source rows are independently retained under panel_id.
    """
    strategy = arm.strategy
    ticks = tuple(ticks)
    require(isinstance(strategy, dict) and strategy.get("version") == DISCOVERY_RULE
            and quality in ("synthetic", "verified") and bool(ticks), "invalid discovery replay inputs")
    frozen = datetime.fromisoformat(strategy["frozen_at"])
    StrategyAdapter(strategy, strategy["schema"], ticks[0].at)
    binding = strategy["binding"]
    require(panel_id != binding["training_panel"], "replay cannot use the training panel")
    panel = MarketPanel(read_panel(path, panel_id))
    require(panel.target == strategy["target"], "discovery replay target differs from frozen rule")
    expression = Expression.from_dict(binding["definition"])
    require(expression.metadata()["units"] == binding["units"], "discovery unit metadata changed")
    result = evaluate(expression, panel.segments, panel.inputs(expression))
    key = StrategyAdapter.discovery_key(strategy)
    source = digest([panel_id, key])
    rows = []
    for n, end in enumerate(panel.ends):
        if result.status[n] != READY:
            continue
        event = pd.Timestamp(int(end), unit="s", tz="UTC")
        if event <= frozen:
            continue
        received = pd.Timestamp(int(result.availability[n]), unit="ns", tz="UTC").ceil("us")
        decimal = Decimal(str(result.value[n]))
        if amount(decimal.copy_abs()):
            rows.append(DiscoveredValue(panel.target, key, panel_id,
                                       SourceStamp(source, n, event.to_pydatetime(),
                                                   max(event, received).to_pydatetime(), quality), decimal))
    rows.sort(key=lambda row: (row.stamp.available_at, row.stamp.sequence))
    output = []
    cursor = 0
    for tick in ticks:
        batch = []
        while cursor < len(rows) and rows[cursor].stamp.available_at <= tick.at:
            row = rows[cursor]
            if tick.session_open < row.stamp.observed_at <= tick.session_close:
                batch.append(row)
            cursor += 1
        output.append(replace(tick, discovered=(*tick.discovered, *batch)))
    return tuple(output)
