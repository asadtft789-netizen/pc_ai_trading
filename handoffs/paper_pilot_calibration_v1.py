"""Locked synthetic conditional-mean e-study. No market or execution authority."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from importlib.metadata import version

import numpy as np

from campaign_calibration import upper_bound
from campaign_statistics import CAMPAIGN_ALPHA
from learning_loop import digest

PROTOCOL = "phoenix-shadow-conditional-e-v1"
SEED, TRIALS, CHUNK = 2026112941, 32_768, 512
LOOKS = (30, 60, 120)
BET = (0.1, 0.25, 0.5)
CELLS = (
    ("global3", (0.5,) * 3, "false"),
    ("global12", (0.5,) * 12, "false"),
    ("one_null12", (0.5,) + (0.8,) * 11, "false"),
    ("mixed12", (0.5,) * 6 + (0.75,) * 6, "false"),
    ("power3", (0.70,) * 3, "power"),
    ("power12", (0.70,) * 12, "power"),
    ("reversal3", (0.85,) * 3, "stress"),
)


def scheduled_p(values):
    if (values.ndim != 3 or values.shape[1] != LOOKS[-1] or not 0 < values.shape[2] <= 12
            or not np.isfinite(values).all() or np.max(np.abs(values)) > 1):
        raise ValueError("a complete, bounded, matched evaluation family is required")
    totals = np.cumsum(values, axis=1)[:, np.array(LOOKS) - 1, :, None]
    bet = np.asarray(BET)
    penalty = np.asarray(LOOKS)[None, :, None, None] * bet**2 / 2
    wealth = np.mean(np.exp(totals * bet - penalty), axis=-1)
    return 1 / np.maximum(1, np.maximum.accumulate(wealth, axis=1))


def reject(p):
    order = np.argsort(p, axis=-1, kind="stable")
    sorted_p = np.take_along_axis(p, order, axis=-1)
    adjusted = np.maximum.accumulate(sorted_p * np.arange(p.shape[-1], 0, -1), axis=-1)
    return np.take_along_axis(adjusted <= CAMPAIGN_ALPHA, np.argsort(order, axis=-1), axis=-1)


def increments(rng, probability, stress):
    n, m = LOOKS[-1], len(probability)
    common = rng.random((CHUNK, n, 1))
    uniforms = np.where(rng.random((CHUNK, n, m)) < .8, common, rng.random((CHUNK, n, m)))
    if stress:
        positive = np.where(np.arange(n) < 60, probability[0], 1 - probability[0])
        return .8 * np.where(uniforms < positive[None, :, None], 1, -1)
    lagged_high = np.concatenate((np.zeros((CHUNK, 1, 1), dtype=bool), common[:, :-1] < .5), axis=1)
    amplitude = np.where(np.arange(n) < 60, .60, .85)[None, :, None] + .15 * lagged_high
    return amplitude * np.where(uniforms < np.asarray(probability), 1, -1)


def run():
    base = Path(__file__).resolve().parent
    files = (base / "PAPER_PILOT_CALIBRATION_PLAN_V1.md", Path(__file__).resolve(),
             base.parent / "campaign_statistics.py", base.parent / "campaign_calibration.py")
    manifest = dict(protocol=PROTOCOL, hashes={item.name: sha256(item.read_bytes()).hexdigest() for item in files},
                    seed=SEED, trials=TRIALS, looks=LOOKS, family_alpha=CAMPAIGN_ALPHA,
                    bet=BET, chunk=CHUNK, cells=CELLS, numpy=version("numpy"))
    tail = .05 / (2 * len(CELLS) * len(LOOKS))
    results = []
    for (name, probability, mode), stream in zip(CELLS, np.random.SeedSequence(SEED).spawn(len(CELLS)), strict=True):
        rng = np.random.Generator(np.random.PCG64(stream))
        counts = np.zeros(len(LOOKS), dtype=np.int64)
        for _ in range(TRIALS // CHUNK):
            rejected = reject(scheduled_p(increments(rng, probability, mode == "stress")))
            if mode == "false":
                event = rejected[:, :, np.asarray(probability) == .5].any(axis=-1)
            elif mode == "power":
                event = rejected.all(axis=-1)
            else:
                event = rejected.any(axis=-1)
            counts += event.sum(axis=0)
        for day, count in zip(LOOKS, map(int, counts), strict=True):
            upper = upper_bound(count, TRIALS, tail)
            lower = 1 - upper_bound(TRIALS - count, TRIALS, tail)
            results.append(dict(cell=name, event=mode, day=day, hits=count, families=TRIALS,
                                rate=count/TRIALS, lower=lower, upper=upper))
    return {"identity": digest(manifest), "manifest": manifest, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(run(), handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
