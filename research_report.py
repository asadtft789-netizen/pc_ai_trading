"""Render a research-only report from the same immutable ledger the planner uses."""
import argparse
import json

from adaptive_research import CLAIM, EXAM, PLAN, RECEIPT, meta, records
from experiment_store import EXPLORATORY_SCOPE, OVERLAP_QUARANTINE, needed, read
from paper_store import db, get
from replay_scheduler import BATCH, DELIVERED, INVESTIGATE, RETRY
from replay_dependence import describe
from research_diagnostics import questions as diagnostic_questions
from research_memory import ORIGINS, open_questions
from research_outcomes import paper_progress, paper_question_is_active
from research_status import report as research_health


REASONS = {
    'development_endpoint': 'The candidate trailed its frozen comparator on this exploratory panel.',
    'insufficient_differing_decisions_or_episodes': 'Too few differing decisions or completed episodes to judge the comparison.',
    'indistinguishable_net_result': 'The net difference was within the registered tolerance.',
    'duplicate_decisions': 'The same decisions were measured on this input already.',
    'missing_features_after_warmup': 'Required features were unavailable after warm-up.',
}


def _replays(c, origin, scope):
    source = {'synthetic': 'synthetic', 'retained_replay': 'retained_development'}.get(origin)
    if source is None:
        return []
    rows = c.execute("""SELECT id,state,reason,request FROM research_jobs WHERE batch=?
        AND json_extract(request,'$.origin')=? AND json_extract(request,'$.scope')=?
        ORDER BY rowid DESC LIMIT 12""", (BATCH, source, scope)).fetchall()
    replays = []
    for row in rows:
        request = json.loads(row['request'])
        delivered = read(c, DELIVERED, row['id'])
        investigation = read(c, INVESTIGATE, row['id'])
        state = row['state']
        reason = row['reason']
        retry = json.loads(get(c, RETRY + row['id'], '{}'))
        if state == 'completed':
            if delivered:
                state = 'verified and delivered' if delivered['state'] == 'delivered' else 'quarantined'
                reason = delivered.get('reason')
            else:
                state = 'delivery retry pending' if retry else 'awaiting verified delivery'
                reason = retry.get('reason')
        dependence = describe(c, delivered['experiment']) if delivered else {'relation': 'unknown', 'source': None}
        replays.append(dict(job=row['id'], parent=request['parent'], state=state, reason=reason,
                            dependence=dependence,
                            archive=request['archive'], scenario=request['scenario'],
                            delay=request['assumptions']['order_delay_ticks'], receipt=delivered,
                            question=investigation['question'] if investigation else None))
    return replays


def _classification(row):
    if row['state'] == 'failed':
        return 'Execution failed'
    if row['state'] == 'expired':
        return 'Evaluation expired'
    if row['direction'] == 'challenges':
        return 'Measured rejection'
    return 'Inconclusive'


