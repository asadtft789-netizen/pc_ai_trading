"""Independent scientific and observation-boundary acceptance at V2.1 closeout."""
from dataclasses import replace
from decimal import Decimal
from io import BytesIO
from math import fsum
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from config import PAPER_ORIGIN
from discovery_exam import DESIGN, MODELS, exam_inputs
from discovery_validation import _analyze
from paper_gateway import AlpacaPaper, PaperObservationOnly
from statistical_release import BLOCKER, RELEASED_PROTOCOLS, released


class ScientificAcceptance(unittest.TestCase):
    def test_purge_training_and_calibration_and_score_on_matched_days(self):
        cuts, fixture = exam_inputs("planted")
        rows = [fixture[cut.day] for cut in cuts]
        calibration_start = DESIGN.fit + DESIGN.embargo
        test_start = calibration_start + DESIGN.calibration + DESIGN.embargo
        rows[0] = replace(rows[0], label_available=cuts[calibration_start].decision)
        rows[calibration_start] = replace(rows[calibration_start], label_available=cuts[test_start].decision)
        rows[test_start] = replace(rows[test_start], opening=None, closing=None, label_available=None)
        rows[test_start + 1] = replace(rows[test_start + 1], rule=None)
        (model,) = [candidate for candidate in MODELS if candidate.kind == "logistic"]
        runs, _ = _analyze(cuts, rows, (model,), DESIGN)
        trial = runs[model.name]
        fold = trial["folds"][0]
        self.assertNotIn(cuts[0].day, fold["fit_sessions"])
        self.assertNotIn(cuts[calibration_start].day, fold["calibration_sessions"])
        self.assertEqual(trial["forecast"]["scored"], 119)

        # Direct target and loss arithmetic on exactly the matched session IDs.
        matched = [row for row in trial["records"] if row["rule"] is not None
                   and row["prediction"] is not None and row["actual"] is not None]
        self.assertEqual(len(matched), 118)
        observed = trial["forecast"]["matched"]["rule"]
        self.assertEqual(observed["sessions"], 118)
        labels = {r["day"]: int(fixture[r["day"]].closing > fixture[r["day"]].opening)
                  for r in matched}
        self.assertAlmostEqual(observed["model"]["brier"],
                               fsum((r["prediction"] - labels[r["day"]]) ** 2 for r in matched) / 118)
        self.assertAlmostEqual(observed["baseline"]["brier"],
                               fsum(((.75 if r["rule_long"] else .25) - labels[r["day"]]) ** 2
                                    for r in matched) / 118)
        self.assertEqual(sum(bin["sessions"] for bin in trial["forecast"]["calibration"]), 119)

        # First-fold test outcomes arrive after that fold was fit and calibrated.
        future = list(rows)
        for i in range(test_start, test_start + DESIGN.test):
            future[i] = replace(future[i], opening=100., closing=98.,
                                label_available=cuts[i].closed + 1)
        altered, _ = _analyze(cuts, future, (model,), DESIGN)
        audited = altered[model.name]
        self.assertEqual(audited["folds"][0]["parameters"], fold["parameters"])
        self.assertEqual([r["prediction"] for r in audited["records"][:DESIGN.test]],
                         [r["prediction"] for r in trial["records"][:DESIGN.test]])

    def test_release_hold_and_actual_gateway_wire_methods(self):
        self.assertEqual(RELEASED_PROTOCOLS, frozenset())
        self.assertEqual(BLOCKER, "F16_statistical_calibration_release_hold")
        self.assertFalse(released({"test": "plausible replacement"}))
        gateway = AlpacaPaper(SimpleNamespace(alpaca=SimpleNamespace(is_paper=True,
                                                                     api_key="fixture", api_secret="fixture")))
        outgoing = []

        def send(request, timeout):
            url = urlsplit(request.full_url)
            outgoing.append((request.get_method(), url.netloc, url.path))
            return BytesIO(b"[]")

        with patch("paper_gateway.build_opener", return_value=SimpleNamespace(open=send)):
            self.assertEqual(gateway.get_active_orders(), [])
            with self.assertRaises(ValueError):
                gateway._get("https://api.alpaca.markets", "/v2/orders")
            with self.assertRaises(ValueError):
                gateway._get(PAPER_ORIGIN, "/unknown")
            with self.assertRaises(PaperObservationOnly):
                gateway.submit("order", "AAPL", "buy", Decimal("0.01"))
        self.assertFalse(gateway.orders_enabled)
        self.assertEqual(outgoing, [("GET", "paper-api.alpaca.markets", "/v2/orders")])
