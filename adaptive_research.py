"""Versioned research memory and bounded adaptive planning for development."""
from dataclasses import dataclass
from datetime import datetime
import json

from experiment_store import append, needed, read
from learning_loop import digest
from research_spec import FEATURE_REGISTRY, StrategySpec

VERSION = 'phoenix-adaptive-planner/v2'
CLAIM = 'adaptive_hypothesis'
LINK = 'adaptive_relationship'
RECEIPT = 'adaptive_result'
PLAN = 'adaptive_plan'
EXAM = 'adaptive_exam'

# Relative cold-start costs. Observed worker seconds contribute once enough receipts exist.
COST = {'screen': 1, 'refinement': 2, 'competing': 2, 'feature_discovery': 3,
        'feature_competing': 3, 'ablation': 2, 'delay': 3, 'guard_ablation': 2, 'policy_delay': 2}


def records(c, kind, *, origin=None, scope=None, limit=64):
    ids = c.execute("""SELECT id FROM experiment_records WHERE kind=?
        AND (? IS NULL OR json_extract(body,'$.origin')=?)
        AND (? IS NULL OR json_extract(body,'$.scope')=?)
        ORDER BY rowid DESC LIMIT ?""", (kind, origin, origin, scope, scope, limit)).fetchall()
    return [(identity, needed(c, kind, identity)) for identity, in ids]


def _link(c, relation, left, right, origin, scope):
    body = dict(relation=relation, left=list(left), right=list(right), origin=origin, scope=scope)
    append(c, LINK, digest(body), body)


def _leaves(node):
    if 'feature' in node:
        yield node
        return
    key, value = next(iter(node.items()))
    for child in value if key != 'not' else (value,):
        yield from _leaves(child)


def features_of(spec):
    return sorted({leaf['feature'] for leaf in _leaves(spec['when'])})