def snapshot(c, origin, scope):
    tables = {row[0] for row in c.execute("""SELECT name FROM sqlite_schema
        WHERE type='table' AND name IN ('experiment_records','research_jobs','research_evidence','research_questions')""")}
    receipts = records(c, RECEIPT, origin=origin, scope=scope, limit=24) if 'experiment_records' in tables else []
    claims = {}
    for _, receipt in receipts:
        ident = receipt['hypothesis_id']
        if ident in claims:
            continue
        related = c.execute("""SELECT direction,evidence FROM (
            SELECT json_extract(body,'$.direction') AS direction,
                   json_extract(body,'$.evidence_id') AS evidence,rowid
            FROM experiment_records WHERE kind=? AND json_extract(body,'$.hypothesis_id')=?
            ORDER BY rowid DESC
            )""", (RECEIPT, ident))
        citations = {'supports': [], 'challenges': [], 'unknown': []}
        for direction, evidence in related:
            if len(citations[direction]) < 3:
                citations[direction].append(evidence)
            if all(len(value) == 3 for value in citations.values()):
                break
        state = ('contested' if citations['supports'] and citations['challenges']
                 else 'tentative' if citations['supports'] or citations['challenges'] else 'unresolved')
        claims[ident] = dict(needed(c, CLAIM, ident), identity=ident, state=state, evidence=citations)
    displayed_claims = sorted(claims.values(), key=lambda claim: claim['state'] != 'contested')[:6]
    plans = records(c, PLAN, origin=origin, scope=scope, limit=16) if 'experiment_records' in tables else []
    pending = []
    for ident, plan in plans:
        row = c.execute("SELECT state FROM research_jobs WHERE id=?", (ident,)).fetchone()
        if row and row['state'] in ('queued', 'running', 'retry'):
            pending.append(dict(plan, state=row['state']))
    questions = open_questions(c, origin, scope, 6) if 'research_questions' in tables else []
    if origin == 'paper':
        questions = [question for question in questions if paper_question_is_active(c, question['id'], scope)]
    diagnostics = diagnostic_questions(c, origin, scope) if 'experiment_records' in tables else []
    episodes = []
    observations = 0
    if 'research_evidence' in tables:
        observations = c.execute("""SELECT count(*) FROM research_evidence
            WHERE origin=? AND scope=? AND kind='observation' AND subject='market conditions'""",
                                 (origin, scope)).fetchone()[0]
        episodes = [dict(row) for row in c.execute("""SELECT id,kind,source_id,uncertainty,
            json_extract(facts,'$.classification') AS classification,
            json_extract(facts,'$.source_episode_id') AS episode,
            json_extract(facts,'$.experiment_id') AS experiment,
            json_extract(facts,'$.verification_id') AS verification,
            json_extract(facts,'$.episode.net_usd') AS net,
            json_extract(facts,'$.episode.left_minus_right_usd') AS paired_delta,
            json_extract(facts,'$.episode.outcome') AS outcome,
            json_extract(facts,'$.episode.completeness') AS completeness,
            json_extract(facts,'$.episode.decision_reason') AS decision_reason
            FROM research_evidence WHERE origin=? AND scope=? AND subject GLOB 'experimental_episode/*'
            ORDER BY rowid DESC LIMIT 6""", (origin, scope))]
    exam = records(c, EXAM, limit=1) if 'experiment_records' in tables else []
    failures = [dict(row, classification=_classification(row)) for _, row in receipts
                if row['state'] != 'completed' or row['direction'] != 'supports']
    return dict(format='phoenix-research-report/v2', origin=origin, scope=scope,
                observations=observations, claims=displayed_claims, failures=failures[:6],
                pending=pending, attributed_episodes=episodes, recent_plan=[plan for _, plan in plans[:3]],
                questions=questions, diagnostics=diagnostics,
                replay_experiments=_replays(c, origin, scope) if 'research_jobs' in tables else [],
                study_yield=meta(c, origin, scope) if 'experiment_records' in tables else {},
                paper=paper_progress(c, scope) if origin == 'paper' and 'experiment_records' in tables else None,
                health=research_health(c) if 'experiment_records' in tables else {},
                latest_exam=exam[0][1] if exam else None)


