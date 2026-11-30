"""Research effects for authenticated supervisor facts.

Only a verified transfer receiver may call the adapter, inside its inbox transaction.
The adapter has no filesystem, broker, supervisor-store or credential access.
"""
import re
from decimal import Decimal, localcontext

from itertools import islice

from execution_transfer import _position, _role, receive, sha, valid_packet
from experiment_store import ExperimentIntegrityError, append, needed, read
from learning_loop import digest
from paper_confirmation import PaperConfirmation, PaperEvidencePending, PaperEvidenceRejected
from paper_store import db, get, now, stamp
from research_memory import install_memory, record_question, remember

AMOUNT = re.compile(r'-?\d{1,64}(?:\.\d{1,64})?(?:[eE][+-]?\d{1,3})?\Z')
KINDS = {'fill', 'cancel', 'fee', 'closed_episode', 'abstention'}
SCOPES = frozenset(('trend_up', 'trend_down', 'range_quiet', 'vol_expansion', 'unknown'))
PAPER_CONFIRMATION = 'paper_fact_confirmation/v1'
PAPER_CLOSURE = 'paper_lot_confirmation/v1'
PAPER_REVISION = 'paper_episode_revision/v1'
PAPER_QUESTION = 'paper_question_source/v1'
PAPER_REVOKED = 'paper_fact_revocation/v1'


class OutcomeFactError(ExperimentIntegrityError):
    """The source fact cannot be safely applied to the research ledger."""


def _need(ok, message):
    if not ok:
        raise OutcomeFactError(message)


def _id(text):
    _need(isinstance(text, str) and 0 < len(text) <= 180, 'invalid outcome identifier')
    return text


def _money(text, minimum=Decimal('0'), *, positive=False):
    _need(isinstance(text, str) and AMOUNT.fullmatch(text), 'outcome amount requires exact decimal text')
    value = Decimal(text)
    _need(-64 <= value.as_tuple().exponent <= 64 and value.adjusted() <= 64,
          'outcome amount exceeds supported precision')
    _need((minimum is None or value >= minimum) and (not positive or value > 0), 'invalid outcome amount')
    return value


def _reference(c, kind, stream, ident):
    return read(c, 'supervisor_outcome_' + kind, digest([stream, ident]))


def _current_fee(c, stream, fill):
    row = c.execute("""SELECT id FROM experiment_records WHERE kind='supervisor_outcome_fee'
        AND json_extract(body,'$.stream')=? AND json_extract(body,'$.facts.fill_id')=?
        ORDER BY rowid DESC LIMIT 1""", (stream, fill)).fetchone()
    return read(c, 'supervisor_outcome_fee', row[0]) if row else None


def _episode(c, stream, facts):
    fill_ids = facts['fill_ids']
    _need(isinstance(fill_ids, list) and 2 <= len(fill_ids) <= 256
          and len(set(fill_ids)) == len(fill_ids), 'invalid episode fill references')
    fills = [_reference(c, 'fill', stream, _id(fill)) for fill in fill_ids]
    _need(all(row is not None and all(row['facts'][attr] == facts[attr]
                                        for attr in ('lot_id', 'strategy_id', 'symbol')) for row in fills),
          'episode fill ownership mismatch')
    fees = [_current_fee(c, stream, fill) for fill in fill_ids]
    with localcontext() as ctx:
        ctx.prec = 272
        qty = signed_value = Decimal('0')
        bought = sold = False
        # A signed envelope can contain a partial order. Only a flat, attributed lot becomes a lesson.
        for row in fills:
            fill = row['facts']
            direction = 1 if fill['side'] == 'buy' else -1
            bought |= direction == 1
            sold |= direction == -1
            amount = Decimal(fill['quantity']) * direction
            qty += amount
            _need(qty >= 0, 'episode exits exceed confirmed quantity')
            signed_value += amount * Decimal(fill['price'])
        _need(qty == 0 and bought and sold, 'episode has unresolved exposure')
        gross = -signed_value
        _need(gross == _money(facts['gross_usd'], None), 'episode gross does not match confirmed fills')
        confirmed_fees = sum((Decimal(row['facts']['amount_usd']) for row in fees), Decimal('0')) if all(fees) else None
        net = str(gross - confirmed_fees) if confirmed_fees is not None else None
    return dict(confirmed_fee_ids=[row['facts']['event_id'] for row in fees if row],
                confirmed_fees_usd=str(confirmed_fees) if confirmed_fees is not None else None, net_usd=net)


