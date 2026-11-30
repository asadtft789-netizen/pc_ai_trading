"""Independent arithmetic and feasibility checks for the locked synthetic plan."""
from hashlib import sha256
import json
from math import exp
from pathlib import Path
import unittest

import numpy as np

from campaign_statistics import CAMPAIGN_ALPHA, holm
from handoffs.paper_pilot_calibration_v1 import BET, CELLS, LOOKS, PROTOCOL, TRIALS, reject, scheduled_p
from learning_loop import digest
from statistical_release import RELEASED_PROTOCOLS


class ConditionalMeanStudy(unittest.TestCase):
    def test_independent_explicit_wealth_and_holm(self):
        tape = np.zeros((2, 120, 3))
        tape[0, :60, :] = (1., .2, -.1)
        tape[0, 60:, :] = (-1., .1, .99)
        tape[1, :, :] = (.2, .5, .4)
        computed = scheduled_p(tape)
        decisions = reject(computed)
        family = range(3)
        for replica in range(len(tape)):
            previous = [1.] * len(family)
            for column, date in enumerate(LOOKS):
                for arm in family:
                    total = sum(tape[replica, i, arm] for i in range(date))
                    wealth = sum(exp(x * total - date * x * x / 2) for x in BET) / len(BET)
                    previous[arm] = max(previous[arm], wealth)
                    self.assertAlmostEqual(computed[replica, column, arm], 1 / previous[arm], places=14)
                corrected = holm(family, {arm: {"status": "measured", "p": 1 / previous[arm]} for arm in family})
                self.assertEqual(decisions[replica, column].tolist(),
                                 [corrected[arm] <= CAMPAIGN_ALPHA for arm in family])
        for broken in (tape[:, :-1, :], np.full_like(tape, np.nan), np.full_like(tape, 1.01)):
            with self.assertRaisesRegex(ValueError, "complete, bounded"):
                scheduled_p(broken)

    def test_archived_study_has_every_registered_row_and_keeps_hold(self):
        folder = Path(__file__).resolve().parent / "handoffs"
        result = json.loads((folder / "PAPER_PILOT_CALIBRATION_RESULTS_V1.json").read_text())
        manifest = result["manifest"]
        self.assertEqual(result["identity"], digest(manifest))
        self.assertEqual(manifest["protocol"], PROTOCOL)
        for name, expected in manifest["hashes"].items():
            path = folder / name
            if not path.exists():
                path = folder.parent / name
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), expected)
        rows = result["results"]
        self.assertEqual([(r["cell"], r["day"]) for r in rows], [(name, day) for name, _, _ in CELLS for day in LOOKS])
        for item in rows:
            self.assertEqual(item["families"], TRIALS)
            self.assertEqual(item["rate"], item["hits"] / TRIALS)
            self.assertLessEqual(item["lower"], item["rate"])
            self.assertLessEqual(item["rate"], item["upper"])
        zero = next(r for r in rows if r["hits"] == 0)
        self.assertAlmostEqual(zero["upper"], 1 - (.05 / (2 * len(rows))) ** (1 / TRIALS))
        self.assertTrue(any(r["upper"] < .8 for r in rows if r["event"] == "power" and r["day"] == 120))
        self.assertEqual(RELEASED_PROTOCOLS, frozenset())
