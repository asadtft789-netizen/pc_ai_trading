"""Receive Agent 2's attributed experimental episodes into private research memory."""
from decimal import Decimal, InvalidOperation
from pathlib import Path

from adaptive_research import _link
from experiment_store import ExperimentIntegrityError, append, needed, read
from learning_loop import digest
from paper_store import db
from research_memory import install_memory, record_question, remember

STREAM = 'adaptive_episode_stream'
RECEIPT = 'adaptive_episode_receipt'
IDENTITY = 'adaptive_episode_identity'


def _need(value, reason):
    if not value:
        raise ExperimentIntegrityError(reason)


def _money(text):
    _need(isinstance(text, str) and len(text) <= 96, 'invalid experimental episode money')
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise ExperimentIntegrityError('invalid experimental episode money') from None
    _need(amount.is_finite(), 'invalid experimental episode money')
    return amount


def _classify(body):
    """Distinguish a policy decision, simulated execution and a matched alternative."""
    if body['kind'] == 'paired/v2':
        if body.get('completeness') == 'observed_simulated_outcomes':
            delta = _money(body.get('left_minus_right_usd'))
            left, right = body.get('left_decision'), body.get('right_decision')
            if (left, right) == ('abstain', 'enter') and delta < 0 or (
                    (left, right) == ('enter', 'abstain') and delta > 0):
                return 'observation', 'unknown', 'missed_opportunity'
        return 'observation', 'unknown', 'paired_contrast'
    finished = body.get('outcome')
    if body.get('complete') is True and finished == 'closed':
        net = _money(body.get('net_usd'))
        if net < 0:
            return 'loss', 'challenges', 'failure_investigation'
        if net > 0:
            return 'win', 'supports', 'outcome_retest'
        return 'observation', 'unknown', 'flat_result'
    if body.get('decision_reason') in ('missing_features', 'unready_features', 'missing_atr'):
        return 'observation', 'unknown', 'entry_attribution'
    if body.get('decision') == 'abstain':
        return 'abstention', 'unknown', 'abstention_counterfactual'
    if finished == 'no_trade':
        if body.get('execution'):
            return 'rejection', 'unknown', 'failure_investigation'
        return 'observation', 'unknown', 'missed_opportunity'
    return 'observation', 'unknown', 'entry_attribution'


def _effect(c, experiment, origin, scope, identity, body):
    kind, direction, question = _classify(body)
    strategy = body.get('strategy') or body.get('arm') or 'paired'
    _need(isinstance(strategy, str) and 0 < len(strategy) <= 256, 'invalid replay strategy')
    opportunity = body.get('opportunity_id')
    _need(isinstance(opportunity, str) and 0 < len(opportunity) <= 256, 'missing opportunity identity')
    subject = 'experimental_episode/' + strategy
    retest = ('Compare the attributed decision with its registered alternative on distinct development observations. '
              'Account for path, availability and execution uncertainty.')
    receipt = remember(c, origin=origin, scope=scope, subject=subject, source_id=digest([experiment, identity]),
                       kind=kind, direction=direction,
                       facts={'experiment_id': experiment, 'source_episode_id': identity,
                              'classification': question, 'episode': body},
                       retest=retest, evidence_set=opportunity,
                       uncertainty='Experimental fills, costs and path model are simulated. Matched arms and overlapping '
                                   'opportunities are dependent. Any unmeasured outcome remains unknown.')
    _link(c, 'attributed_to', ('evidence', receipt), ('experiment', experiment), origin, scope)
    _link(c, 'observed_at', ('evidence', receipt), ('opportunity', opportunity), origin, scope)
    _link(c, 'assesses', ('evidence', receipt), ('strategy', strategy), origin, scope)
    if question in ('failure_investigation', 'missed_opportunity', 'abstention_counterfactual', 'entry_attribution'):
        qid = record_question(c, origin, scope, subject, question, retest)
        _link(c, 'raises', ('evidence', receipt), ('question', qid), origin, scope)
    return receipt