def _apply_confirmed_outcome(c, *, provenance, kind, facts):
    """Return an idempotent learning receipt. The transport commits the acknowledgment."""
    _need(c.in_transaction and get(c, 'state_role') == 'research', 'research inbox transaction required')
    dest = get(c, 'operational_store_id')
    _need(dest is not None and provenance.get('destination_store') == dest
          and provenance.get('source_role') == 'supervisor' and provenance.get('destination_role') == 'research'
          and provenance.get('source_store') != dest, 'outcome store binding mismatch')
    source, account, policy = (_id(provenance.get(k)) for k in ('source_store', 'account', 'policy'))
    origin = provenance.get('origin')
    if origin == 'paper':
        _need(provenance.get('verification') and read(c, PAPER_CONFIRMATION, provenance['verification']),
              'independently confirmed paper source required')
    _need(origin in ('synthetic', 'paper') and kind in KINDS, 'unsupported outcome origin or kind')
    for counter in ('sequence', 'routing_generation', 'recovery_generation', 'owner_generation'):
        value = provenance.get(counter)
        _need(type(value) is int and value >= (1 if counter == 'sequence' else 0), 'invalid transfer counter')
    observed = stamp(provenance['event_at'])
    _need(stamp(provenance['published_at']) >= observed, 'outcome published before observation')
    stream = digest([source, account, dest, origin])
    event_id = _id(facts.get('event_id'))
    record_id = digest([stream, event_id])
    prior = _reference(c, kind, stream, event_id)
    if prior is not None:
        _need(prior['facts'] == facts and prior['provenance'] == provenance, 'conflicting outcome revision')
        return prior['receipt']
    _need(read(c, 'supervisor_outcome_identity', record_id) is None, 'outcome event reused with another kind')

    scope = _id(facts.get('scope'))
    if origin == 'paper':
        from config import PAPER_EQUITIES

        _need(scope in SCOPES
              and facts['symbol'] in PAPER_EQUITIES, 'unsupported paper observation context')
    strategy = ('unassigned' if kind == 'abstention' and facts.get('strategy_id') is None
                else _id(facts.get('strategy_id')))
    _id(facts.get('symbol'))
    extra = {}
    direction = 'unknown'
    memory_kind = 'observation'
    if kind == 'fill':
        lot = _id(facts.get('lot_id'))
        _need(read(c, 'supervisor_outcome_closed_lot', digest([stream, lot])) is None,
              'confirmed fill arrived for a previously closed lot')
        _id(facts.get('order_id'))
        _need(facts.get('side') in ('buy', 'sell'), 'unsupported fill side')
        _money(facts.get('quantity'), positive=True)
        _money(facts.get('price'), positive=True)
    elif kind == 'cancel':
        _id(facts.get('order_id'))
        _money(facts.get('remaining_quantity'))
    elif kind == 'fee':
        fill_id = _id(facts.get('fill_id'))
        fill = _reference(c, 'fill', stream, fill_id)
        _need(fill and all(fill['facts'][attr] == facts[attr] for attr in
                           ('strategy_id', 'symbol', 'order_id', 'lot_id', 'side', 'fill_at'))
              and Decimal(fill['facts']['quantity']) == _money(facts['quantity'], positive=True)
              and Decimal(fill['facts']['price']) == _money(facts['price'], positive=True),
              'fee has no matching confirmed fill')
        if origin == 'paper':
            _need(fill['provenance'].get('verification') is not None
                  and fill['provenance']['strategy_version'] == provenance['strategy_version']
                  and fill['provenance']['policy'] == policy and fill['facts']['scope'] == scope
                  and fill['facts'].get('reported_scope') == facts.get('reported_scope'),
                  'fee differs from independently verified paper fill context')
        _money(facts.get('amount_usd'))
        previous = _current_fee(c, stream, fill_id)
        _need(facts.get('corrects') == (previous['facts']['event_id'] if previous else None),
              'fee correction must cite the latest confirmed fee')
        if previous:
            extra['prior_amount_usd'] = previous['facts']['amount_usd']
    elif kind == 'closed_episode':
        lot = _id(facts.get('lot_id'))
        lot_identity = digest([stream, lot])
        _need(read(c, 'supervisor_outcome_closed_lot', lot_identity) is None, 'lot closure already recorded')
        extra = _episode(c, stream, facts)
        gross = Decimal(facts['gross_usd'])
        if gross and origin == 'synthetic':
            memory_kind, direction = ('win', 'supports') if gross > 0 else ('loss', 'challenges')
        append(c, 'supervisor_outcome_closed_lot', lot_identity, {'event_id': event_id})
    elif kind == 'abstention':
        _id(facts.get('decision_id'))
        _id(facts.get('reason'))
        memory_kind = 'abstention'

    install_memory(c)
    subject = ('gross_episode/' if kind == 'closed_episode' else 'supervisor_outcome/') + strategy
    retest = ('Compare separately observed, comparable decisions and execution costs. '
              'Review later fee revisions by their original source identity.')
    paper_source = {key: provenance[key] for key in ('verification', 'receipt_at', 'source_received_at',
                                                      'strategy_version', 'account', 'event_at')} if origin == 'paper' else {}
    receipt = remember(c, origin=origin, scope=scope, subject=subject, source_id=record_id,
                       kind=memory_kind, direction=direction,
                       facts=dict(facts, **extra, **paper_source, source_id=source, policy_id=policy, transfer_kind=kind),
                       evidence_set=digest([stream, facts.get('lot_id') or event_id]) if origin == 'paper' else None,
                       uncertainty='An attributed decision or execution fact is observational. '
                                   'A single outcome cannot identify a causal effect or intervention benefit.',
                       retest=retest)
    if memory_kind == 'loss' or kind == 'abstention' or (origin == 'paper' and kind == 'cancel'):
        reason = 'abstention_counterfactual' if kind == 'abstention' else 'failure_investigation'
        question = record_question(c, origin, scope, subject, reason, retest)
        if origin == 'paper':
            append(c, PAPER_QUESTION, digest([question, receipt]), dict(question=question, evidence=receipt))
    append(c, 'supervisor_outcome_identity', record_id, {'kind': kind})
    append(c, 'supervisor_outcome_' + kind, record_id,
           dict(stream=stream, facts=facts, provenance=provenance, receipt=receipt))
    append(c, 'supervisor_learning_note', record_id,
           dict(evidence_id=receipt, origin=origin, kind=kind, event_id=event_id))
    return receipt


