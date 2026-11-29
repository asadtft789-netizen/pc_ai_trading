"""Read only previously materialized legacy screening summaries from a SQLite snapshot."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from discovery_adequacy import trade_adequacy


def summarize_snapshot(path):
    """Summarize diagnostics without reading bars or replaying consumed outcomes."""
    if not path.is_file():
        raise ValueError("supply an existing read-only screening snapshot")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("PRAGMA trusted_schema=OFF")
        rows = c.execute("""SELECT metrics FROM trials WHERE phase='development_validation'
                            ORDER BY cut, strategy LIMIT 10001""").fetchall()
    if len(rows) > 10_000:
        raise ValueError("screening snapshot exceeds the bounded diagnostic")
    metrics = [json.loads(item) for (item,) in rows]
    result = trade_adequacy((m["total_trades"], m["pnl"]) for m in metrics)
    result["recorded_reasons"] = {}
    for m in metrics:
        reason = m.get("_reason") or "no_recorded_engine_reason"
        result["recorded_reasons"][reason] = result["recorded_reasons"].get(reason, 0) + 1
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize_snapshot(args.snapshot), sort_keys=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
