"""Recovery proof checks with externally anchored, disposable fixture heads."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiment_store import append
from learning_loop import digest
from paper_store import db, init
from sqlite_snapshot import copy_verified
from statistical_recovery import CommitLink, CoverageHead, experiment_state_digest, verify_coverage


def next_commit(head, transaction, state):
    link = CommitLink(head.sequence + 1, head.tip, digest(transaction), state)
    tip = digest(["phoenix-statistical-commit-v1", head.stream, head.ledger, head.generation,
                  link.sequence, link.previous, link.transaction, state])
    return link, replace(head, sequence=link.sequence, tip=tip, state_digest=state)


class StatisticalRecovery(unittest.TestCase):
    def test_valid_old_snapshot_omits_later_consumption_and_budget(self):
        with TemporaryDirectory() as work:
            path = init(Path(work)/"ledger.sqlite")
            with db(path) as c:
                anchor = CoverageHead("experiment", "fixture-ledger", 7, 0, digest("genesis"),
                                      experiment_state_digest(c))
            snapshot = copy_verified(path,Path(work)/"old.sqlite")

            with db(path,True) as c:
                append(c,"consumption","equity/2026-01-05",{"dataset":"fixture","family":"seen"})
                consumed = experiment_state_digest(c)
            first, head = next_commit(anchor,"holdout exposure",consumed)
            with db(path,True) as c:
                append(c,"budget","2026/1",{"campaign":"unrefunded fixture"})
                append(c,"decision","fixture",{"certificates":{"candidate":"certificate"}})
                append(c,"certificate","certificate",{"status":"inconclusive"})
                complete = experiment_state_digest(c)
            second, terminal = next_commit(head,"more committed facts",complete)

            with db(snapshot) as c:
                old = experiment_state_digest(c)
            self.assertEqual(old,anchor.state_digest)
            with self.assertRaisesRegex(ValueError,"unknown"):
                verify_coverage(old,anchor,None,[])
            with self.assertRaisesRegex(ValueError,"projection"):
                verify_coverage(old,anchor,terminal,[first,second])

            recovered = copy_verified(path,Path(work)/"complete.sqlite")
            with db(recovered) as c:
                verify_coverage(experiment_state_digest(c),anchor,terminal,[first,second])

    def test_missing_reordered_duplicated_altered_events_and_stale_epoch(self):
        anchor = CoverageHead("authorization","authority-fixture",9,10,digest("prior"),digest("pending"))
        first, intermediate = next_commit(anchor,"route and consume certificate",digest("consumed"))
        second, terminal = next_commit(intermediate,"retire owner authority",digest("retired"))
        verify_coverage(terminal.state_digest,anchor,terminal,[first,second])
        for bad in ([first], [second,first], [first,first,second],
                    [replace(first,state_digest=digest("changed")),second]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                verify_coverage(terminal.state_digest,anchor,terminal,bad)
        with self.assertRaisesRegex(ValueError,"duplicate"):
            verify_coverage(terminal.state_digest,anchor,terminal,
                            [first,replace(second,transaction=first.transaction)])
        with self.assertRaisesRegex(ValueError,"authority"):
            verify_coverage(terminal.state_digest,anchor,replace(terminal,generation=10),[first,second])
        with self.assertRaisesRegex(ValueError,"projection"):
            verify_coverage(intermediate.state_digest,anchor,terminal,[first,second])

    def test_surviving_authority_projection_detects_validly_rehashed_altered_row(self):
        with TemporaryDirectory() as work:
            source = init(Path(work)/"source.sqlite")
            restored = init(Path(work)/"restored.sqlite")
            for path, body in [(source,{"status":"inconclusive"}),(restored,{"status":"eligible"})]:
                with db(path,True) as c:
                    append(c,"decision","same-id",body)
            with db(source) as c:
                terminal = CoverageHead("experiment","fixture-ledger",3,1,digest("terminal"),
                                        experiment_state_digest(c))
            with db(restored) as c, self.assertRaisesRegex(ValueError,"projection"):
                verify_coverage(experiment_state_digest(c),terminal,terminal,[])