def _close_if_flat(c, provenance, fill):
    stream = digest([provenance[k] for k in ('source_store', 'account', 'destination_store', 'origin')])
    fills = [read(c, 'supervisor_outcome_fill', row[0])['facts'] for row in c.execute(
        """SELECT id FROM experiment_records WHERE kind='supervisor_outcome_fill'
           AND json_extract(body,'$.stream')=? AND json_extract(body,'$.facts.lot_id')=?
           ORDER BY rowid""", (stream, fill['lot_id']))]
    _need(len(fills) <= 256, 'too many fills in one confirmed lot')
    with localcontext() as ctx:
        ctx.prec = 272
        qty = gross = Decimal('0')
        for item in fills:
            amount = Decimal(item['quantity']) * (1 if item['side'] == 'buy' else -1)
            qty += amount
            gross -= amount * Decimal(item['price'])
            _need(qty >= 0, 'episode exits exceed observed confirmed quantity')
        if qty == 0:
            _apply_confirmed_outcome(c, provenance=provenance, kind='closed_episode', facts={
                **{k: fill[k] for k in ('symbol', 'strategy_id', 'scope', 'lot_id')},
                'event_id': digest(['closed', fill['lot_id']]), 'gross_usd': format(gross, 'f'),
                'fill_ids': [entry['event_id'] for entry in fills],
            })


