"""Offline proposal selection. A mock fixture can supply data but cannot perform I/O."""
import math
import threading
import time
from collections import deque
from dataclasses import dataclass

from research_spec import NUMERIC_VERSION, StrategySpec, propose_spec

PROMPT_VERSION = "numeric-proposal-1"
REQUEST_TIMEOUT_MS = 20_000
RETRYABLE = frozenset({"timeout", "unavailable", "rate_limited"})


@dataclass(frozen=True)
class _Response:
    spec: StrategySpec | None = None
    error: str | None = None
    latency_ms: int = 0


def _decode_fixture(data):
    """Freeze a bounded specification or a classified fault. Never retain arbitrary provider text."""
    if type(data) is not dict or not 1 <= len(data) <= 3:
        return _Response(error="invalid_response")
    if data.keys() == {"version", "when"}:
        payload = data
        latency = 0
    else:
        if data.keys() - {"spec", "error", "latency_ms"} or ("spec" in data) == ("error" in data):
            return _Response(error="invalid_response")
        latency = data.get("latency_ms", 0)
        if type(latency) is not int or latency < 0:
            return _Response(error="invalid_response")
        if latency >= REQUEST_TIMEOUT_MS:
            return _Response(error="timeout", latency_ms=REQUEST_TIMEOUT_MS)
        if "error" in data:
            error = data["error"]
            if type(error) is not str or error not in RETRYABLE:
                return _Response(error="invalid_response", latency_ms=latency)
            return _Response(error=error, latency_ms=latency)
        payload = data["spec"]
    try:
        return _Response(spec=StrategySpec.from_dict(payload), latency_ms=latency)
    except (ValueError, TypeError):
        return _Response(error="invalid_response", latency_ms=latency)


class MockProposalProvider:
    """Consumable FIFO of local specifications or fault fixtures, shared safely between lanes.

    Accepts a canonical spec, {"spec": spec, "latency_ms": int}, or
    {"error": "unavailable" | "rate_limited" | "timeout", "latency_ms": int}.
    Latencies are simulated. An exhausted fixture acts as an unavailable provider.
    """
    __slots__ = ("_responses", "_lock")

    def __init__(self, responses):
        if type(responses) not in (tuple, list) or len(responses) > 100:
            raise ValueError("expected up to 100 local response fixtures")
        self._responses = deque(_decode_fixture(data) for data in responses)
        self._lock = threading.Lock()

    def _next(self):
        with self._lock:
            return self._responses.popleft() if self._responses else _Response(error="unavailable")


def select_proposal(lane, variant, provider=None):
    """Return a validated proposal and redacted provenance; all choices use zero remote requests."""
    if type(lane) is not int or lane not in range(5) or type(variant) is not int or variant < 0:
        raise ValueError("invalid lane or search ordinal")
    started = time.monotonic()
    attempts = []
    failure = None
    selected = None
    if type(provider) is MockProposalProvider:
        for attempt in range(2):
            result = provider._next()
            attempts.append({"attempt": attempt + 1, "failure_class": result.error,
                             "simulated_latency_ms": result.latency_ms})
            if result.spec is not None:
                selected = result.spec
                failure = None
                break
            failure = result.error
            if failure not in RETRYABLE:
                break
            if attempt == 0:
                # Reproducible simulated jitter; no wall-time sleeping or provider contact.
                attempts[-1]["simulated_retry_delay_ms"] = 250 + (lane + variant) % 251
    elif provider is not None:
        failure = "unsupported_provider"
    supplied = selected is not None
    if not supplied:
        selected = propose_spec(lane, variant)
    elapsed_ms = math.ceil(1000 * (time.monotonic() - started))
    return selected, {
        "provider": "mock" if supplied else "deterministic",
        "model": "local-fixture-v1" if supplied else "deterministic-numeric-grid-v1",
        "requested_provider": ("none" if provider is None else
                               "mock" if type(provider) is MockProposalProvider else "unsupported"),
        "prompt_version": PROMPT_VERSION, "response_schema": NUMERIC_VERSION,
        "attempts": len(attempts), "attempt_history": attempts, "failure_class": failure,
        "latency_ms": elapsed_ms, "timeout_ms": REQUEST_TIMEOUT_MS, "remote_requests": 0,
        "input_tokens": 0, "output_tokens": 0, "cost_usd": 0,
    }
