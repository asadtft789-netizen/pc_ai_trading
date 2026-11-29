"""Bounded JSON view of synthetic research and its latest measured interval."""
import json

from portable_session import RESEARCH, publish
from research_status import report

VIEW = "status.json"
MAX_ROWS = 20


def counts(c):
    done = c.execute("SELECT count(*) FROM research_jobs WHERE terminal_seq IS NOT NULL").fetchone()[0]
    evidence = c.execute("SELECT count(*) FROM research_evidence WHERE origin='synthetic'").fetchone()[0]
    return {"terminal_jobs": done, "synthetic_evidence": evidence}


def build(c, manifest, feature_summary=None, live=None):
    persisted = c.execute("SELECT v FROM meta WHERE k GLOB 'portable_measurement/*' ORDER BY k DESC LIMIT 1").fetchone()
    last = json.loads(persisted[0]) if persisted else {}
    jobs = [dict(row) for row in c.execute("""SELECT id,state,reason,attempts,
        json_extract(request,'$.hypothesis') AS hypothesis,
        json_extract(result,'$.direction') AS direction,
        json_extract(result,'$.uncertainty') AS uncertainty
        FROM research_jobs ORDER BY rowid DESC LIMIT ?""", (MAX_ROWS,))]
    questions = [dict(row) for row in c.execute("""SELECT id,subject,reason,retest,priority
        FROM research_questions WHERE origin='synthetic' AND resolution IS NULL
        ORDER BY priority DESC, rowid DESC LIMIT ?""", (MAX_ROWS,))]
    outcomes = dict(c.execute("""SELECT direction,count(*) FROM research_evidence
        WHERE origin='synthetic' AND kind='experiment' GROUP BY direction"""))
    # Read canonical condition leaves from recent registered specs. Coverage from
    # the latest measured tape is tracked separately from hypothesis outcomes.
    leaves = c.execute("""SELECT tree.atom,count(DISTINCT j.id) AS experiments FROM
        (SELECT id,request FROM research_jobs ORDER BY rowid DESC LIMIT ?) j,
        json_tree(j.request,'$.spec') tree WHERE tree.key='feature' AND tree.type='text'
        GROUP BY tree.atom ORDER BY experiments DESC,tree.atom LIMIT ?""", (MAX_ROWS, MAX_ROWS))
    features = [{"feature": name, "recent_experiments": n} for name, n in leaves]
    progress = report(c, live)
    return {
        "format": "phoenix-portable-research-view/v1", "origin": "synthetic",
        "session": manifest["session"], "fixture": manifest["fixture"], "source": manifest["source"],
        "checkpoint": last.get("checkpoint", 0), "steps": manifest["steps"],
        "interval": last.get("interval"), "resources": last.get("resources", {}),
        "counts": counts(c), "outcomes": outcomes, "experiments": jobs, "hypotheses": questions,
        "features": features, "feature_coverage": feature_summary or last.get("features", {}),
        "learning_health": progress["research_health"], "learning_progress": progress["learning_progress"],
        "learning_alerts": progress["learning_alerts"],
        "learning_sequence": progress["learning_sequence"], "consumers": progress["consumer_status"],
        "disposition": "exploratory", "statistical_release": "F16 hold",
    }


def write_view(root, manifest, live=None):
    from paper_store import db

    with db(root / "store" / RESEARCH) as c:
        data = build(c, manifest, live=live)
    publish(root / VIEW, data)
    return data
