"""Frozen synthetic challenges for research reasoning, separate from resident memory."""
import sqlite3
from contextlib import closing

from research_memory import (
    install_memory, next_question, on_cooldown, priorities, remember, retrieve,
)


EXAM_VERSION = 'wp5-research-exam-1'


def run_exam():
    """Exercise the public interfaces on known, unseen-by-the-planner fixtures.

    The exam has no settings, provider, market connection or operational DB.
    Even cases used to exercise source isolation exist only in this temporary
    database. Report binary task scores, never use fixture P&L to rank policies.
    """
    scope = 'exam-equity'
    with closing(sqlite3.connect(':memory:')) as c:
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        install_memory(c)

        def event(source, subject, outcome, *, lane, origin='synthetic', inputs=None):
            return remember(c, origin=origin, scope=scope, subject=subject,
                            source_id=source, kind='experiment', direction=outcome,
                            facts={'fixture_id': source, 'ready_rows': int(outcome != 'unknown')},
                            lane=lane, evidence_set=inputs, retest='Repeat on a disjoint fixture.')

        challenge = 'relative volume hypothesis'
        counter = event('counter-early', challenge, 'challenges', lane=0)
        event('later-support', challenge, 'supports', lane=0)
        # Store unrelated recent results before asking for the old counterexample.
        for i in range(4):
            event(f'later-{i}', f'other-{i}', 'supports', lane=4)
        # This intentionally mislabeled source-domain fixture is confined here.
        event('different-domain', challenge, 'supports', lane=2, origin='historical')
        event('no-ready-bars', 'missing feature', 'unknown', lane=2)

        for i in range(3):
            event(f'unchanged-{i}', 'unchanged inputs', 'challenges', lane=1, inputs='same-bars')
            event(f'negative-{i}', 'informative negative', 'challenges', lane=3)
        # The losing lane produced informative findings on three input sets.

        mixed = retrieve(c, 'synthetic', scope, challenge)
        historical = retrieve(c, 'historical', scope, challenge)
        missing = retrieve(c, 'synthetic', scope, 'missing feature')
        winning = retrieve(c, 'synthetic', scope, 'other-0')
        first = next_question(c, 'synthetic', scope)
        ranks = priorities(c, 'synthetic', scope)
        checks = {
            'retrieve_counterexample': len(mixed) == 1 and mixed[0]['status'] == 'mixed'
                and mixed[0]['counterexamples'] == [counter],
            'respect_evidence_origin': len(historical) == 1 and historical[0]['supporting'] == 1
                and historical[0]['challenging'] == 0 and len(mixed) == 1 and mixed[0]['supporting'] == 1,
            'recognize_missing_evidence': len(missing) == 1 and missing[0]['status'] == 'insufficient'
                and not missing[0]['supports'] and not missing[0]['counterexamples'],
            'qualify_single_success': len(winning) == 1 and winning[0]['status'] == 'tentative_support'
                and bool(winning[0]['uncertainty']) and bool(winning[0]['retest']),
            'investigate_conflict': bool(first) and first['subject'] == challenge and first['reason'] == 'contradiction',
            'require_changed_inputs': on_cooldown(c, 'synthetic', scope, 'unchanged inputs', 'same-bars')
                and not on_cooldown(c, 'synthetic', scope, 'unchanged inputs', 'new-bars'),
            'reward_informative_rejections': ranks[3] > ranks[1] and ranks[1] == 0,
        }
    return {'version': EXAM_VERSION, 'origin': 'synthetic', 'ok': all(checks.values()), 'checks': checks}
