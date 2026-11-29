"""Read only previously materialized legacy screening summaries from a SQLite snapshot."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from discovery_adequacy import trade_adequacy


def _metric_fields(items):
    fields = dict(items)
    if len(fields) != len(items):
        raise ValueError("duplicate legacy metric")
    return fields


def summarize_snapshot(path):
    """Summarize diagnostics without reading bars or replaying consumed outcomes."""
    if not path.is_file():
        raise ValueError("supply an existing read-only screening snapshot")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("PRAGMA trusted_schema=OFF")
        rows = c.execute("""SELECT phase, metrics FROM trials WHERE phase IN ('validation','development_validation')
                            ORDER BY cut, strategy, phase LIMIT 10001""").fetchall()
    if len(rows) > 10_000:
        raise ValueError("screening snapshot exceeds the bounded diagnostic")
    phases, reasons = {}, {}
    outcomes = []
    for phase, item in rows:
        phases[phase] = phases.get(phase, 0) + 1
        try:
            metrics = json.loads(item, object_pairs_hook=_metric_fields)
            pair = (metrics["total_trades"], metrics["pnl"])
            trade_adequacy([pair])
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            continue
        outcomes.append(pair)
        reason = metrics.get("_reason") or "no_recorded_engine_reason"
        if not isinstance(reason, str) or len(reason) > 100 or not reason.isidentifier():
            reason = "unrecognized_engine_reason"
        reasons[reason] = reasons.get(reason, 0) + 1
    result = trade_adequacy(outcomes)
    result.update(evaluations=len(rows), valid_evaluations=len(outcomes), invalid_evaluations=len(rows) - len(outcomes),
                  recorded_validation_phases=phases, recorded_reasons=reasons)
    return result



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize_snapshot(args.snapshot), sort_keys=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
