"""Render a research-only report from the same immutable ledger the planner uses."""
import argparse
import json

from adaptive_research import CLAIM, EXAM, PLAN, RECEIPT, meta, records
from experiment_store import needed
from paper_store import db
from research_diagnostics import questions as diagnostic_questions
from research_memory import open_questions


def snapshot(c, origin, scope):
    receipts = records(c, RECEIPT, origin=origin, scope=scope, limit=24)
    claims = {}
    for _, receipt in receipts:
        ident = receipt['hypothesis_id']
        if ident in claims or len(claims) == 6:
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
    plans = records(c, PLAN, origin=origin, scope=scope, limit=16)
    pending = []
    for ident, plan in plans:
        row = c.execute("SELECT state FROM research_jobs WHERE id=?", (ident,)).fetchone()
        if row and row['state'] in ('queued', 'running', 'retry'):
            pending.append(dict(plan, state=row['state']))
    questions = open_questions(c, origin, scope, 6)
    episodes = [dict(row) for row in c.execute("""SELECT id,kind,source_id,uncertainty,
        json_extract(facts,'$.classification') AS classification,
        json_extract(facts,'$.source_episode_id') AS episode,
        json_extract(facts,'$.experiment_id') AS experiment
        FROM research_evidence WHERE origin=? AND scope=? AND subject GLOB 'experimental_episode/*'
        ORDER BY rowid DESC LIMIT 6""", (origin, scope))]
    exam = records(c, EXAM, limit=1)
    return dict(format='phoenix-research-report/v2', origin=origin, scope=scope,
                claims=list(claims.values()), failures=[row for _, row in receipts if row['state'] != 'completed'
                    or row['direction'] != 'supports'][:6],
                pending=pending, attributed_episodes=episodes, recent_plan=[plan for _, plan in plans[:3]],
                questions=questions, diagnostics=diagnostic_questions(c, origin, scope),
                study_yield=meta(c, origin, scope),
                latest_exam=exam[0][1] if exam else None)


def render(report):
    lines = [f"# Phoenix research report ({report['origin']}, {report['scope']})",
             "", "Evidence is exploratory. Overlapping windows are dependent.", ""]
    lines.append("## What Phoenix learned or doubts")
    for claim in report['claims']:
        lines.extend([f"- {claim['state'].capitalize()} — {claim['claim']}",
                      f"  Falsification — {claim['falsification']}",
                      "  Evidence — " + ", ".join(
                          f"{polarity} {', '.join(ids)}" for polarity, ids in claim['evidence'].items() if ids)])
    if not report['claims']:
        lines.append("- No adaptive experiment results are recorded in this scope.")
    if report['attributed_episodes']:
        lines.extend(["", "## Attributed simulated decisions"])
        for evidence in report['attributed_episodes']:
            lines.append(f"- {evidence['kind']} — {evidence['classification']}. "
                         f"Episode {evidence['episode']}, replay {evidence['experiment']}.")
    lines.extend(["", "## What failed"])
    lines.extend(f"- {r['action']} yielded {r['direction']} ({r['reason'] or r['state']}). "
                 f"Evidence {r['evidence_id']}." for r in report['failures'])
    if not report['failures']:
        lines.append("- No unsuccessful results in the displayed window.")
    lines.extend(["", "## What to test next"])
    lines.extend(f"- {row['action']} ({row['state']}). Registration {row['job']}."
                 for row in report['pending'])
    if not report['pending']:
        if report['questions']:
            lines.append(f"- Open question — {report['questions'][0]['retest']}")
        else:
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
    for action, row in report['study_yield'].items():
        if row['attempts']:
            lines.append(f"- {action} — {row['attempts']} attempts, {row['useful']} new informative windows, "
                         f"{row['dependent']} dependent results, {row['inconclusive']} inconclusive.")
    exam = report['latest_exam']
    if exam:
        lines.append(f"- Frozen fixture examination on {exam['day']} scored {exam['score']}/{exam['possible']}.")
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ledger')
    parser.add_argument('--scope', required=True)
    parser.add_argument('--origin', choices=('historical', 'synthetic', 'paper', 'shadow'), default='historical')
    args = parser.parse_args()
    with db(args.ledger) as c:
        # A new research ledger has no memory tables until its first tick.
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='research_evidence'").fetchone():
            parser.error('research memory is unavailable until its first committed tick')
        report = snapshot(c, args.origin, args.scope)
    print(render(report))


if __name__ == '__main__':
    main()
