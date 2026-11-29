"""Sourced research observations and revisable, descriptive lessons.

All operations use the caller's SQLite transaction. An evidence identity belongs
to one producer and revision. A different measurement requires a new identity.
"""
import json

from paper_store import key, now


ORIGINS = ('historical', 'paper', 'shadow', 'synthetic', 'retained_replay')
KINDS = ('observation', 'experiment', 'win', 'loss', 'abstention', 'rejection', 'degradation')
DIRECTIONS = ('supports', 'challenges', 'unknown')
DEFAULT_UNCERTAINTY = 'Observational association. Independence, costs and generalization require retesting.'


def install_memory(c):
    # executescript would commit the caller's transaction.
    c.execute("""CREATE TABLE IF NOT EXISTS research_evidence(
        id TEXT PRIMARY KEY, origin TEXT NOT NULL, scope TEXT NOT NULL, subject TEXT NOT NULL,
        source_id TEXT NOT NULL, kind TEXT NOT NULL, direction TEXT NOT NULL,
        facts TEXT NOT NULL, retest TEXT NOT NULL, evidence_set TEXT NOT NULL, lane INTEGER,
        uncertainty TEXT NOT NULL, recorded_at TEXT NOT NULL)""")
    for action in ('UPDATE', 'DELETE'):
        c.execute(f"""CREATE TRIGGER IF NOT EXISTS research_evidence_no_{action}
            BEFORE {action} ON research_evidence BEGIN
            SELECT RAISE(ABORT,'research evidence is append-only'); END""")
    c.execute("""CREATE INDEX IF NOT EXISTS research_evidence_context
        ON research_evidence(origin,scope,subject,direction)""")
    c.execute("""CREATE INDEX IF NOT EXISTS research_evidence_inputs
        ON research_evidence(origin,scope,subject,evidence_set)""")
    c.execute("""CREATE TABLE IF NOT EXISTS research_lessons(
        origin TEXT NOT NULL, scope TEXT NOT NULL, subject TEXT NOT NULL,
        supporting INTEGER NOT NULL, challenging INTEGER NOT NULL, unavailable INTEGER NOT NULL,
        last_evidence TEXT NOT NULL REFERENCES research_evidence(id),
        PRIMARY KEY(origin,scope,subject))""")
    c.execute("""CREATE TABLE IF NOT EXISTS research_questions(
        id TEXT PRIMARY KEY, origin TEXT NOT NULL, scope TEXT NOT NULL, subject TEXT NOT NULL,
        reason TEXT NOT NULL, retest TEXT NOT NULL, priority INTEGER NOT NULL, lane INTEGER,
        after_sequence INTEGER NOT NULL, opened_at TEXT NOT NULL,
        resolution TEXT REFERENCES research_evidence(id), finding TEXT)""")
    c.execute("""CREATE INDEX IF NOT EXISTS research_questions_open
        ON research_questions(origin,scope,resolution,priority)""")


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise ValueError('expected a nonempty bounded research identifier or description')
    return value


def _context(origin, scope, subject):
    if origin not in ORIGINS:
        raise ValueError('unknown evidence origin')
    return origin, _text(scope), _text(subject)


def _lane(lane):
    if lane is not None and (type(lane) is not int or not 0 <= lane < 5):
        raise ValueError('unknown proposal lane')


def _has_measurement(value, field=''):
    if isinstance(value, dict):
        return any(_has_measurement(v, k) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_measurement(v, field) for v in value)
    if isinstance(value, str):
        return bool(value.strip()) and (field.endswith(('_id', '_ids', '_hash')) or field == 'source')
    return isinstance(value, (int, float))


