"""Independent read of the published Agent 2 simulator and delivery interface."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from discovery_claims import FillFact, PairedFact, closed_episode, matched_contrast
from experience_replay import (Arm, FeatureSample, ReplayAssumptions, ReplayTape, ReplayTick,
                               read_evidence, read_manifest, run_replay)
from learning_loop import digest
from portfolio_events import Quote
from portfolio_lineage import SourceStamp
from research_spec import StrategySpec

OPEN = datetime(2025, 3, 11, 13, 30, tzinfo=timezone.utc)
CLOSE, CUT = OPEN + timedelta(hours=6.5), OPEN + timedelta(hours=1)
STRATEGY = StrategySpec({"feature": "flag_trend", "op": "eq", "value": True})
ARMS = (Arm("a-model", STRATEGY.to_dict()), Arm("cash", None))
COSTS = ReplayAssumptions(slippage_bps=D(10), fee_per_order=D(".001"), fee_bps=D(5))


def tick(n, bid=None, ask=None, *, cut=False, feature=False):
    at = CUT + timedelta(seconds=n)
    quotes = () if bid is None else ((Quote("AAPL", at, D(bid), D(ask)),
                                     SourceStamp("quotes", n, at, at, "synthetic")),)
    features = () if not feature else (
        FeatureSample("AAPL", OPEN, CUT, D("1"), (("flag_trend", True),),
                      SourceStamp("features", 1, CUT, at, "synthetic")),
    )
    return ReplayTick(at, OPEN, CLOSE, quotes, features, CUT if cut else None)


def tape(*ticks):
    return ReplayTape("synthetic", "review-fixture/1", "boolean-fixture/1", ("AAPL",), ticks)


class PublishedExperienceReplay(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "experience.sqlite"

    def test_attribution_costs_missing_marks_and_paired_delivery(self):
        observations = tape(tick(1, "99.80", "99.90", cut=True, feature=True), tick(2, "99.80", "99.90"),
                            tick(3), tick(4, "94", "94.10"), tick(5, "94", "94.10"))
        marked = run_replay(self.path, observations, ARMS, COSTS, through=1)["arms"]["a-model"]
        # The buy rounds up to $100.00 for .010 shares. Fee = .001 + 5 bps of $1.
        self.assertEqual(D(marked["position_qty"]), D(".010"))
        self.assertEqual(D(marked["cash"]), D("8.9985"))
        self.assertEqual(D(marked["equity"]), D("9.9965"))  # $8.9985 + .010 * $99.80
        missing = run_replay(self.path, observations, ARMS, COSTS, through=2)["arms"]["a-model"]
        self.assertIsNone(missing["equity"])
        closed = run_replay(self.path, observations, ARMS, COSTS)
        packets = read_evidence(self.path, closed["id"])
        self.assertEqual(packets, read_evidence(self.path, closed["id"]))
        self.assertEqual([row["sequence"] for row in packets], [1, 2, 3])
        self.assertTrue(all(row["body_hash"] == digest(row["body"]) for row in packets))
        candidate = next(row["body"] for row in packets if row["body"].get("arm") == "a-model")
        cash = next(row["body"] for row in packets if row["body"].get("arm") == "cash")
        pair = next(row["body"] for row in packets if row["body"]["kind"] == "paired/v2")
        fills = [FillFact(row["fill_id"], row["side"], D(row["qty"]), D(row["price"]), D(row["estimated_fee"]))
                 for row in candidate["execution"] if "fill_id" in row]
        # The delayed sell rounds down to $93.90. Fee = $.0014695.
        self.assertEqual([(f.side, f.price) for f in fills], [("buy", D("100")), ("sell", D("93.90"))])
        self.assertEqual(closed_episode(fills),
                         {"gross": D("-.061"), "fees": D(".0029695"), "net": D("-.0639695")})
        self.assertEqual(D(candidate["net_usd"]), D("-.0639695"))
        self.assertEqual(D(candidate["costs"]["estimated_fees"]), D(".0029695"))
        self.assertEqual(D(candidate["costs"]["spread_vs_mid"]), D(".001"))
        self.assertEqual(D(candidate["costs"]["slippage"]), D(".002"))
        self.assertEqual(D(closed["arms"]["a-model"]["equity"]), D("9.9360305"))
        self.assertIsNone(next(p["bid"] for p in candidate["path"] if p["status"] == "missing"))
        self.assertEqual((pair["left_episode"], pair["right_episode"]), (candidate["id"], cash["id"]))
        manifest = read_manifest(self.path, closed["id"])
        items = [PairedFact(e["id"], e["arm"], e["opportunity_id"], manifest["tape"],
                            digest(manifest["assumptions"]), manifest["origin"], D(e["net_usd"]))
                 for e in (candidate, cash)]
        self.assertEqual(matched_contrast(*items), D(pair["left_minus_right_usd"]))
        self.assertEqual(run_replay(self.path, observations, ARMS, COSTS), closed)

    def test_late_feature_delivery_cannot_rewrite_decision_or_establish_pair(self):
        observations = tape(tick(1, "99.80", "99.90", cut=True), tick(2, "99.80", "99.90", feature=True),
                            tick(3, "99.80", "99.90"))
        closed = run_replay(self.path, observations, ARMS, COSTS)
        packets = read_evidence(self.path, closed["id"])
        e = next(row["body"] for row in packets if row["body"].get("arm") == "a-model")
        pair = next(row["body"] for row in packets if row["body"]["kind"] == "paired/v2")
        self.assertEqual((e["decision_reason"], e["execution"]), ("missing_features", []))
        self.assertIsNone(e["evidence"]["feature"])
        self.assertEqual(pair["completeness"], "inconclusive")
        self.assertIsNone(pair["left_minus_right_usd"])


if __name__ == "__main__":
    unittest.main()
