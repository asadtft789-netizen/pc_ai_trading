"""Run the fixed V2 synthetic intelligence examination without market inputs."""
import argparse
import json
from pathlib import Path
import tempfile
from datetime import date
from hashlib import sha256

import numpy as np
import pandas as pd

from discovery_validation import Design, Model, Row, Signal, _run, calendar_cuts
from learning_loop import digest
from paper_store import init
from research_spec import StrategySpec

EXAM = "phoenix-v2-discovery-exam/1"
SEEDS = {"planted": 41, "irrelevant": 113, "serial_null": 137, "regime_break": 167,
         "heavy_tail": 193, "deceptive": 223}
DESIGN = Design()
RULE = StrategySpec({"feature": "return_1", "op": "gt", "value": 0})
MODELS = (
    Model("ridge", "ridge", ("driver",)),
    Model("ridge-shrunk", "ridge", ("driver",), 1.0, parent="ridge"),
    Model("ridge-full", "ridge", ("driver", "copy", "noise"), parent="ridge"),
    Model("ridge-noise", "ridge", ("noise",), parent="ridge-full"),
    Model("logistic", "logistic", ("driver",)),
    Model("stump", "stump", ("driver",)),
)


def exam_inputs(case):
    rng = np.random.default_rng(SEEDS[case])
    count = DESIGN.fit + DESIGN.calibration + 2 * DESIGN.embargo + DESIGN.folds * DESIGN.test
    cuts = calendar_cuts(date(2024, 1, 2), date(2025, 3, 1))[:count]
    driver = rng.normal(size=count)
    noise = rng.normal(size=count)
    error = rng.normal(scale=.007, size=count)
    regime_break = DESIGN.fit + DESIGN.calibration + 2 * DESIGN.embargo + DESIGN.test
    changes = np.zeros(count)
    for i in range(1, count):
        changes[i] = .8 * changes[i-1] + error[i]
    target = {
        "planted": .025 * driver + error,
        "irrelevant": error,
        "serial_null": changes,
        "regime_break": np.where(np.arange(count) < regime_break, 1, -1) * .025 * driver + error,
        "heavy_tail": .015 * driver + .008 * rng.standard_t(2, size=count),
        "deceptive": error,
    }[case]
    if case == "deceptive":
        # Would reconstruct each outcome exactly if the loader or evaluator
        # admitted a same-session, post-decision receipt.
        driver = target
    rule_votes = RULE.signals(pd.DataFrame({"return_1": (noise - .25) * .01})).tolist()
    panel = {}
    for i, cut in enumerate(cuts):
        deps = (("equity", cuts[max(0, i-1)].day),)
        stamp = cut.decision - 1
        signal = Signal(float(driver[i]), stamp, cut.closed if case == "deceptive" else stamp, deps)
        row = Row({"driver": signal, "copy": Signal(float(driver[i]), stamp, stamp, deps),
                   "noise": Signal(float(noise[i]), stamp, stamp, deps)},
                  Signal(float(rule_votes[i]), stamp, stamp, deps),
                  Signal(float(1 if i < regime_break else -1), stamp, stamp, deps),
                  100.0, 100 * (1 + float(target[i])), cut.closed + 15)
        # The deliberately deceptive report has exactly one invalid column.
        if case == "deceptive":
            row.features["copy"] = Signal(float(noise[i]), stamp, stamp, deps)
        panel[cut.day] = row
    return cuts, panel


def run_exam():
    results = {}
    fixture = sha256(Path(__file__).read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as tmp:
        for case, seed in SEEDS.items():
            cuts, rows = exam_inputs(case)
            # Separate fixture datasets. Shared dates do not imply shared simulated draws.
            path = Path(tmp) / (case + ".sqlite")
            init(path)
            try:
                results[case] = _run(path, cuts, MODELS, DESIGN, "synthetic",
                                     {"exam": EXAM, "fixture": fixture, "scenario": case, "seed": seed, "strategy_rule": RULE.to_dict()},
                                     (("equity", c.day) for c in cuts), rows.__getitem__)
            except ValueError as error:
                if case != "deceptive" or str(error) != "unavailable or unregistered feature":
                    raise
                results[case] = {"status": "rejected", "reason": str(error), "registered_trials": len(MODELS)}
    return {"exam": EXAM, "fixture": fixture, "seeds": SEEDS, "results": results,
            "identity": digest(results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="write the full versioned JSON report")
    args = parser.parse_args()
    text = json.dumps(run_exam(), sort_keys=True, allow_nan=False, indent=2)
    if args.out is not None:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
