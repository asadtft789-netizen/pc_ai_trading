"""Bounded, evidence-based learning alerts independent of process heartbeat."""
from datetime import datetime, timedelta, timezone
import json
import math

from paper_store import get, put
from review_progress import review_marks

ALERTS = frozenset(("learning_memory_empty", "learning_consumer_stalled", "learning_candidates_repeated",
                    "learning_data_damaged", "learning_regime_inactive"))
WATCHED = ("closed_campaigns", "experience", "director")
REGIMES = frozenset(("trend_up", "trend_down", "range_quiet", "vol_expansion"))


def observe(c, cut, regime, symbols, *, at=None):
    """Advance only on a newly classified available observation interval."""
    if regime not in REGIMES:
        return
    value = json.loads(get(c, "research_expected_review", "{}"))
    if cut <= value.get("cut", ""):
        return
    put(c, "research_expected_review", json.dumps({
        "cut": cut, "regime": regime, "symbols": sorted(set(symbols))[:16],
        "received_wall": at if at is not None else datetime.now(timezone.utc).timestamp(),
    }))


def table(c, name):
    return c.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone()


def finite_time(value):
    return value if type(value) in (float, int) and math.isfinite(value) else 0


def evaluate(c, learning, consumers, scopes, *, now=None):
    if get(c, "state_role") != "research":
        return []
    at = datetime.now(timezone.utc).timestamp() if now is None else now
    expected = json.loads(get(c, "research_expected_review", "{}"))
    codes = []
    if (learning.get("state") == "recovery_required" or learning.get("missing_batch", 0)
            or learning.get("features_unavailable", 0)):
        codes.append("learning_data_damaged")
    cut = expected.get("cut")
    regime = expected.get("regime")
    symbols = expected.get("symbols", [])
    if not cut or regime not in REGIMES or not symbols:
        return codes

    # Only consider damage near the observed market opportunity, not an old
    # quarantined row from an unrelated session or instrument.
    first = (datetime.fromisoformat(cut) - timedelta(days=7)).isoformat()
    recent_damage = any(c.execute("""SELECT 1 FROM bar_quarantine WHERE symbol=? AND t BETWEEN ? AND ? LIMIT 1""",
                                  (symbol, first, cut)).fetchone() for symbol in symbols)
    if recent_damage and "learning_data_damaged" not in codes:
        codes.append("learning_data_damaged")
    received = finite_time(expected.get("received_wall"))
    finished = get(c, "research_completed_review_tick") == cut
    if received and (finished or at - received >= 90):
        if (not table(c, "research_evidence") or not c.execute("""SELECT 1 FROM research_evidence
                WHERE kind IN ('experiment','win','loss','abstention','rejection','degradation') LIMIT 1""").fetchone()):
            codes.append("learning_memory_empty")
        director = scopes.get("director") or {}
        stale = any(finite_time(consumers.get(name, {}).get("last_completed_at")) < received for name in WATCHED)
        if stale or (isinstance(director, dict) and director.get("state") == "waiting"):
            codes.append("learning_consumer_stalled")
        marks = review_marks(c, regime)
        if any(marks.get(symbol, "") < cut for symbol in symbols):
            codes.append("learning_regime_inactive")
    if table(c, "director_proposals"):
        duplicates = c.execute("""SELECT count(*),count(DISTINCT p.batch)
            FROM (SELECT id FROM director_batches WHERE scope=? ORDER BY rowid DESC LIMIT 5) b
            JOIN director_proposals p ON p.batch=b.id JOIN research_candidate_slots s ON s.id=p.slot
            WHERE s.state='duplicate'""", (regime,)).fetchone()
        if duplicates[0] >= 3 and duplicates[1] >= 2:
            codes.append("learning_candidates_repeated")
    return codes