def _paper_fills(c, stream, lot):
    rows = c.execute("""SELECT id FROM experiment_records WHERE kind='supervisor_outcome_fill'
        AND json_extract(body,'$.stream')=? AND json_extract(body,'$.facts.lot_id')=?
        ORDER BY rowid LIMIT 257""", (stream, lot)).fetchall()
    fills = [needed(c, 'supervisor_outcome_fill', ident) for ident, in rows]
    _need(len(fills) <= 256 and all(fill['provenance'].get('verification') for fill in fills),
          'paper lot exceeds its bound or lacks verified fills')
    return {entry['facts']['event_id']: entry for entry in fills}


def _paper_episode(c, stream, lot, trigger):
    lot_identity = digest([stream, lot])
    closure = read(c, PAPER_CLOSURE, lot_identity)
    if closure is None:
        return
    fills = _paper_fills(c, stream, lot)
    ids = closure['fill_ids']
    _need(set(fills) <= set(ids), 'paper fills outside independently confirmed lot')
    if len(fills) != len(ids):
        return
    ordered = [fills[ident] for ident in ids]
    terminal = ordered[-1]
    provenance, final = terminal['provenance'], terminal['facts']
    _need(all(item['provenance']['policy'] == provenance['policy']
              and item['provenance']['strategy_version'] == provenance['strategy_version']
              and item['facts']['scope'] == final['scope']
              and item['facts'].get('reported_scope') == final.get('reported_scope') for item in ordered)
          and [item['facts']['fill_at'] for item in ordered] == sorted(item['facts']['fill_at'] for item in ordered),
          'inconsistent verified paper lot context')
    if _revoked(c, [item['provenance']['verification'] for item in ordered]):
        return
    closed = read(c, 'supervisor_outcome_closed_lot', lot_identity)
    if closed is None:
        with localcontext() as ctx:
            ctx.prec = 272
            gross = sum((Decimal(item['facts']['quantity']) * Decimal(item['facts']['price'])
                         * (1 if item['facts']['side'] == 'sell' else -1) for item in ordered), Decimal('0'))
        closure_facts = {k: final[k] for k in ('symbol', 'strategy_id', 'scope', 'lot_id')}
        closure_facts.update(event_id=digest(['closed', lot]), gross_usd=format(gross, 'f'), fill_ids=ids)
        closure_receipt = _apply_confirmed_outcome(c, provenance=provenance, kind='closed_episode', facts=closure_facts)
    else:
        closure_event = _reference(c, 'closed_episode', stream, closed['event_id'])
        closure_facts, closure_receipt = closure_event['facts'], closure_event['receipt']
    _revise_paper_episode(c, lot_identity, stream, closure_facts, closure_receipt, ordered, trigger)


def _revise_paper_episode(c, lot, stream, closure, receipt, ordered, trigger):
    current = _episode(c, stream, closure)
    estimates = [fill['facts'].get('estimated_fee_usd') for fill in ordered]
    fees = [_current_fee(c, stream, fill['facts']['event_id']) for fill in ordered]
    if _revoked(c, [fee['provenance']['verification'] for fee in fees if fee]):
        return
    with localcontext() as ctx:
        ctx.prec = 272
        estimated = str(sum(map(Decimal, estimates), Decimal('0'))) if all(value is not None for value in estimates) else None
        known_fees = str(sum((Decimal(fee['facts']['amount_usd']) for fee in fees if fee), Decimal('0')))
    previous = c.execute("""SELECT id FROM experiment_records WHERE kind=?
        AND json_extract(body,'$.lot')=? ORDER BY rowid DESC LIMIT 1""", (PAPER_REVISION, lot)).fetchone()
    prior_id = previous[0] if previous else None
    prior = needed(c, PAPER_REVISION, prior_id) if prior_id else None
    net = current['net_usd']
    outcome = 'unresolved_costs' if net is None else ('win' if Decimal(net) > 0 else
                                                      'loss' if Decimal(net) < 0 else 'flat')
    if prior and all(prior[key] == value for key, value in current.items()):
        return
    contested = bool(prior and (prior['contested'] or
                     (prior['net_usd'] is not None and net is not None and prior['outcome'] != outcome)))
    confirmations = [fact['provenance']['verification'] for fact in (*ordered, *(fee for fee in fees if fee))]
    body = dict(current, origin='paper', lot=lot, scope=closure['scope'], strategy=closure['strategy_id'],
                prior=prior_id, evidence=receipt, trigger=trigger, gross_usd=closure['gross_usd'],
                estimated_fees_usd=estimated, known_fees_usd=known_fees, unresolved_fees=fees.count(None),
                outcome=outcome, contested=contested, confirmations=confirmations)
    append(c, PAPER_REVISION, digest([lot, trigger, prior_id]), body)
    reason = ('fee_sensitivity' if contested else 'failure_investigation' if outcome == 'loss' else
              'fee_resolution' if net is None else 'outcome_retest')
    question = record_question(c, 'paper', closure['scope'], 'gross_episode/' + closure['strategy_id'], reason,
                               'Compare matched, separately observed decisions and preserve the original fee revisions. '
                               'This trade cannot establish a causal advantage.')
    append(c, PAPER_QUESTION, digest([question, receipt]), dict(question=question, evidence=receipt))


