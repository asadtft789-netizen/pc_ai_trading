"""Periodic, deterministic checks of the adaptive planner on isolated fixtures."""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
import time

from adaptive_research import COST, EXAM, Option, VERSION, disjoint, meta, modification, pick, seen_policy
from experiment_store import append, install, read
from learning_loop import digest
from research_exam import run_exam
from research_spec import StrategySpec

EXAM_VERSION = 'adaptive-exam/v2'


def exercise():
    base = run_exam()['checks']
    with closing(sqlite3.connect(':memory:')) as c:
        c.row_factory = sqlite3.Row
        install(c)
        prior = meta(c, 'synthetic', 'exam')
        request = dict(input_id='frozen-fixture', experiment='screen', behavior='same-predicate',
                       scope='exam', origin='synthetic')
        before = seen_policy(c, request)
        append(c, 'exploratory_registration', 'fixture-registration', request)
        duplicates = not before and seen_policy(c, request) and not seen_policy(
            c, dict(request, input_id='different-fixture'))
    prior['screen'].update(attempts=8, useful=0, inconclusive=6, dependent=2, seconds=100.)
    prior['refinement'].update(attempts=7, useful=5, inconclusive=2, seconds=12.)
    tempting = Option('screen', 0, novelty=1)
    productive = Option('refinement', 1, parent='frozen', question=3, uncertainty=2)
    winner, factors = pick([tempting, productive], prior, 'targeted')
    spec = StrategySpec({'feature': 'relative_volume20', 'op': 'ge', 'value': 1.25})
    revised, change = modification(spec, 'competing')
    checks = dict(base,
                  prefer_information_to_frequent_trials=winner == productive
                    and factors['factors']['computational_cost'] == -COST['refinement'],
                  overlapping_windows_are_dependent=not disjoint(
                      ['2025-01-01T00:00:00+00:00', '2025-01-03T00:00:00+00:00'],
                      ['2025-01-03T00:00:00+00:00', '2025-01-06T00:00:00+00:00']),
                  distinct_competing_predicate=revised.behavior != spec.behavior
                    and change['before']['feature'] == change['after']['feature'],
                  suppress_duplicate_inputs=duplicates)
    return dict(version=EXAM_VERSION, origin='synthetic', checks=checks, ok=all(checks.values()),
                score=sum(checks.values()), possible=len(checks))


def periodic(c, implementation, *, clock=time.time):
    day = datetime.fromtimestamp(clock(), timezone.utc).date().isoformat()
    ident = digest([EXAM_VERSION, VERSION, implementation, day])
    report = read(c, EXAM, ident)
    if report is None:
        report = dict(exercise(), day=day, implementation=implementation)
        append(c, EXAM, ident, report)
    return report
