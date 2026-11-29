"""Research effects for authenticated supervisor facts.

Only a verified transfer receiver may call the adapter, inside its inbox transaction.
The adapter has no filesystem, broker, supervisor-store or credential access.
"""
import re
from decimal import Decimal, localcontext

from itertools import islice

from execution_transfer import receive
from experiment_store import ExperimentIntegrityError, append, read
from learning_loop import digest
from paper_store import db, get, now, stamp
from research_memory import install_memory, record_question, remember

AMOUNT = re.compile(r'-?\d{1,64}(?:\.\d{1,64})?(?:[eE][+-]?\d{1,3})?\Z')
KINDS = {'fill', 'cancel', 'fee', 'closed_episode', 'abstention'}


def _need(ok, message):
    if not ok:
        raise ExperimentIntegrityError(message)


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
    strategy = _id(facts.get('strategy_id'))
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
        if gross:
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
    receipt = remember(c, origin=origin, scope=scope, subject=subject, source_id=record_id,
                       kind=memory_kind, direction=direction,
                       facts=dict(facts, **extra, source_id=source, policy_id=policy, transfer_kind=kind),
                       uncertainty='An attributed decision or execution fact is observational. '
                                   'A single outcome cannot identify a causal effect or intervention benefit.',
                       retest=retest)
    if memory_kind == 'loss' or kind == 'abstention':
        reason = 'failure_investigation' if memory_kind == 'loss' else 'abstention_counterfactual'
        record_question(c, origin, scope, subject, reason, retest)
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


def _apply_packet(c, body, origin):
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
    common = dict(event_id=body['fact'], symbol=payload.get('symbol'), strategy_id=payload.get('strategy'),
                  scope=payload.get('regime') or 'unknown')
    if kind in ('fill', 'fee'):
        common.update(order_id=payload.get('client_order_id'), lot_id=payload.get('lot_id'),
                      side=payload.get('side'), quantity=payload.get('quantity'),
                      price=payload.get('price'), fill_at=stamp(payload['fill_at']))
    if kind == 'fill':
        facts = dict(common, event_id=payload.get('fill_id'), source_fact_id=body['fact'])
        _need(facts['fill_at'] == body['at'], 'fill timestamp does not match source event')
    elif kind == 'fee':
        facts = dict(common, fill_id=payload.get('fill_id'), amount_usd=payload.get('fee'),
                     corrects=payload.get('corrects'))
        _need(stamp(payload['observed_at']) == body['at'], 'fee timestamp does not match source event')
    elif kind == 'cancel':
        facts = dict(common, order_id=payload.get('client_order_id'),
                     remaining_quantity=payload.get('remaining_quantity'))
    else:
        facts = dict(common, decision_id=payload.get('decision_id'), reason=payload.get('reason'))

    _apply_confirmed_outcome(c, provenance=provenance, kind=kind, facts=facts)
    if kind == 'fill' and facts['side'] == 'sell':
        _close_if_flat(c, provenance, facts)


def receive_outcome(path, channel, packet, *, origin, checked_at=None):
    """Return the authenticated acknowledgment only after evidence and inbox commit."""
    if origin not in ('synthetic', 'paper') or channel.kind != 'execution_fact':
        raise ValueError('invalid outcome subscription')
    with db(path, True) as c:
        # Keep origin with the trusted subscription to prevent cross-generation relabeling.
        subscription = digest([channel.source, channel.destination, channel.account])
        old = read(c, 'supervisor_outcome_subscription', subscription)
        if old is not None:
            _need(old['origin'] == origin, 'outcome source origin changed')
        ack = receive(c, channel, packet, lambda conn, body: _apply_packet(conn, body, origin),
                      checked_at=checked_at or now())
        append(c, 'supervisor_outcome_subscription', subscription, {'origin': origin})
    return ack


def drain_outcomes(path, channel, packets, publish_ack, *, origin, limit=32):
    """Bound service intake and retry unacknowledged packets from the immutable stream."""
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError('invalid outcome intake limit')
    received = 0
    for packet in islice(packets, limit):
        publish_ack(receive_outcome(path, channel, packet, origin=origin))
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