def _apply_packet(c, body, origin, verification=None):
    channel = body['channel']
    payload = body['payload']
    kind = payload.get('type')
    _need(channel['kind'] == 'execution_fact' and kind in ('fill', 'fee', 'cancel', 'abstention'),
          'unsupported execution transfer')
    provenance = dict(source_role='supervisor', destination_role='research', source_store=channel['source'],
                      destination_store=channel['destination'], account=channel['account'],
                      policy=channel['policy'], recovery_generation=channel['recovery_generation'],
                      owner_generation=channel['owner_generation'],
                      routing_generation=body['routing_generation'], sequence=body['sequence'],
                      event_at=body['at'], published_at=body['published_at'], origin=origin)
    if verification is not None:
        claim, pin, accepted = verification
        ident = digest([channel['source'], body['fact']])
        append(c, PAPER_CONFIRMATION, ident, dict(claim=claim, catalog=pin, accepted_at=accepted))
        provenance.update(verification=ident, receipt_at=accepted, source_received_at=stamp(claim['received_at']),
                          strategy_version=claim['strategy_version'])
    common = dict(event_id=body['fact'], symbol=payload.get('symbol'), strategy_id=payload.get('strategy'),
                  scope=payload.get('regime') or 'unknown')
    if origin == 'paper' and _id(common['scope']) not in SCOPES:
        common.update(reported_scope=common['scope'], scope='unknown')
    if kind in ('fill', 'fee'):
        common.update(order_id=payload.get('client_order_id'), lot_id=payload.get('lot_id'),
                      side=payload.get('side'), quantity=payload.get('quantity'),
                      price=payload.get('price'), fill_at=stamp(payload['fill_at']))
    if kind == 'fill':
        facts = dict(common, event_id=payload.get('fill_id'), source_fact_id=body['fact'])
        _need(facts['fill_at'] == body['at'], 'fill timestamp does not match source event')
        if verification is not None and claim['estimated_fee_usd'] is not None:
            _money(claim['estimated_fee_usd'])
            facts['estimated_fee_usd'] = claim['estimated_fee_usd']
    elif kind == 'fee':
        facts = dict(common, fill_id=payload.get('fill_id'), amount_usd=payload.get('fee'),
                     corrects=payload.get('corrects'))
        _need(stamp(payload['observed_at']) == body['at'], 'fee timestamp does not match source event')
    elif kind == 'cancel':
        facts = dict(common, order_id=payload.get('client_order_id'),
                     remaining_quantity=payload.get('remaining_quantity'))
    else:
        facts = dict(common, decision_id=payload.get('decision_id'), reason=payload.get('reason'))

    receipt = _apply_confirmed_outcome(c, provenance=provenance, kind=kind, facts=facts)
    if origin == 'paper' and kind in ('fill', 'fee'):
        stream = digest([channel['source'], channel['account'], channel['destination'], origin])
        if kind == 'fill' and claim['closed_fill_ids'] is not None:
            append(c, PAPER_CLOSURE, digest([stream, facts['lot_id']]),
                   dict(fill_ids=claim['closed_fill_ids'], verification=provenance['verification']))
        _paper_episode(c, stream, facts['lot_id'], receipt)
    elif kind == 'fill' and facts['side'] == 'sell':
        _close_if_flat(c, provenance, facts)
    return receipt if origin == 'paper' else None


