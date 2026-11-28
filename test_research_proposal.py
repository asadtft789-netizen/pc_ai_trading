import json
import unittest
from concurrent.futures import ThreadPoolExecutor

from research_proposal import MockProposalProvider, select_proposal
from research_spec import NUMERIC_VERSION, propose_spec


class ProposalSelectionTests(unittest.TestCase):
    def test_default_and_unsupported_providers_have_no_remote_calls(self):
        class ForbiddenAdapter:
            def propose(self, *args):
                raise AssertionError("research may not call arbitrary providers")

        for adapter, reason in ((None, None), (ForbiddenAdapter(), "unsupported_provider")):
            spec, trace = select_proposal(4, 0, adapter)
            self.assertEqual(spec, propose_spec(4, 0))
            self.assertEqual(trace["failure_class"], reason)
            self.assertEqual(trace["remote_requests"], 0)
            self.assertEqual(trace["cost_usd"], 0)
            self.assertEqual(trace["attempts"], 0)
            self.assertTrue(trace["prompt_version"])
            self.assertEqual(trace["response_schema"], NUMERIC_VERSION)

    def test_timeout_and_recovery_have_bounded_attributed_attempts(self):
        expected = propose_spec(1, 5)
        payload = expected.to_dict()
        provider = MockProposalProvider([{"spec": payload, "latency_ms": 25000}, payload])
        payload["when"].clear()
        spec, trace = select_proposal(0, 0, provider)
        self.assertEqual(spec, expected)
        self.assertEqual(trace["provider"], "mock")
        self.assertEqual(trace["attempts"], 2)
        self.assertEqual(trace["attempt_history"][0]["failure_class"], "timeout")
        self.assertEqual(trace["attempt_history"][0]["simulated_latency_ms"], 20000)
        self.assertLessEqual(trace["attempt_history"][0]["simulated_retry_delay_ms"], 500)
        self.assertIsNone(trace["failure_class"])
        self.assertEqual((trace["input_tokens"], trace["output_tokens"], trace["cost_usd"]), (0, 0, 0))

    def test_permanent_failure_outage_and_rate_limit_fall_back(self):
        expected = propose_spec(3, 2)
        for fixtures, reason, attempts in (
                ([{"spec": {"private": "untrusted value"}}], "invalid_response", 1),
                ([{"error": "rate_limited"}] * 3, "rate_limited", 2),
                ([], "unavailable", 2)):
            with self.subTest(reason=reason):
                spec, trace = select_proposal(3, 2, MockProposalProvider(fixtures))
                self.assertEqual(spec, expected)
                self.assertEqual(trace["provider"], "deterministic")
                self.assertEqual(trace["requested_provider"], "mock")
                self.assertEqual(trace["failure_class"], reason)
                self.assertEqual(trace["attempts"], attempts)
                self.assertNotIn("untrusted value", json.dumps(trace))
        with self.assertRaises(ValueError):
            MockProposalProvider([{}] * 101)

    def test_concurrent_local_responses_are_consumed_once(self):
        proposals = [propose_spec(1, k) for k in range(5)]
        provider = MockProposalProvider([p.to_dict() for p in proposals])
        with ThreadPoolExecutor(max_workers=2) as pool:
            outputs = list(pool.map(lambda n: select_proposal(0, n, provider), range(5)))
        self.assertEqual({p.identity for p in proposals}, {p.identity for p, _ in outputs})
        self.assertTrue(all(trace["attempts"] == 1 for _, trace in outputs))
