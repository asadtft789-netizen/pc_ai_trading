"""Freeze a development shortlist for the independent campaign registrar.

freeze_nominations(path, campaign_ref, scope, job_ids) takes an ordered selection
of zero to four completed historical screen job IDs. The external reference is
opaque. Only the separate registrar can define a campaign, validate the
prospective calendar, spend its formal budget or issue a certificate.
"""
import json

from campaign_strategy import behavior, campaign_spec, evaluator
from learning_loop import digest
from paper_store import db, now
from research_jobs import install_jobs, job_record
from research_spec import StrategySpec


def _nomination(record, scope):
    if not record or record['state'] != 'completed' or record['terminal_seq'] is None:
        raise ValueError('nomination requires a completed development screen')
    request = record['request']
    result = record['result']
    if (request.get('origin') != 'historical' or request.get('scope') != scope
            or request.get('experiment') != 'screen' or not request.get('protocol')
            or not isinstance(result, dict) or result.get('origin') != 'historical'
            or result.get('outcome') != 'supported' or result.get('direction') != 'supports'):
        raise ValueError('nomination requires a supported historical screen for this scope')
    spec = StrategySpec.from_dict(request.get('spec'))
    if spec.identity != request.get('candidate_id') or spec.behavior != request.get('behavior'):
        raise ValueError('frozen candidate identity mismatch')
    policy = campaign_spec(spec.to_dict())
    evaluator(policy)  # A missing or unsupported evaluator fails before prospective enrollment.
    return {'campaign_spec': policy, 'campaign_behavior': behavior(policy),
            'job_id': record['id'], 'batch': record['batch'], 'lane': record['lane'],
            'registered_at': record['registered_at'], 'terminal_seq': record['terminal_seq'],
            'manifest': request, 'result': result}


def _existing(c, campaign_ref, scope, job_ids):
    row = c.execute('SELECT scope,selections FROM research_nominations WHERE campaign_ref=?',
                    (campaign_ref,)).fetchone()
    if row is None:
        return None
    saved = json.loads(row['selections'])
    if scope != row['scope'] or job_ids != [s['job_id'] for s in saved]:
        raise ValueError('campaign nomination list already frozen')
    for item in saved:
        if 'campaign_spec' not in item:
            raise ValueError('legacy nomination has no registered evaluator; use a new campaign reference')
        evaluator(item['campaign_spec'])
    return saved


def campaign_challengers(nominations, incumbent):
    """Translate frozen nominations into Agent 4 whole-policy enrollment proposals."""
    proposals = []
    for item in nominations:
        policy = item.get('campaign_spec')
        if policy != campaign_spec(item['manifest']['spec']):
            raise ValueError('nomination evaluator does not match the frozen specification')
        evaluator(policy)
        proposals.append(dict(spec=policy, parent=digest(incumbent), hypothesis='whole_policy', feature=None))
    return proposals


def freeze_nominations(path, campaign_ref, scope, job_ids):
    if any(not isinstance(s, str) or not s.strip() or len(s) > 512 for s in (campaign_ref, scope)):
        raise ValueError('expected a bounded campaign reference and scope')
    if (not isinstance(job_ids, (list, tuple)) or len(job_ids) > 4
            or any(not isinstance(j, str) or not j for j in job_ids) or len(set(job_ids)) != len(job_ids)):
        raise ValueError('expected at most four distinct development job IDs')
    job_ids = list(job_ids)
    with db(path, True) as c:
        install_jobs(c)
        c.execute("""CREATE TABLE IF NOT EXISTS research_nominations(
                  campaign_ref TEXT PRIMARY KEY,scope TEXT NOT NULL,created_at TEXT NOT NULL,
                  selections TEXT NOT NULL CHECK(json_array_length(selections) BETWEEN 0 AND 4))""")
        for action in ('UPDATE', 'DELETE'):
            c.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_nominations_{action}
                   BEFORE {action} ON research_nominations BEGIN
                   SELECT RAISE(ABORT,'frozen campaign nominations'); END""")
        prior = _existing(c, campaign_ref, scope, job_ids)
        if prior is not None:
            return prior
    with db(path) as c:
        records = [job_record(c, j) for j in job_ids]
    selections = [_nomination(record, scope) for record in records]
    if len({s['campaign_behavior'] for s in selections}) != len(selections):
        raise ValueError('behaviorally duplicate challenger nominations')
    encoded = json.dumps(selections, sort_keys=True, allow_nan=False)
    # Freeze the whole set atomically. A racing caller cannot append or displace a candidate.
    with db(path, True) as c:
        prior = _existing(c, campaign_ref, scope, job_ids)
        if prior is not None:
            return prior
        if records != [job_record(c, j) for j in job_ids]:
            raise ValueError('development record changed during nomination')
        c.execute("""INSERT INTO research_nominations(campaign_ref,scope,created_at,selections)
                     VALUES(?,?,?,?)""", (campaign_ref, scope, now(), encoded))
    return selections