def retain_paper_revocations(path, channel, confirmation):
    """Preserve revoked accepted facts and invalidate their use in new experiments."""
    if confirmation is None:
        return
    revoked = [(fact, claim) for fact, claim in confirmation.entries().items()
               if isinstance(claim, dict) and claim.get('state') == 'revoked']
    if not revoked:
        return
    with db(path, True) as c:
        _role(c, channel, 'destination')
        for fact, claim in revoked:
            if not sha(fact) or not sha(claim.get('fingerprint')) or not sha(claim.get('source_sha256')):
                raise PaperEvidenceRejected('invalid paper revocation')
            identity = digest([channel.source, fact])
            accepted = read(c, PAPER_CONFIRMATION, identity)
            if accepted is None or read(c, PAPER_REVOKED, identity) is not None:
                continue
            if accepted['claim']['fingerprint'] != claim['fingerprint']:
                raise PaperEvidenceRejected('paper revocation differs from the accepted source')
            append(c, PAPER_REVOKED, identity, dict(fact=fact, catalog=confirmation.pin,
                                                   source_sha256=claim['source_sha256']))


def receive_outcome(path, channel, packet, *, origin, checked_at=None, confirmation=None):
    """Return the authenticated acknowledgment only after evidence and inbox commit."""
    if origin not in ('synthetic', 'paper') or channel.kind != 'execution_fact':
        raise ValueError('invalid outcome subscription')
    checked_at = stamp(checked_at or now())
    verification = None
    if origin == 'paper':
        _need(valid_packet(channel, packet), 'unauthenticated paper transfer')
        if type(confirmation) is not PaperConfirmation:
            raise PaperEvidencePending('independent paper confirmation is not provisioned')
        retain_paper_revocations(path, channel, confirmation)
        verification = (confirmation.confirm(packet['body'], checked_at), confirmation.pin, checked_at)
    with db(path, True) as c:
        # Keep origin with the trusted subscription to prevent cross-generation relabeling.
        subscription = digest([channel.source, channel.destination, channel.account])
        old = read(c, 'supervisor_outcome_subscription', subscription)
        if old is not None:
            _need(old['origin'] == origin, 'outcome source origin changed')
        if verification is not None:
            ident = digest([channel.source, packet['body']['fact']])
            if read(c, PAPER_REVOKED, ident) is not None:
                raise PaperEvidenceRejected('independent paper confirmation previously revoked')
            prior = read(c, PAPER_CONFIRMATION, ident)
            if prior is not None and prior['claim'] != verification[0]:
                raise PaperEvidenceRejected('paper confirmation changed for an accepted fact')
            if prior is None and read(c, 'transfer_applied_fact', digest(
                    [channel.kind, channel.source, packet['body']['fact']])) is not None:
                raise PaperEvidenceRejected('legacy unverified transfer cannot become a verified paper receipt')
            sequence = packet['body']['sequence']
            if type(sequence) is int and sequence > _position(c, 'transfer_inbox', channel) + 1:
                raise PaperEvidencePending('waiting for preceding supervisor facts')
            apply = lambda conn, body: _apply_packet(conn, body, origin, verification)
        else:
            apply = lambda conn, body: _apply_packet(conn, body, origin)
        ack = receive(c, channel, packet, apply, checked_at=checked_at)
        append(c, 'supervisor_outcome_subscription', subscription, {'origin': origin})
    return ack


def drain_outcomes(path, channel, packets, publish_ack, *, origin, limit=32, confirmation=None):
    """Bound service intake and retry unacknowledged packets from the immutable stream."""
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError('invalid outcome intake limit')
    received = 0
    for packet in islice(packets, limit):
        publish_ack(receive_outcome(path, channel, packet, origin=origin, confirmation=confirmation))
        received += 1
    return {'acknowledged': received}


def mirror_outcome_notes(path, ledger, *, limit=32):
    """Relay sources to the bound sidecar with idempotent note IDs and a durable cursor."""
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError('invalid learning mirror limit')
    with db(path) as c:
        rows = c.execute("""SELECT source.id FROM experiment_records source
            WHERE source.kind='supervisor_learning_note' AND NOT EXISTS (
                SELECT 1 FROM experiment_records receipt
                WHERE receipt.kind='supervisor_learning_mirror' AND receipt.id=source.id)
            ORDER BY source.rowid LIMIT ?""", (limit,)).fetchall()
        pending = [(ident, read(c, 'supervisor_learning_note', ident)) for ident, in rows]
    for ident, details in pending:
        ledger.note('supervisor-outcome/' + ident, 'lesson', details)
        with db(path, True) as c:
            append(c, 'supervisor_learning_mirror', ident, details)
    return len(pending)