def checkpoint(c, experiment):
    prefix = experiment + '/'
    row = c.execute("SELECT id FROM experiment_records WHERE kind=? AND id LIKE ? ORDER BY id DESC LIMIT 1",
                    (RECEIPT, prefix + '%')).fetchone()
    return int(row[0][len(prefix):]) if row else 0


def _is_sha(value):
    return isinstance(value, str) and len(value) == 64 and all(ch in '0123456789abcdef' for ch in value)


def receive_rows(path, experiment, origin, scope, rows):
    """Commit a bounded replay page atomically, with content and sequence checks."""
    if not _is_sha(experiment) or origin not in ('synthetic', 'retained_development'):
        raise ValueError('invalid experimental replay binding')
    if not isinstance(rows, (list, tuple)) or len(rows) > 100:
        raise ValueError('expected at most 100 retained replay evidence rows')
    if not isinstance(scope, str) or not 0 < len(scope) <= 128:
        raise ValueError('invalid experimental research scope')
    domain = 'synthetic' if origin == 'synthetic' else 'historical'
    with db(path, True) as c:
        append(c, STREAM, experiment, dict(origin=domain, replay_origin=origin, scope=scope))
        install_memory(c)
        cursor = checkpoint(c, experiment)
        applied = 0
        for row in rows:
            seq, ident, body = (row[k] for k in ('sequence', 'id', 'body'))
            _need(type(seq) is int and 1 <= seq < 10**20 and _is_sha(ident) and isinstance(body, dict)
                  and body.get('kind') in ('episode/v2','paired/v2'), 'invalid replay evidence envelope')
            position = experiment + f'/{seq:020d}'
            content = digest(body)
            _need(row.get('experiment_id') == experiment and row.get('body_hash') == content
                  and body.get('id') == ident, 'changed experimental evidence binding')
            if seq <= cursor:
                old = needed(c, RECEIPT, position)
                _need((old['source_id'], old['body_digest']) == (ident, content),
                      'changed experimental evidence replay')
                continue
            _need(seq == cursor + 1, 'experimental evidence sequence gap')
            unique = digest([experiment, ident])
            _need(read(c, IDENTITY, unique) is None, 'experimental evidence identity reused')
            if body['kind'] == 'paired/v2':
                for peer in ('left_episode', 'right_episode'):
                    related = read(c, IDENTITY, digest([experiment, body.get(peer)]))
                    _need(related and related['kind'] == 'episode/v2'
                          and related['opportunity'] == body.get('opportunity_id'),
                          'paired evidence does not match retained episodes')
            evidence = _effect(c, experiment, domain, scope, ident, body)
            append(c, IDENTITY, unique, dict(sequence=seq, body_digest=content, kind=body['kind'],
                                             opportunity=body['opportunity_id']))
            append(c, RECEIPT, position, dict(source_id=ident, body_digest=content, evidence_id=evidence))
            cursor = seq
            applied += 1
    return dict(checkpoint=cursor, applied=applied)


def pull_replay(path, replay_store, experiment, origin, scope, *, limit=100):
    """Read the published replay feed from a distinct disposable store."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('invalid replay receipt limit')
    if Path(path).samefile(replay_store):
        raise ValueError('experience replay and research must use separate stores')
    from experience_replay import ENDPOINT, read_evidence, read_manifest

    manifest = read_manifest(replay_store, experiment)
    _need(manifest.get('endpoint') == ENDPOINT and manifest.get('origin') == origin
          and manifest.get('claim') == 'experimental_simulation_only', 'replay origin or endpoint mismatch')

    with db(path) as c:
        after = checkpoint(c, experiment)
    return receive_rows(path, experiment, origin, scope,
                        list(read_evidence(replay_store, experiment, after=after, limit=limit)))



def main():
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('research')
    parser.add_argument('replay')
    parser.add_argument('experiment')
    parser.add_argument('--origin', required=True, choices=('synthetic', 'retained_development'))
    parser.add_argument('--scope', required=True)
    args = parser.parse_args()
    print(json.dumps(pull_replay(args.research, args.replay, args.experiment, args.origin, args.scope)))


if __name__ == '__main__':
    main()