def remember(c, *, origin, scope, subject, source_id, kind, direction, facts, retest,
             evidence_set=None, lane=None, uncertainty=None):
    """Record a measurement made by the calling adapter, with its interpretation.

    Provider-generated proposals have no evidence kind. Narrative alone is
    insufficient even for an unknown outcome.
    """
    context = _context(origin, scope, subject)
    _text(source_id)
    _text(retest)
    _lane(lane)
    if kind not in KINDS or direction not in DIRECTIONS:
        raise ValueError('unknown observation classification')
    if not isinstance(facts, dict) or not facts or not _has_measurement(facts):
        raise ValueError('expected a measured value or a source reference')
    encoded = json.dumps(facts, allow_nan=False, sort_keys=True, separators=(',', ':'))
    dataset = _text(source_id if evidence_set is None else evidence_set)
    uncertainty = _text(DEFAULT_UNCERTAINTY if uncertainty is None else uncertainty)
    ident = key('wp5:evidence:v1', origin, scope, subject, kind, source_id)
    content = (direction, encoded, retest, dataset, lane, uncertainty)
    old = c.execute("""SELECT direction,facts,retest,evidence_set,lane,uncertainty
        FROM research_evidence WHERE id=?""", (ident,)).fetchone()
    if old is not None:
        if tuple(old) != content:
            raise ValueError('conflicting research evidence revision')
        return ident

    c.execute("""INSERT INTO research_evidence
        (id,origin,scope,subject,source_id,kind,direction,facts,retest,evidence_set,lane,
         uncertainty,recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (ident, *context, source_id, kind, *content, now()))
    counts = tuple(int(direction == item) for item in DIRECTIONS)
    c.execute("""INSERT INTO research_lessons
        (origin,scope,subject,supporting,challenging,unavailable,last_evidence)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(origin,scope,subject) DO UPDATE SET
        supporting=supporting+excluded.supporting,challenging=challenging+excluded.challenging,
        unavailable=unavailable+excluded.unavailable,last_evidence=excluded.last_evidence""",
              (*context, *counts, ident))
    lesson = c.execute("""SELECT supporting,challenging FROM research_lessons
        WHERE origin=? AND scope=? AND subject=?""", context).fetchone()
    if all(lesson):
        record_question(c, *context, 'contradiction',
                        'Compare the opposing observations across separate time windows and controls.', lane)
    # A descriptive observation or decision need not represent a knowledge gap.
    # Its adapter can identify an actual missing input or counterfactual.
    if direction == 'unknown' and kind in ('experiment', 'rejection'):
        record_question(c, *context, 'knowledge_gap', retest, lane)
    if kind in ('rejection', 'experiment') and on_cooldown(c, *context, dataset):
        record_question(c, *context, 'unchanged_evidence',
                        'Acquire a different evidence set and check feature coverage and statistical power.', lane)
    return ident


def on_cooldown(c, origin, scope, subject, evidence_set):
    """Count distinct completed attempts, never receipts or revisions of the same replay."""
    count = c.execute("""SELECT count(DISTINCT source_id) FROM research_evidence
        WHERE origin=? AND scope=? AND subject=? AND evidence_set=?
        AND (kind='rejection' OR (kind='experiment' AND direction!='supports'))""",
                      (*_context(origin, scope, subject), _text(evidence_set))).fetchone()[0]
    return count >= 3


def record_question(c, origin, scope, subject, reason, retest, lane=None):
    context = _context(origin, scope, subject)
    _text(reason)
    _text(retest)
    _lane(lane)
    priority = {'contradiction': 90, 'unchanged_evidence': 85, 'regime_shift': 80,
                'entry_attribution': 75, 'knowledge_gap': 70}.get(reason, 60)
    # Retest conditions are preserved. Reopening after resolution creates a new
    # question with lineage to the closed one. An identical replay is a no-op.
    prior = c.execute("""SELECT id,resolution FROM research_questions WHERE
        origin=? AND scope=? AND subject=? AND reason=? AND retest=? ORDER BY rowid DESC LIMIT 1""",
                      (*context, reason, retest)).fetchone()
    if prior:
        if prior['resolution'] is None:
            return prior['id']
        changed = c.execute("""SELECT 1 FROM research_evidence WHERE origin=? AND scope=?
            AND subject=? AND rowid>(SELECT rowid FROM research_evidence WHERE id=?) LIMIT 1""",
                            (*context, prior['resolution'])).fetchone()
        if not changed:
            return prior['id']
    ident = key('wp5:question:v1', *context, reason, retest, prior['id'] if prior else None)
    seq = c.execute('SELECT coalesce(max(rowid),0) FROM research_evidence').fetchone()[0]
    c.execute("""INSERT INTO research_questions
        (id,origin,scope,subject,reason,retest,priority,lane,after_sequence,opened_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)""", (ident, *context, reason, retest, priority, lane, seq, now()))
    return ident


def resolve_question(c, question_id, evidence_id, finding):
    """Record the caller's retest finding against subsequent scoped evidence."""
    _text(finding)
    q = c.execute('SELECT * FROM research_questions WHERE id=?', (question_id,)).fetchone()
    e = c.execute('SELECT rowid AS seq,* FROM research_evidence WHERE id=?', (evidence_id,)).fetchone()
    if not q or not e or any(q[k] != e[k] for k in ('origin', 'scope', 'subject')):
        raise ValueError('resolution needs evidence from the same question context')
    if e['seq'] <= q['after_sequence'] or e['direction'] == 'unknown':
        raise ValueError('resolution needs a subsequent, measured retest')
    if q['resolution'] is not None and (q['resolution'], q['finding']) != (evidence_id, finding):
        raise ValueError('question already resolved')
    c.execute('UPDATE research_questions SET resolution=?,finding=? WHERE id=?',
              (evidence_id, finding, question_id))


def open_questions(c, origin, scope, limit=16):
    _context(origin, scope, '_')
    if type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError('invalid question limit')
    return [dict(q) for q in c.execute("""SELECT id,origin,scope,subject,reason,retest,priority,lane
        FROM research_questions WHERE origin=? AND scope=? AND resolution IS NULL
        ORDER BY priority DESC,rowid LIMIT ?""", (origin, scope, limit))]


def next_question(c, origin, scope):
    questions = open_questions(c, origin, scope, 1)
    return questions[0] if questions else None


def retrieve(c, origin, scope, subject=None, limit=8):
    """Retrieve by evidence origin, scope and exact claim, prioritizing conflicts.

    Return up to three recent citations of *each* direction per claim. Counts
    cover the complete permanent history, including the undisplayed citations.
    """
    _context(origin, scope, '_' if subject is None else subject)
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError('invalid lesson limit')
    query = 'SELECT * FROM research_lessons WHERE origin=? AND scope=?'
    params = [origin, scope]
    if subject is not None:
        query += ' AND subject=?'
        params.append(subject)
    query += ' ORDER BY (supporting>0 AND challenging>0) DESC,unavailable>0 DESC,subject LIMIT ?'
    results = []
    for row in c.execute(query, (*params, limit)):
        support, challenge = row['supporting'], row['challenging']
        status = ('mixed' if support and challenge else 'tentative_support' if support else
                  'tentative_challenge' if challenge else 'insufficient')
        lesson = dict(row)
        lesson.update(status=status, evidence=[], supports=[], counterexamples=[],
                      uncertainty=[], retest=[])
        for direction in DIRECTIONS:
            citations = c.execute("""SELECT id,source_id,evidence_set,kind,direction,facts,
                lane,uncertainty,retest,recorded_at FROM research_evidence
                WHERE origin=? AND scope=? AND subject=? AND direction=? ORDER BY rowid DESC LIMIT 3""",
                                  (origin, scope, row['subject'], direction))
            for citation in citations:
                doc = dict(citation)
                doc['facts'] = json.loads(doc['facts'])
                lesson['evidence'].append(doc)
                if direction == 'supports':
                    lesson['supports'].append(doc['id'])
                elif direction == 'challenges':
                    lesson['counterexamples'].append(doc['id'])
                for field in ('uncertainty', 'retest'):
                    if doc[field] not in lesson[field]:
                        lesson[field].append(doc[field])
        results.append(lesson)
    return results


def priorities(c, origin, scope):
    """Bound proposal scheduling feedback, measured by information yield.

    An informative rejection is as useful as support. Repeating evaluations on
    one evidence set cannot increase a lane's weight. Three distinct data sets
    are required before a lane can move. Scope and evidence origin are isolated.
    """
    _context(origin, scope, '_')
    weights = dict.fromkeys(range(5), 0)
    rows = c.execute("""WITH recent AS (
        SELECT lane,evidence_set,direction FROM research_evidence
        WHERE origin=? AND scope=? AND lane IS NOT NULL AND kind IN ('experiment','rejection')
        ORDER BY rowid DESC LIMIT 100
    ), per_set AS (
        SELECT lane,evidence_set,max(direction!='unknown') informative FROM recent
        GROUP BY lane,evidence_set
    ) SELECT lane,count(*) n,sum(informative) useful FROM per_set GROUP BY lane""", (origin, scope))
    for lane, n, useful in rows:
        if n >= 3:
            weights[lane] = round(2 * (2 * useful / n - 1))
    return weights


def examine(c, origin, scope):
    """Recompute lesson counts from receipts independently of the write path.

    Audit both directions so an orphan receipt or a fabricated lesson fails.
    Resolution citations must also postdate the question and match its context.
    """
    _context(origin, scope, '_')
    counts = {r[0]: tuple(r[1:]) for r in c.execute("""SELECT subject,
        sum(direction='supports'),sum(direction='challenges'),sum(direction='unknown')
        FROM research_evidence WHERE origin=? AND scope=? GROUP BY subject""", (origin, scope))}
    lessons = {r[0]: tuple(r[1:]) for r in c.execute("""SELECT subject,supporting,challenging,unavailable
        FROM research_lessons WHERE origin=? AND scope=?""", (origin, scope))}
    invalid = sorted(s for s in counts.keys() | lessons.keys() if counts.get(s) != lessons.get(s))
    bad_retests = [r[0] for r in c.execute("""SELECT q.id FROM research_questions q
        LEFT JOIN research_evidence e ON e.id=q.resolution WHERE q.origin=? AND q.scope=?
        AND q.resolution IS NOT NULL AND (e.id IS NULL OR e.rowid<=q.after_sequence
        OR e.origin!=q.origin OR e.scope!=q.scope OR e.subject!=q.subject
        OR e.direction='unknown' OR trim(coalesce(q.finding,''))='')""", (origin, scope))]
    return {'ok': not (invalid or bad_retests), 'checks': {'lesson_counts': not invalid,
            'resolution_sources': not bad_retests}, 'subjects_examined': len(counts),
            'failing_ids': invalid + bad_retests}
