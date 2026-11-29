"""Independent arithmetic and limits on conclusions from replayed evidence."""
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from discovery_claims import (PAIR_CLAIM_V2, Citation, FillFact, PairedFact, audit_episode, audit_pair,
                              check_conclusion, closed_episode, matched_contrast)
from experiment_store import append
from learning_loop import digest
from paper_store import db, init
from research_memory import install_memory, remember, retrieve
from research_outcomes import _episode


class EpisodeAttributionTests(unittest.TestCase):
    def setUp(self):
        # 0.01 * 100 is $1. The exits recover $0.44 and $0.588.
        self.fills = (FillFact("buy", "buy", D(".010"), D("100"), D(".006")),
                      FillFact("sell1", "sell", D(".004"), D("110"), D(".003")),
                      FillFact("sell2", "sell", D(".006"), D("98"), D(".002")))

    def test_decimal_accounting_and_invalid_attribution(self):
        expected = {"gross": D(".028"), "fees": D(".011"), "net": D(".017")}
        self.assertEqual(closed_episode(self.fills), expected)
        missing = (*self.fills[:2], replace(self.fills[2], fee=None))
        self.assertEqual(closed_episode(missing), {"gross": D(".028"), "fees": None, "net": None})
        for invalid in (self.fills[1:], self.fills[:2], (*self.fills, self.fills[0])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                closed_episode(invalid)

    def test_real_base_episode_attribution_against_independent_values(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = init(Path(tmp.name) / "research.sqlite", role="research")
        owner = dict(lot_id="lot-a", strategy_id="strategy-a", symbol="AAPL")
        facts = dict(owner, fill_ids=[f.identity for f in self.fills], gross_usd="0.028")
        with db(path, True) as c:
            for fill in self.fills:
                append(c, "supervisor_outcome_fill", digest(["fixture", fill.identity]),
                       {"facts": dict(owner, side=fill.side, quantity=str(fill.quantity), price=str(fill.price))})
            result = _episode(c, "fixture", facts)
            self.assertIsNone(result["confirmed_fees_usd"])
            self.assertIsNone(result["net_usd"])
            for fill in self.fills:
                append(c, "supervisor_outcome_fee", digest(["fixture", "fee", fill.identity]),
                       {"stream": "fixture", "facts": {"event_id": "fee-" + fill.identity, "fill_id": fill.identity,
                                                       "amount_usd": str(fill.fee)}})
            result = _episode(c, "fixture", facts)
            self.assertEqual(D(result["net_usd"]), D(".017"))
            self.assertEqual(D(result["confirmed_fees_usd"]), D(".011"))
            with self.assertRaisesRegex(ValueError, "gross"):
                _episode(c, "fixture", dict(facts, gross_usd="0.029"))
            with self.assertRaisesRegex(ValueError, "ownership"):
                _episode(c, "fixture", dict(facts, lot_id="lot-b"))
            with self.assertRaisesRegex(ValueError, "exits"):
                _episode(c, "fixture", dict(facts, fill_ids=["sell1", "buy", "sell2"]))

    def test_complete_and_inconclusive_replay_cannot_swap_attributed_outcomes(self):
        shared = dict(kind="episode/v2", opportunity_id="cut-a", symbol="AAPL", cut="cut", at="poll", opened="open")
        execution = [{"state": "filled", "fill_id": fill.identity, "side": fill.side, "qty": str(fill.quantity),
                      "price": str(fill.price), "estimated_fee": str(fill.fee)} for fill in self.fills]
        arm = dict(shared, id="arm-episode", arm="arm", complete=True, decision="enter",
                   decision_reason="eligible", outcome="closed", net_usd=".017", execution=execution,
                   costs={"estimated_fees": ".011"})
        cash = dict(shared, id="cash-episode", arm="cash", complete=True, decision="abstain",
                    decision_reason="cash", outcome="no_trade", net_usd="0", execution=[],
                    costs={"estimated_fees": "0"})
        pair = dict(kind="paired/v2", opportunity_id="cut-a", left_episode=arm["id"], right_episode=cash["id"],
                    left_arm="arm", right_arm="cash", left_decision="enter", right_decision="abstain",
                    completeness="observed_simulated_outcomes", left_minus_right_usd=".017", claim=PAIR_CLAIM_V2)
        binding = dict(tape="tape", assumptions="assumptions", origin="synthetic")
        self.assertEqual(audit_pair(pair, arm, cash, **binding), D(".017"))
        with self.assertRaisesRegex(ValueError, "disagrees"):
            audit_episode(dict(arm, costs={"estimated_fees": "0"}))
        with self.assertRaisesRegex(ValueError, "unsupported paired replay claim"):
            audit_pair(dict(pair, claim="proven causal 99%"), arm, cash, **binding)
        unresolved = dict(arm, outcome="unresolved_position", complete=False, net_usd=None)
        self.assertIsNone(audit_episode(unresolved))
        with self.assertRaisesRegex(ValueError, "unresolved"):
            audit_episode(dict(unresolved, net_usd="0"))
        with self.assertRaisesRegex(ValueError, "disagrees"):
            audit_pair(pair, unresolved, cash, **binding)
        inconclusive = dict(pair, completeness="inconclusive", left_minus_right_usd=None)
        self.assertIsNone(audit_pair(inconclusive, unresolved, cash, **binding))

    def test_paired_contrast_requires_matching_inputs_and_resolved_costs(self):
        arm = PairedFact("left", "learned", "cut-a", "tape", "fees-v2", "synthetic", D(".017"))
        cash = replace(arm, identity="right", arm="cash", net=D(0))
        self.assertEqual(matched_contrast(arm, cash), D(".017"))
        self.assertIsNone(matched_contrast(arm, replace(cash, net=None)))
        for changes in ({"opportunity": "cut-b"}, {"common_inputs": "revised"}, {"assumptions": "free"},
                        {"origin": "historical"}, {"identity": "left"}, {"arm": "learned"}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "unmatched"):
                matched_contrast(arm, replace(cash, **changes))


class ConclusionTests(unittest.TestCase):
    def test_causality_inflated_confidence_and_replay_are_rejected(self):
        citations = (Citation("a", "synthetic", "tape-a", "supports"),
                     Citation("b", "synthetic", "tape-a", "supports"),
                     Citation("c", "synthetic", "tape-a", "challenges"),
                     Citation("d", "synthetic", "tape-b", "unknown"))
        baseline = dict(citations=citations, origin="synthetic", claim="descriptive", conclusion="mixed", groups=1)
        self.assertEqual(check_conclusion(**baseline), "mixed")
        for change in ({"claim": "causal"}, {"claim": "confirmed"}, {"confidence": 0.95}, {"groups": 4},
                       {"citations": (*citations, citations[0])}, {"origin": "paper"},
                       {"conclusion": "tentative_support"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_conclusion(**(baseline | change))

    def test_real_base_lesson_is_descriptive_and_retains_counterexample(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = init(Path(tmp.name) / "research.sqlite", role="research")
        common = dict(origin="synthetic", scope="equity", subject="entry_guard", kind="experiment",
                      retest="Check fresh episodes.", evidence_set="same-tape", facts={"return": 0.01})
        with db(path, True) as c:
            install_memory(c)
            a = remember(c, **common, source_id="cut1", direction="supports")
            self.assertEqual(remember(c, **common, source_id="cut1", direction="supports"), a)
            remember(c, **common, source_id="cut2", direction="supports")
            remember(c, **common, source_id="cut3", direction="challenges")
            lesson, = retrieve(c, "synthetic", "equity", "entry_guard")
            self.assertEqual(lesson["supporting"], 2)  # Actual source-row count.
            self.assertFalse(retrieve(c, "paper", "equity"))
            citations = [Citation(r["source_id"], "synthetic", r["evidence_set"], r["direction"])
                         for r in lesson["evidence"]]
            self.assertEqual(check_conclusion(citations=citations, origin="synthetic", claim="descriptive",
                                              conclusion=lesson["status"], groups=1), "mixed")