def render(report):
    lines = [f"# Phoenix research report ({report['origin']}, {report['scope']})",
             "", "Evidence is exploratory. Overlapping windows are dependent.", ""]
    replays = report['replay_experiments']
    delivered = [job for job in replays if job['state'] == 'verified and delivered']
    n_archives = len({job['archive'] for job in delivered})
    lines.extend(["## What Phoenix has observed",
                  f"- {report['observations']} measured research observations in this scope.",
                  f"- Recent replay history shows {len(delivered)} verified experiments across "
                  f"{n_archives} approved {'archive' if n_archives == 1 else 'archives'}.",
                  "- Replay independence is unknown. Archive and observation-group counts are descriptive.",
                  "", "## What Phoenix learned or doubts"])
    for claim in report['claims']:
        lines.extend([f"- {claim['state'].capitalize()} — {claim['claim']}",
                      f"  Uncertainty — {claim['uncertainty']}",
                      f"  Falsification — {claim['falsification']}",
                      "  Evidence — " + ", ".join(
                          f"{polarity} {', '.join(ids)}" for polarity, ids in claim['evidence'].items() if ids)])
    if not report['claims']:
        lines.append("- No adaptive experiment results are recorded in this scope.")
    for job in delivered:
        if job['dependence']['relation'] != 'unknown':
            lines.append(f"- Replay {job['job']}: {job['dependence']['relation']}.")
            if job['dependence'].get('other_overlap') and job['dependence']['relation'] != 'potentially overlapping inputs':
                lines.append("  Additional experiments share source-session dates.")
    if report['paper'] is not None:
        lines.extend(["", "## Independently corroborated paper experience"])
        for outcome in report['paper']['outcomes']:
            if outcome['revoked']:
                lines.append(f"- Revoked source for {outcome['strategy']}. Prior revision {outcome['id']} retained for audit.")
                continue
            label = 'contested' if outcome['contested'] else outcome['outcome'].replace('_', ' ')
            net = (outcome['net_usd'] + ' USD' if outcome['net_usd'] is not None else 'unknown')
            estimate = (outcome['estimated_fees_usd'] + ' USD' if outcome['estimated_fees_usd'] is not None else 'unavailable')
            lines.append(f"- {label.capitalize()} for {outcome['strategy']}. Gross {outcome['gross_usd']} USD, net {net}. "
                         f"Known confirmed fees {outcome['known_fees_usd']} USD, {outcome['unresolved_fees']} unresolved. "
                         f"Total fee estimate {estimate}. Evidence {outcome['evidence']}, revision {outcome['id']}.")
        for event in report['paper']['facts']:
            info = event['facts']
            reason = info.get('reason')
            if event['kind'] == 'cancel':
                reason = f"{info['remaining_quantity']} unfilled"
            elif event['kind'] == 'fee':
                reason = f"{info['amount_usd']} USD" + (f", supersedes {info['corrects']}" if info['corrects'] else "")
            detail = f" ({reason})" if reason else ""
            status = 'Revoked' if event['revoked'] else 'Verified'
            lines.append(f"- {status} {event['kind']}{detail} on {event['facts']['symbol']}. "
                         f"Event {event['provenance']['event_at']}, source receipt {event['provenance']['source_received_at']}, "
                         f"research receipt {event['provenance']['receipt_at']}. "
                         f"Receipt {event['receipt']}.")
        if not (report['paper']['facts'] or report['paper']['outcomes']):
            lines.append("- No independently corroborated paper observations in this scope.")
        elif not report['paper']['outcomes'] and any(event['kind'] == 'fill' for event in report['paper']['facts']):
            lines.append("- Verified fills are present. Complete lot coverage and net remain unavailable.")
        lines.append("- Attribution is observational. Abstentions and unresolved execution have no measured return.")
    if report['attributed_episodes']:
        lines.extend(["", "## Attributed simulated decisions"])
        for evidence in report['attributed_episodes']:
            detail = evidence['outcome'] or evidence['completeness'] or evidence['decision_reason'] or 'unavailable'
            amount = (f", net {evidence['net']} USD" if evidence['net'] is not None else
                      f", matched difference {evidence['paired_delta']} USD" if evidence['paired_delta'] is not None else "")
            lines.append(f"- {evidence['kind']} — {evidence['classification']} ({detail}{amount}). "
                         f"Episode {evidence['episode']}, replay {evidence['experiment']}.")
            if evidence['verification']:
                lines.append(f"  Verified receipt {evidence['verification']}.")
        lines.append(f"- Uncertainty — {report['attributed_episodes'][0]['uncertainty']}")
    lines.extend(["", "## What failed or needs fresh evidence"])
    for row in report['failures']:
        reason = row['reason']
        why = f" {REASONS[reason]}" if reason in REASONS else ""
        lines.append(f"- {row['classification']} ({reason or row['state']}) in {row['action']}."
                     f"{why} Evidence {row['evidence_id']}.")
    failed_replays = [row for row in replays if row['state'] in ('failed', 'expired', 'quarantined')]
    lines.extend(f"- Replay {row['state']} ({row['reason']}). Registration {row['job']}." for row in failed_replays)
    if not (report['failures'] or failed_replays):
        lines.append("- No unsuccessful experiments in the displayed window.")
    lines.extend(["", "## What to test next"])
    lines.extend(f"- {row['action']} ({row['state']}). Registration {row['job']}."
                 for row in report['pending'])
    children = {row['parent']: row for row in replays if row['parent']}
    waiting = [row for row in replays if row['state'] not in ('verified and delivered', 'failed', 'expired', 'quarantined')]
    for row in waiting:
        lines.append(f"- {row['scenario'].replace('_', ' ')} ({row['state']}). Registration {row['job']}. "
                     f"Entry delay {row['delay']} polls.")
    for row in replays:
        if row['question']:
            follow = children.get(row['job'])
            status = f"Follow-up {follow['state']}." if follow else "Awaiting follow-up registration."
            lines.append(f"- Replay investigation — {row['question']} {status} Baseline {row['job']}.")
    if report['questions']:
        lines.append(f"- Open question — {report['questions'][0]['retest']}")
    elif not (report['pending'] or waiting or any(row['question'] for row in replays) or report['diagnostics']):
        lines.append("- Await the next complete observation or independently retained panel.")
    if report['recent_plan']:
        last = report['recent_plan'][0]
        factors = last['selection'].get('factors', {})
        lines.append(f"- Last selected {last['action']} in {last['mode']} mode."
                     + (f" Planning factors {json.dumps(factors, sort_keys=True)}." if factors else ""))
    if report.get('diagnostics'):
        lines.extend(["", "## Questions from quarantined legacy records"])
        for question in report['diagnostics']:
            lines.append(f"- {question['retest']} Archive {question['archive_sha256']}.")
    lines.extend(["", "## Research process"])
    if report['origin'] == 'synthetic':
        lines.append("- This scope contains fixture evidence. Its completion does not establish fresh market research.")
    for name, consumer in report['health'].get('consumer_status', {}).items():
        if consumer['state'] in ('blocked', 'failed', 'retry_pending', 'retry_wait', 'store_unavailable'):
            lines.append(f"- {name} is {consumer['state']} ({consumer.get('reason') or 'reason unavailable'}).")
    if report['health'].get('research_at'):
        lines.append(f"- Last stored research status {report['health']['research_at']}.")
    for action, row in report['study_yield'].items():
        if row['attempts']:
            lines.append(f"- {action} — {row['attempts']} attempts, {row['useful']} new informative windows, "
                         f"{row['dependent']} dependent results, {row['inconclusive']} without a measured direction.")
    exam = report['latest_exam']
    if exam:
        lines.append(f"- Frozen fixture examination on {exam['day']} scored {exam['score']}/{exam['possible']}.")
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ledger')
    parser.add_argument('--scope')
    parser.add_argument('--origin', choices=ORIGINS, default='historical')
    parser.add_argument('--owner-audit', action='store_true', help='export the full exploratory search for advisory AI audit')
    args = parser.parse_args()
    if not args.owner_audit and args.scope is None:
        parser.error('--scope is required for a rendered report')
    with db(args.ledger) as c:
        report = owner_audit(c) if args.owner_audit else snapshot(c, args.origin, args.scope)
    if args.owner_audit:
        print(json.dumps(report, sort_keys=True, allow_nan=False))
        return
    print(render(report))


