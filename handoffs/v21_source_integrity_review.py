"""Independent original-volume retention probe for the pinned operational writer."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from feature_discovery_panel import MarketPanel, freeze_panel, read_panel
from feature_expression import Expression, VERSION, evaluate
from handoffs.v21_discovery_scheduler_review import AS_OF, FIRST, LAST, NOW, archive
from paper_store import db


def volume(body, end):
    panel = MarketPanel(body)
    expression = Expression.from_dict({"version": VERSION,
                                       "expression": {"op": "input", "asset": "self", "field": "volume"}})
    i, = (panel.ends == end).nonzero()[0]
    return evaluate(expression, panel.segments, panel.inputs(expression)).value[i]


def main():
    with TemporaryDirectory() as tmp:
        path, identity = archive(Path(tmp))
        original = read_panel(path, identity)
        observation = next(row for row in original["observations"] if row[0] == "AAPL")
        self_end, initial_hash = observation[1], observation[3]
        assert volume(original, self_end) == 500
        with db(path) as c:
            bar = c.execute("SELECT symbol,t,o,h,l,c FROM bars WHERE symbol='AAPL' ORDER BY t LIMIT 1").fetchone()
        try:
            with db(path, True) as c:
                c.execute("INSERT OR REPLACE INTO bars(symbol,t,o,h,l,c,v) VALUES (?,?,?,?,?,?,9999)", tuple(bar))
        except sqlite3.IntegrityError as error:
            assert "immutable market history" in str(error)
            print("PASS supported writer refused raw volume replacement")
            return 0
        refreshed = freeze_panel(path, "AAPL", ("SPY", "BTC/USD"), FIRST, LAST, AS_OF, clock=lambda: NOW)
        revised = read_panel(path, refreshed)
        later = next(row for row in revised["observations"] if row[:2] == ["AAPL", self_end])
        assert later[3] == initial_hash and later[2] == observation[2]
        computed = volume(revised, self_end)
        print(f"FAIL original volume 500 became {computed:g} with the old content identity and availability")
        return int(computed != 500)


if __name__ == "__main__":
    raise SystemExit(main())
