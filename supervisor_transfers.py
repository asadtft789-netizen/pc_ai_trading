"""Convert authenticated proposals and broker facts to the shared transfer contract."""
from decimal import Decimal, DecimalException
from types import SimpleNamespace
import hmac
import json

from config import PAPER_EQUITIES
from evidence_provision import supported_strategy
from execution_transfer import authenticate, policy_id, receive, require, sha, stage
from experiment_store import append, needed, read
from hourly_features import FEATURE_VERSION
from learning_loop import digest
from paper_order_policy import age, instant
from paper_store import amt, db, get, key, put, stamp
from strategy_worker import FEATURES
from supervisor_activation import _recovery, _routing
import statistical_release

DECISION_FIELDS = {'symbol', 'strategy', 'regime', 'interval_start', 'interval_end', 'published_at',
                   'decided_at', 'feature_version', 'flags', 'atr', 'target', 'observation'}


def active_policy(c, regime, strategy):
    routing = _routing(c)
    if regime not in routing['scopes']:
        return None
    target = regime if routing['scopes'][regime] is not None else 'global'
    current = routing['global'] if target == 'global' else routing['scopes'][target]
    reference = get(c, 'active_certificate_' + target)
    if current != strategy or not reference or not get(c, 'activation_consumed_' + reference):
        return None
    activation = needed(c, 'supervisor_activation', reference)
    bundle = needed(c, 'supervisor_approved_bundle', reference)
    approval = needed(c, 'supervisor_admission', reference)
    cert = needed(c, 'certificate', reference)
    spec = bundle['campaign']['candidates'][cert['candidate']]['spec']
    if (activation.get('strategy') != current or activation.get('recovery_generation') != _recovery(c)
            or activation['routing']['generation'] > routing['generation']
            or cert != bundle['certificate'] or approval['bundle'] != digest(bundle)
            or not statistical_release.released(cert['protocol'])):
        return None
    supported_strategy(spec, current)
    return spec


OBSERVATION_FIELDS = DECISION_FIELDS - {'strategy', 'target', 'observation'}


def record_observation(executor, observation, signature):
    """Accept a separately authenticated completed feature observation."""
    require(executor.evidence_trust is not None, 'independent feature verifier required')
    with executor._writer_operation(), db(executor.path, True) as c:
        require(executor._fence_current(c) and get(c, 'state_role') == 'supervisor',
                'feature intake requires supervisor authority')
        require(set(observation) == {'feature', 'account', 'policy', 'owner_generation', 'recovery_generation'}
                and set(observation['feature']) - {'numeric'} == OBSERVATION_FIELDS
                and observation['account'] == get(c, 'writer_account_hash')
                and observation['policy'] == policy_id(executor.policy)
                and observation['owner_generation'] == int(get(c, 'writer_generation'))
                and observation['recovery_generation'] == _recovery(c),
                'invalid feature observation binding')
        require(sha(signature) and hmac.compare_digest(signature, authenticate(
                executor.evidence_trust.key('verifier'), 'phoenix-decision-feature/v1', observation)),
                'untrusted feature verification')
        identity = digest(observation)
        append(c, 'supervisor_feature', identity, observation)
        return identity


def _validated_fact(c, event, checked):
    payload = event['payload']
    require(set(payload) - {'numeric'} == DECISION_FIELDS and payload['symbol'] in PAPER_EQUITIES
            and type(payload['target']) is int and payload['target'] in (0, 1)
            and sha(payload['observation']) and payload['feature_version'] == FEATURE_VERSION,
            'unsupported decision payload')
    observation = needed(c, 'supervisor_feature', payload['observation'])
    channel = event['channel']
    require(observation['feature'] == {k: payload[k] for k in set(payload) - {'strategy', 'target', 'observation'}}
            and all(observation[field] == channel[field] for field in
                    ('account', 'policy', 'owner_generation', 'recovery_generation')),
            'decision differs from independently verified features')
    routing = _routing(c)
    require(event['routing_generation'] == routing['generation'], 'stale decision routing')
    spec = active_policy(c, payload['regime'], payload['strategy'])
    require(spec is not None, 'no authenticated active policy')
    flags = payload['flags']
    require(set(flags) == set(FEATURES) and all(type(v) is bool for v in flags.values()),
            'incomplete decision feature flags')
    compiled = supported_strategy(spec, payload['strategy'])
    numeric = payload.get('numeric', {})
    require(isinstance(numeric, dict) and all(isinstance(v, str) and len(v) <= 80 for v in numeric.values()),
            'invalid numeric features')
    expected, = compiled.targets([SimpleNamespace(flags=tuple(flags[name] for name in FEATURES),
                                                   numeric=tuple((k, Decimal(v)) for k, v in numeric.items()))])
    require(payload['target'] == expected, 'decision differs from independently evaluated strategy')
    start, end, published, decided = (stamp(payload[name]) for name in
                                      ('interval_start', 'interval_end', 'published_at', 'decided_at'))
    require(stamp(event['at']) == decided and (instant(end) - instant(start)).total_seconds() == 3600
            and 0 <= (instant(published) - instant(end)).total_seconds() <= 120
            and 0 <= (instant(decided) - instant(published)).total_seconds() <= 30
            and 0 <= age(end, checked) <= 300, 'stale or inconsistent decision time')
    return {'symbol': payload['symbol'], 'strategy': payload['strategy'], 'regime': payload['regime'],
            'interval_start': start, 'interval_end': end, 't': end, 'received_at': published,
            'decided_at': decided, 'target': expected, 'atr': str(amt(payload['atr'], True)),
            'feature_version': FEATURE_VERSION, 'content_hash': payload['observation'],
            'routing_generation': routing['generation'], 'event': digest(event),
            'owner_generation': channel['owner_generation'], 'recovery_generation': channel['recovery_generation'],
            'policy': channel['policy']}


