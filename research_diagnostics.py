"""Bridge quarantined legacy diagnostics to bounded development questions."""
from experiment_store import append, install, needed, read
from legacy_research import CLASSIFICATION, FORMAT, MAX_ROWS, QUESTIONS, digest, require
from paper_store import SCHEMA_VERSION, db, get

KIND = 'legacy_diagnostic_question'
DESIGN = {
    'insufficient_sample': (3, ('screen',)),
    'unavailable_inputs': (4, ('screen',)),
    'repeated_experiments': (1, ('feature_discovery',)),
    'negative_performance': (0, ('refinement', 'competing')),
    'architecture_gap': (2, ('screen',)),
    'conflicting_metrics': (0, ('competing',)),
}


def stage_questions(path, archive, origin, scope):
    """Commit only reviewed question types and source identities to the research store."""
    from research import REGIMES

    identity = archive.get('archive_sha256')
    source = archive.get('source_sha256')
    require(archive.get('format') == FORMAT and archive.get('classification') == CLASSIFICATION
            and isinstance(identity, str) and identity == digest(
                {k: v for k, v in archive.items() if k != 'archive_sha256'})
            and isinstance(source, str) and len(source) == 64 and set(source) <= set('0123456789abcdef'),
            'invalid legacy diagnostic archive')
    require(origin in ('historical', 'synthetic') and scope in REGIMES, 'invalid diagnostic planning scope')
    findings = archive.get('findings')
    require(isinstance(findings, dict)
            and all(type(findings.get(code)) is int and 0 <= findings[code] <= MAX_ROWS for code in DESIGN),
            'invalid legacy diagnostic findings')
    staged = []
    with db(path, True) as c:
        require(get(c, 'state_role') == 'research' and c.execute('PRAGMA user_version').fetchone()[0] == SCHEMA_VERSION,
                'diagnostic staging requires a current, explicitly research-only store')
        install(c)
        for code in DESIGN:
            if not findings[code]:
                continue
            ident = digest([KIND, FORMAT, identity, origin, scope, code])
            row = dict(format=FORMAT, classification=CLASSIFICATION, archive_sha256=identity,
                       source_sha256=source, origin=origin, scope=scope, finding=code)
            if read(c, KIND, ident) is None:
                append(c, KIND, ident, row)
                staged.append(ident)
    return dict(archive_sha256=identity, staged=staged)


def questions(c, origin, scope, protocol=None):
    """Offer one question per finding, excluding previously tested overlapping panels."""
    rows = c.execute("""SELECT id FROM experiment_records WHERE rowid IN (
        SELECT min(rowid) FROM experiment_records WHERE kind=?
        AND json_extract(body,'$.origin')=? AND json_extract(body,'$.scope')=?
        GROUP BY json_extract(body,'$.finding')) ORDER BY rowid LIMIT ?""",
                     (KIND, origin, scope, len(DESIGN))).fetchall()
    questions = []
    for ident, in rows:
        item = needed(c, KIND, ident)
        code = item['finding']
        if protocol is not None and c.execute("""SELECT 1 FROM experiment_records
            WHERE kind='exploratory_registration' AND json_extract(body,'$.origin')=?
            AND json_extract(body,'$.scope')=? AND json_extract(body,'$.context.question.finding')=?
            AND (json_extract(body,'$.input_id')=? OR
                 (julianday(json_extract(body,'$.protocol.start')) <= julianday(?)
                  AND julianday(json_extract(body,'$.protocol.end')) >= julianday(?))) LIMIT 1""",
                                                (origin, scope, code, protocol['input_id'],
                                                 protocol['end'], protocol['start'])).fetchone():
            continue
        lane, actions = DESIGN[code]
        questions.append(dict(item, id=ident, domain='legacy_diagnostic', reason=code,
                              subject='legacy_diagnostic/' + code, retest=QUESTIONS[code], lane=lane,
                              actions=actions, priority=65))
    return questions


def for_action(questions, ordinary, lane, action):
    """Associate a question only with a study that can address it."""
    if ordinary and ordinary['reason'] == 'contradiction':
        return ordinary
    return next((q for q in questions if q['lane'] == lane and action in q['actions']), ordinary)


def weight(questions, ordinary, lane, action):
    question = for_action(questions, ordinary, lane, action)
    return 4 if question is not ordinary else 0