def paper_evidence_subject(c, evidence, scope):
    """Return the active verified subject for an attributable paper outcome or decision."""
    item = c.execute("""SELECT id,kind FROM experiment_records
        WHERE kind IN ('supervisor_outcome_closed_episode','supervisor_outcome_abstention','supervisor_outcome_cancel')
        AND json_extract(body,'$.receipt')=? LIMIT 1""", (evidence,)).fetchone()
    if not item:
        return None
    record = needed(c, item['kind'], item['id'])
    provenance, facts = record['provenance'], record['facts']
    verification = provenance.get('verification')
    if (provenance['origin'] != 'paper' or facts['scope'] != scope or not verification
            or read(c, PAPER_CONFIRMATION, verification) is None or _revoked(c, [verification])):
        return None
    if item['kind'] == 'supervisor_outcome_closed_episode':
        latest = c.execute("""SELECT id FROM experiment_records WHERE kind=?
            AND json_extract(body,'$.evidence')=? ORDER BY rowid DESC LIMIT 1""", (PAPER_REVISION, evidence)).fetchone()
        if not latest or _revoked(c, needed(c, PAPER_REVISION, latest[0])['confirmations']):
            return None
        return 'gross_episode/' + facts['strategy_id']
    return 'supervisor_outcome/' + (facts['strategy_id'] or 'unassigned')


def verify_question_reference(c, reference, scope):
    """Require a scoped question and citation to independently admitted paper facts."""
    if read(c, PAPER_QUESTION, digest([reference['question'], reference['evidence']])) != reference:
        return False
    question = c.execute("""SELECT id,origin,scope,subject FROM research_questions WHERE id=?""",
                         (reference['question'],)).fetchone()
    return bool(question and (question['origin'], question['scope']) == ('paper', scope)
                and question['subject'] == paper_evidence_subject(c, reference['evidence'], scope))


def paper_question_is_active(c, question, scope):
    sources = c.execute("""SELECT id FROM experiment_records WHERE kind=?
        AND json_extract(body,'$.question')=? ORDER BY rowid DESC LIMIT 16""", (PAPER_QUESTION, question)).fetchall()
    return any(verify_question_reference(c, needed(c, PAPER_QUESTION, identity), scope) for identity, in sources)


def _revoked(c, identities):
    return any(read(c, PAPER_REVOKED, identity) is not None for identity in identities)


def paper_progress(c, scope, *, limit=8):
    """Read the latest sanctioned outcome revision and recent verified facts."""
    latest = c.execute("""SELECT id FROM experiment_records WHERE rowid IN (
        SELECT max(rowid) FROM experiment_records WHERE kind=? AND json_extract(body,'$.scope')=?
        GROUP BY json_extract(body,'$.lot')) ORDER BY rowid DESC LIMIT ?""",
                       (PAPER_REVISION, scope, limit)).fetchall()
    outcomes = []
    for ident, in latest:
        revision = needed(c, PAPER_REVISION, ident)
        outcomes.append(dict(revision, id=ident, revoked=_revoked(c, revision['confirmations'])))
    source = c.execute("""SELECT kind,id FROM experiment_records
        WHERE kind IN ('supervisor_outcome_fill','supervisor_outcome_fee','supervisor_outcome_cancel',
                       'supervisor_outcome_abstention')
        AND json_extract(body,'$.provenance.origin')='paper'
        AND json_extract(body,'$.provenance.verification') IS NOT NULL
        AND json_extract(body,'$.facts.scope')=? ORDER BY rowid DESC LIMIT ?""", (scope, limit)).fetchall()
    facts = []
    for kind, ident in source:
        event = needed(c, kind, ident)
        facts.append(dict(event, kind=kind.removeprefix('supervisor_outcome_'),
                          revoked=_revoked(c, [event['provenance']['verification']])))
    return dict(outcomes=outcomes, facts=facts)