def import_decision(executor, channel, packet):
    """A proposal can populate a supervised decision only through an admitted route."""
    require(channel.kind == 'decision' and channel.policy == policy_id(executor.policy),
            'unexpected proposal channel or execution policy')
    with executor._writer_operation(), db(executor.path, True) as c:
        require(executor._fence_current(c), 'supervisor fence required')
        acquire = executor.clock()

        def apply(c, event):
            try:
                fact = _validated_fact(c, event, acquire)
                latest = current_decision(c, fact['symbol'])
                require(latest is None or fact['t'] > latest['t'], 'decision already superseded')
            except (ValueError, KeyError, TypeError, DecimalException):
                append(c, 'supervisor_decision_rejection', digest(event),
                       {'fact': event['fact'], 'at': stamp(acquire)})
                return 'rejected'
            identity = key('transfer-decision', fact['symbol'], fact['t'])
            append(c, 'supervisor_decision', identity, fact)
            put(c, 'transferred_decision_' + fact['symbol'], identity)
            return 'accepted'

        ack = receive(c, channel, packet, apply, checked_at=stamp(acquire))
        require(executor._fence_current(c), 'supervisor fence changed at decision commit')
        return ack


def current_decision(c, symbol):
    ref = get(c, 'transferred_decision_' + symbol)
    return read(c, 'supervisor_decision', ref) if ref else None


def export_facts(c, channel, activities, at, policy):
    """Stage only corroborated fill and fee facts, without recalculating money."""
    require(channel.kind == 'execution_fact' and channel.policy == policy_id(policy),
            'unexpected execution export channel or policy')
    for activity in activities:
        fill = c.execute("""SELECT f.id AS fill_id,i.id AS client_order_id,i.lot AS lot_id,i.symbol,
            i.side,i.strategy,f.at AS fill_at,f.qty AS quantity,f.price,e.manifest
            FROM fills f JOIN intents i ON f.intent=i.id
            LEFT JOIN execution_limits e ON i.id=e.intent WHERE f.id=?""", (activity['id'],)).fetchone()
        require(fill is not None, 'export cannot precede fill confirmation')
        fact = dict(fill)
        manifest = json.loads(fact.pop('manifest') or '{}')
        generation = manifest.get('route_generation', 0)
        if manifest.get('regime'):
            fact['regime'] = manifest['regime']
        stage(c, channel, fact=digest(['fill', fill['fill_id']]), event_at=fill['fill_at'], published_at=at,
              routing_generation=generation, payload={'type': 'fill', **fact})
        fee = c.execute('SELECT fee,observed_at FROM portfolio_fees WHERE fill=?', (fill['fill_id'],)).fetchone()
        if fee is not None:
            stage(c, channel, fact=digest(['fee', fill['fill_id']]), event_at=fee['observed_at'], published_at=at,
                  routing_generation=generation, payload={'type': 'fee', **fact, **dict(fee)})


    for order in c.execute("""SELECT i.id, i.symbol, i.strategy, i.qty, e.manifest
            FROM intents i LEFT JOIN execution_limits e ON i.id=e.intent
            WHERE i.state='canceled' AND i.broker IS NOT NULL ORDER BY i.id"""):
        identity = digest(['cancel', order['id']])
        fact = read(c, 'supervisor_cancel_fact', identity)
        if fact is None:
            filled = sum((Decimal(r[0]) for r in c.execute('SELECT qty FROM fills WHERE intent=?',
                                                     (order['id'],))), Decimal(0))
            remaining = amt(order['qty'], True) - filled
            require(remaining >= 0, 'cancellation exceeds original quantity')
            manifest = json.loads(order['manifest'] or '{}')
            fact = {'at': at, 'routing': manifest.get('route_generation', 0),
                    'payload': {'type': 'cancel', 'client_order_id': order['id'], 'symbol': order['symbol'],
                                'strategy': order['strategy'], 'remaining_quantity': str(remaining),
                                'regime': manifest.get('regime', 'unknown')}}
            append(c, 'supervisor_cancel_fact', identity, fact)
        stage(c, channel, fact=identity, event_at=fact['at'], published_at=at,
              routing_generation=fact['routing'], payload=fact['payload'])