def owner_audit(c):
    from distributed_research import CURSOR, PAGE, STATUS
    from future_authority import OWNER_EXPLORATION
    from statistical_release import BLOCKER, RELEASED_PROTOCOLS

    cohort = needed(c, EXPLORATORY_SCOPE, 'purpose')
    if cohort['profile'] != OWNER_EXPLORATION or cohort.get('confirmatory') is not False or RELEASED_PROTOCOLS:
        raise ValueError('an owner-supervised exploratory ledger with the statistical hold is required')

    def records_of(kind):
        return {identity: needed(c, kind, identity) for identity, in c.execute(
            'SELECT id FROM experiment_records WHERE kind=? ORDER BY rowid', (kind,))}

    tables = {name for name, in c.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    jobs = []
    slots = []
    if 'research_jobs' in tables:
        for row in c.execute('SELECT * FROM research_jobs ORDER BY registered_at,id'):
            jobs.append(dict(row) | {'request': json.loads(row['request']),
                                     'result': json.loads(row['result']) if row['result'] is not None else None})
    if 'research_candidate_slots' in tables:
        slots = [dict(row) for row in c.execute('SELECT * FROM research_candidate_slots ORDER BY issued_at,id')]
    quarantine = records_of(OVERLAP_QUARANTINE)
    return dict(format='phoenix-owner-exploratory-audit/v1', disposition='quarantined' if quarantine else 'exploratory_only',
                human_independent_validation=False, statistical_release_hold=BLOCKER, cohort=cohort, quarantine=quarantine,
                cursor=json.loads(get(c, CURSOR, '{}')), latest_status=json.loads(get(c, STATUS, '{}')),
                pages=records_of(PAGE), plans=records_of(PLAN), outcomes=records_of(RECEIPT), jobs=jobs, slots=slots)


if __name__ == '__main__':
    main()