def modification(spec, action, offset=0):
    """Build exactly one charged intervention, preserving the parent predicate."""
    rule = spec.to_dict()['when']
    leaves = [leaf for leaf in _leaves(rule) if FEATURE_REGISTRY[leaf['feature']].units != 'boolean']
    leaves = [leaf for leaf in leaves if leaf['op'] in ('gt', 'ge', 'lt', 'le')] if action == 'competing' else [
        leaf for leaf in leaves if len(FEATURE_REGISTRY[leaf['feature']].levels) > 1]
    if not leaves:
        return None
    leaf = leaves[offset % len(leaves)]
    before = dict(leaf)
    if action == 'competing':
        leaf['op'] = {'gt': 'le', 'ge': 'lt', 'lt': 'ge', 'le': 'gt'}[leaf['op']]
    else:
        levels = FEATURE_REGISTRY[leaf['feature']].levels
        index = levels.index(leaf['value'])
        neighbors = levels[max(0, index-1):index] + levels[index+1:index+2]
        leaf['value'] = neighbors[(offset // len(leaves)) % len(neighbors)]
    return StrategySpec(rule), dict(before=before, after=dict(leaf))


def _window(request):
    p = request['protocol']
    return [p['start'], p['end']]


def _parse(value):
    return datetime.fromisoformat(value) if value else None


def disjoint(left, right):
    start, end = map(_parse, left)
    other_start, other_end = map(_parse, right)
    return all(t is not None for t in (start, end, other_start, other_end)) and (
        end < other_start or other_end < start)


def hypothesis_relation(request):
    protocol = request['protocol']
    return dict(candidate=request['candidate_id'], comparison=request.get('comparison_id'),
                feature_expression=request.get('discovered_feature', {}).get('identity'),
                execution=protocol['endpoint'], symbols=protocol['symbols'], risk=protocol['risk'],
                planner=VERSION)


def hypothesis_id(request):
    return digest([request['origin'], request['scope'], hypothesis_relation(request)])


def register(c, request):
    """Freeze the claim and provenance in the same transaction as the job."""
    origin, scope = request['origin'], request['scope']
    relation = hypothesis_relation(request)
    ident = hypothesis_id(request)
    body = dict(origin=origin, scope=scope, claim=request['hypothesis'], relation=relation,
                source_identity=ident,
                uncertainty='Exploratory paired simulation with dependent windows and proxy execution.',
                falsification='A ready, matched comparison with a negative incremental result challenges the claim. '
                              'Unknown readiness or insufficient differences leaves the claim unresolved.')
    append(c, CLAIM, ident, body)
    experiment = ('experiment', request['registration_id'])
    strategy = ('strategy', request['candidate_id'])
    _link(c, 'tests', experiment, ('hypothesis', ident), origin, scope)
    _link(c, 'uses_observation', experiment, ('market', request['observation']), origin, scope)
    _link(c, 'evaluates', experiment, strategy, origin, scope)
    for name in features_of(request['spec']):
        _link(c, 'uses_feature', strategy, ('feature', name), origin, scope)
    if relation['feature_expression']:
        _link(c, 'uses_feature', strategy, ('feature', relation['feature_expression']), origin, scope)
    if request.get('comparison_id'):
        _link(c, 'compares', experiment, ('strategy', request['comparison_id']), origin, scope)
    if request.get('parent_hypothesis') and request['experiment'] in ('competing', 'feature_competing'):
        _link(c, 'competes_with', ('hypothesis', ident), ('hypothesis', request['parent_hypothesis']), origin, scope)
    if request.get('parent_job'):
        _link(c, 'follows', experiment, ('experiment', request['parent_job']), origin, scope)
    plan = request['context'].get('selection', {})
    for source in plan.get('sources', []):
        _link(c, 'motivated_by', experiment, ('evidence', source), origin, scope)
    decision = request['context'].get('question')
    if decision:
        kind = 'legacy_diagnostic_question' if decision.get('domain') == 'legacy_diagnostic' else 'question'
        _link(c, 'addresses', experiment, (kind, decision['id']), origin, scope)
    return ident


def outcome(c, job, request, evidence):
    """Record the measured relationship and one terminal meta-learning receipt."""
    result = job['result'] or {}
    origin, scope = request['origin'], request['scope']
    claim = request['hypothesis_id']
    needed(c, CLAIM, claim)
    direction = result.get('direction', 'unknown')
    window = _window(request)
    prior_overlap = c.execute("""SELECT 1 FROM experiment_records WHERE kind=?
        AND json_extract(body,'$.hypothesis_id')=? AND json_extract(body,'$.direction')!='unknown'
        AND julianday(json_extract(body,'$.window[0]')) <= julianday(?)
        AND julianday(json_extract(body,'$.window[1]')) >= julianday(?) LIMIT 1""",
                              (RECEIPT, claim, window[1], window[0])).fetchone()
    informative = direction != 'unknown' and not prior_overlap and all(window)
    # A conflicting measured result matters even when its observations overlap.
    if direction != 'unknown':
        contradicts = c.execute("""SELECT id FROM experiment_records WHERE kind=?
            AND json_extract(body,'$.hypothesis_id')=?
            AND json_extract(body,'$.direction') NOT IN ('unknown',?)
            ORDER BY rowid DESC LIMIT 16""", (RECEIPT, claim, direction)).fetchall()
        for prior_id, in contradicts:
            other = needed(c, RECEIPT, prior_id)
            _link(c, 'conflicts_with', ('evidence', other['evidence_id']), ('evidence', evidence), origin, scope)
    _link(c, direction, ('evidence', evidence), ('hypothesis', claim), origin, scope)
    _link(c, 'produced', ('experiment', job['id']), ('evidence', evidence), origin, scope)
    if direction == 'challenges' or job['state'] != 'completed':
        _link(c, 'exposed_failure', ('experiment', job['id']), ('evidence', evidence), origin, scope)
    active = c.execute("""SELECT sum(max(0,coalesce((SELECT min(f.at) FROM research_job_events f
        WHERE f.job=e.job AND f.attempt=e.attempt AND f.seq>e.seq AND f.state!='running'),e.at)-e.at))
        FROM research_job_events e WHERE e.job=? AND e.state='running'""", (job['id'],)).fetchone()[0]
    append(c, RECEIPT, job['id'], dict(origin=origin, scope=scope, hypothesis_id=claim,
        evidence_id=evidence, source_id=job['id'], candidate_id=request['candidate_id'], lane=job['lane'],
        action=request['experiment'], direction=direction, window=window, informative=informative,
        seconds=round(max(0., min(float(active or 0), 180.)), 4), state=job['state'],
        reason=result.get('reason') or job.get('reason'), uncertainty=result.get('uncertainty'),
        falsification=needed(c, CLAIM, claim)['falsification']))


def meta(c, origin, scope):
    stats = {action: dict(attempts=0, useful=0, inconclusive=0, dependent=0, seconds=0.) for action in COST}
    windows = {action: [] for action in COST}
    for _, row in records(c, RECEIPT, origin=origin, scope=scope, limit=128):
        action = row['action']
        s = stats[action]
        new_window = row['informative'] and all(disjoint(row['window'], w) for w in windows[action])
        if new_window:
            windows[action].append(row['window'])
        s['attempts'] += 1
        s['useful'] += int(new_window)
        s['inconclusive'] += int(row['direction'] == 'unknown')
        s['dependent'] += int(row['direction'] != 'unknown' and not new_window)
        s['seconds'] += row['seconds']
    return stats


@dataclass(frozen=True)
class Option:
    action: str
    lane: int
    parent: str | None = None
    novelty: int = 0
    question: int = 0
    uncertainty: int = 0
    failures: int = 0
    overlap: bool = False


def rank(option, history, mode):
    s = history[option.action]
    n = s['attempts']
    learned = (4 * s['useful'] - 3 * s['inconclusive'] - 2 * s['dependent']) // (n + 2)
    cost = COST[option.action] + (min(4, int(s['seconds'] / n / 5)) if n else 0)
    weights = dict(question=option.question, uncertainty=option.uncertainty,
                   novelty=option.novelty * (3 if mode == 'exploration' else 1),
                   measured_yield=learned, computational_cost=-cost, prior_failures=-option.failures * 2,
                   window_overlap=-3 if option.overlap else 0)
    return sum(weights.values()), weights


def pick(options, history, mode):
    if not options:
        return None, {}
    scored = [(*rank(x, history, mode), x) for x in options]
    score, factors, choice = max(scored, key=lambda x: (x[0], -x[2].lane, x[2].action, x[2].parent or ''))
    return choice, dict(score=score, factors=factors)


def question_weight(action, question, candidate=None):
    if question is None:
        return 0
    favored = {
        'contradiction': {'competing', 'feature_competing'},
        'failure_investigation': {'refinement', 'policy_delay'},
        'outcome_retest': {'refinement', 'competing'},
        'fee_sensitivity': {'competing', 'policy_delay'},
        'missed_opportunity': {'competing', 'policy_delay'},
        'abstention_counterfactual': {'competing', 'guard_ablation'},
        'volatility_association': {'feature_discovery', 'refinement'},
        'knowledge_gap': {'screen', 'feature_discovery'},
    }
    if action not in favored.get(question['reason'], ()):
        return 0
    subject = question['subject'].partition('/')[2]
    return 4 if candidate and subject == candidate else 2


def motivation(c, origin, scope, question=None):
    """Resolve existing citations and attributed episodes without mixing evidence classes."""
    origins = ('historical', 'paper', 'shadow') if origin == 'historical' else (origin,)
    rows = c.execute("""SELECT id,kind,subject,origin FROM research_evidence
        WHERE scope=? AND origin IN (?,?,?) AND (subject=? OR kind IN ('loss','abstention','rejection'))
        ORDER BY (subject=?) DESC,rowid DESC LIMIT 8""",
                     (scope, *(*origins, None, None)[:3], (question or {}).get('subject', ''),
                      (question or {}).get('subject', ''))).fetchall()
    from paper_store import get
    from research_outcomes import paper_evidence_subject

    private = get(c, 'state_role') == 'research'
    return [dict(row) for row in rows if not private or row['origin'] != 'paper'
            or paper_evidence_subject(c, row['id'], scope)]


def _claim_history(c, ident, window):
    """Keep older counterexamples visible when the recent planning window rolls forward."""
    return c.execute("""SELECT max(direction='supports') AND max(direction='challenges'),
        max(coalesce(julianday(start)<=julianday(?) AND julianday(end)>=julianday(?),1)),
        min(3,sum(direction='unknown')) FROM (
            SELECT json_extract(body,'$.direction') AS direction,
                   json_extract(body,'$.window[0]') AS start, json_extract(body,'$.window[1]') AS end
            FROM experiment_records WHERE kind=? AND json_extract(body,'$.hypothesis_id')=?
        )""", (window[1], window[0], RECEIPT, ident)).fetchone()


def study_options(c, history, lane, protocol, *, discovery, question=None):
    """Use measured history to retest a specific policy instead of cycling a fixed grid."""
    window = [protocol['start'], protocol['end']]
    seed = Option('screen', lane, novelty=3 if not any(row['lane'] == lane for _, row in history) else 1,
                  question=question_weight('screen', question))
    options = [seed]
    by_parent = {}
    for ident, row in history:
        if row['lane'] != lane or row['direction'] == 'unknown':
            continue
        parent = needed(c, 'exploratory_registration', ident)
        if parent.get('discovered_feature') or row['action'] == 'feature_discovery':
            continue
        key = (row['candidate_id'], row['hypothesis_id'])
        if key not in by_parent:
            by_parent[key] = (ident, row, parent)
    # Evaluate at most a handful of distinct parents. This enumerates tests, not generated variants.
    for ident, row, parent in list(by_parent.values())[:4]:
        conflicted, overlap, failures = _claim_history(c, row['hypothesis_id'], window)
        # Reopen a head-to-head question on fresh observations. Reusing an overlapping
        # panel can explain sensitivity, but cannot resolve a contradiction.
        actions = ['competing' if conflicted else 'refinement'] if not overlap else []
        if discovery and lane == 1:
            actions.append('feature_discovery')
        for action in actions:
            if action != 'feature_discovery' and not optimizable(parent['spec'], action):
                continue
            opposing = action == 'competing'
            options.append(Option(action, lane, parent=ident, novelty=2,
                                  question=(5 if opposing else 1) + question_weight(action, question, row['candidate_id']),
                                  uncertainty=4 if opposing else 2, failures=failures or 0, overlap=bool(overlap)))
    # Keep a discovery slot possible on cold start. The predicate is only generated after admission.
    if discovery and lane == 1 and len(options) == 1:
        options.append(Option('feature_discovery', lane, novelty=3, question=2, uncertainty=2))
    return options


def optimizable(spec, action):
    return any(FEATURE_REGISTRY[leaf['feature']].units != 'boolean' and (
        leaf['op'] in ('gt','ge','lt','le') if action == 'competing'
        else len(FEATURE_REGISTRY[leaf['feature']].levels) > 1)
               for leaf in _leaves(spec['when']))


def seen_policy(c, request):
    """Check frozen behavioral identity on this exact input and endpoint across batches."""
    return c.execute("""SELECT 1 FROM experiment_records WHERE kind='exploratory_registration'
        AND json_extract(body,'$.input_id')=? AND json_extract(body,'$.experiment')=?
        AND json_extract(body,'$.behavior')=? AND json_extract(body,'$.scope')=?
        AND json_extract(body,'$.origin')=? LIMIT 1""",
                     (request['input_id'], request['experiment'], request['behavior'],
                      request['scope'], request['origin'])).fetchone() is not None
