"""Verify independent legacy-quarantine invariants against the owner modules."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from adaptive_research import meta
from experiment_store import ExperimentIntegrityError, append
import legacy_research
from paper_store import SCHEMA, db, init
from research_diagnostics import KIND, questions, stage_questions
from research_memory import install_memory, retrieve
from research_report import render, snapshot
from statistical_evidence import _identity
from statistical_release import RELEASED_PROTOCOLS

STAMP = "2024-11-05T20:00:00+00:00"
SCOPE = "trend_up"


class LegacyDiagnosticsReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "old.sqlite"
        self.research = init(self.root / "research.sqlite", role="research")
        self.supervisor = init(self.root / "supervisor.sqlite", role="supervisor")
        with closing(sqlite3.connect(self.source)) as c:
            with c:
                c.executescript(SCHEMA)
                c.execute("INSERT INTO meta VALUES('schema', 'hourly-paper-1')")
                for ident, metrics in (("low", '{"total_trades":5,"pnl":-1}'),
                                       ("false-win", '{"total_trades":999,"pnl":123456}'),
                                       ("damaged", '{"total_trades":1,"pnl":7,"pnl":0}')):
                    c.execute("""INSERT INTO strategies VALUES(?,?,?, '["volume"]', NULL, 0,
                                  'retired', ?, ?)""", (ident, ident, "raise RuntimeError('legacy source is inert')",
                                                       SCOPE, STAMP))
                    c.execute("INSERT INTO trials VALUES(?, ?, 'development_validation', ?)", (ident, STAMP, metrics))
                c.execute("INSERT INTO reflections VALUES('n','legacy','guaranteed alpha at 99% confidence',?)", (STAMP,))
        with db(self.research, True) as c:
            install_memory(c)

    def test_contradictory_or_malformed_history_creates_questions_only(self):
        original = self.source.read_bytes()
        archive = legacy_research.import_archive(self.source, self.root / "diag.json")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(archive["findings"]["malformed_or_unknown_trials"], 1)
        self.assertEqual(archive["findings"]["conflicting_metrics"], 1)
        self.assertEqual(archive["findings"]["insufficient_sample"], 1)
        with db(self.research) as c:
            before = meta(c, "historical", SCOPE)
        added = stage_questions(self.research, archive, "historical", SCOPE)["staged"]
        self.assertTrue(added)
        self.assertFalse(stage_questions(self.research, archive, "historical", SCOPE)["staged"])
        with self.assertRaisesRegex(ValueError, "research-only"):
            stage_questions(self.supervisor, archive, "historical", SCOPE)
        with db(self.research) as c:
            kinds = {row[0] for row in c.execute("SELECT DISTINCT kind FROM experiment_records")}
            self.assertEqual(kinds, {KIND})
            self.assertEqual(meta(c, "historical", SCOPE), before)
            self.assertEqual(retrieve(c, "historical", SCOPE), [])
            self.assertEqual(questions(c, "historical", "trend_down"), [])
            result = snapshot(c, "historical", SCOPE)
            self.assertEqual(result["claims"], [])
            self.assertTrue(result["diagnostics"])
            self.assertNotIn("guaranteed alpha", render(result))
            with self.assertRaisesRegex(ExperimentIntegrityError, "unregistered certificate"):
                _identity(c, added[0])
        self.assertFalse(RELEASED_PROTOCOLS)

    def test_completed_diagnostic_question_is_not_new_information_on_overlap(self):
        archive = legacy_research.import_archive(self.source, self.root / "diag.json")
        stage_questions(self.research, archive, "historical", SCOPE)
        old = {"start": "2025-02-01T00:00Z", "end": "2025-03-01T00:00Z"}
        with db(self.research, True) as c:
            first, *_ = questions(c, "historical", SCOPE)
            append(c, "exploratory_registration", "observed-earlier", {
                "origin": "historical", "scope": SCOPE, "protocol": old,
                "context": {"question": {"finding": first["finding"]}}, "input_id": "older",
            })
            overlap = {"start": "2025-02-28T00:00Z", "end": "2025-04-01T00:00Z", "input_id": "overlap"}
            disjoint = dict(overlap, start="2025-03-02T00:00Z", input_id="new")
            self.assertNotIn(first["id"], {q["id"] for q in questions(c, "historical", SCOPE, overlap)})
            self.assertIn(first["id"], {q["id"] for q in questions(c, "historical", SCOPE, disjoint)})
            self.assertEqual(retrieve(c, "historical", SCOPE), [])


if __name__ == "__main__":
    unittest.main()
