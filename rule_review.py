"""Append-only decisions; no mutating legacy rules on the strength of text alone."""
from datetime import datetime, timezone
from paper_store import db, key, now

def import_rules(path, legacy):
    with db(legacy) as c:
        rows = c.execute('select id,rule_text from rules order by id').fetchall()
    return retain_unattributed(path, rows)


def retain_unattributed(path, rows):
    with db(path, True) as c:
        for r in rows:
            rid = key('legacy', r[0], r[1])
            c.execute('insert or ignore into rules(id,text,feature,state,created_at,parent) values(?,?,?,?,?,?)', (rid, r[1], None, 'unattributed', now(), None))
            c.execute('insert or ignore into reflections(id,subject,message,at) values(?,?,?,?)', (key('unscored', rid), rid, 'Legacy rule retained; no reliable decision-to-fill attribution. Not eligible for activation.', now()))
    return len(rows)

def drift(path, *, as_of=None):
    from research_experience import _install, _monitor_drift
    at = as_of or datetime.now(timezone.utc)
    if at.tzinfo is None:
        raise ValueError('UTC offset required')
    with db(path, True) as c:
        _install(c)
        return _monitor_drift(c, 'paper', at)



def learn_from_closes(path, mutator):
    """Compatibility entry point for recording one fact-linked closed episode."""
    from research_experience import _install, _learn_episode
    with db(path, True) as c:
        _install(c)
        return _learn_episode(c, 'paper', now())
