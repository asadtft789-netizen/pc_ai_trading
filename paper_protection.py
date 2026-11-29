"""Verify the fake gateway's independent, position-level OCO protection.

A protected entry attaches stop and target instructions before the first fill.
An owned reduction participates in the same atomic, reduce-only group. The
development HTTP adapter deliberately implements neither operation.
"""
from dataclasses import dataclass
from decimal import Decimal

from paper_store import amt, db, key, now, put
from portfolio_policy import protection_prices


class ProtectionMismatch(ValueError):
    pass


@dataclass(frozen=True)
class ProtectedLot:
    account: str
    parent: str
    lot: str
    symbol: str
    asset_id: str
    quantity: Decimal
    stop: Decimal
    target: Decimal
    reduce_only_oco: bool


@dataclass(frozen=True)
class ProtectiveExit:
    account: str
    parent: str
    lot: str
    symbol: str
    asset_id: str
    kind: str
    quantity: Decimal
    broker_id: str
    parent_broker_id: str

    @property
    def client_id(self):
        return key('protected-exit', self.parent, self.kind)


def collect_protective_exits(path, broker, account):
    """Read independently generated broker exits; never dispatch a synthetic sale."""
    events = tuple(broker.protective_exits())
    seen = set()
    for event in events:
        if (not isinstance(event, ProtectiveExit) or event.account != account
                or event.kind not in ('stop', 'target') or event.parent in seen
                or not event.broker_id or not event.parent_broker_id):
            raise ProtectionMismatch('invalid native execution')
        order = broker.lookup(event.client_id)
        if (order.client_order_id != event.client_id or order.id != event.broker_id
                or order.parent_order_id != event.parent_broker_id or order.side != 'sell'
                or order.status != 'filled' or order.symbol != event.symbol or order.asset_id != event.asset_id
                or amt(order.qty, True) != amt(event.quantity, True)
                or amt(order.filled_qty) != event.quantity):
            raise ProtectionMismatch('unconfirmed native execution')
        seen.add(event.parent)
    return events


def record_protective_exits(c, events):
    """Bind a verified child to its original entry; activity replay owns all fills."""
    for event in events:
        parent = c.execute("""select i.*,e.account,e.asset_id,e.manifest from intents i
            join execution_limits e on e.intent=i.id where i.id=? and i.side='buy'""",
            (event.parent,)).fetchone()
        if (not parent or parent['broker'] != event.parent_broker_id or parent['lot'] != event.lot
                or parent['account'] != event.account or parent['asset_id'] != event.asset_id
                or parent['symbol'] != event.symbol or amt(parent['qty'], True) < event.quantity):
            raise ProtectionMismatch('unowned protection exit')
        expected = (parent['lot'], parent['symbol'], parent['strategy'], 'sell',
                    str(event.quantity.normalize()), parent['stop_gap'], 'filled', event.broker_id)
        old = c.execute('select lot,symbol,strategy,side,qty,stop_gap,state,broker from intents where id=?',
                        (event.client_id,)).fetchone()
        if old is None:
            c.execute('insert into intents(id,lot,symbol,strategy,side,qty,stop_gap,state,broker,created) '
                      'values(?,?,?,?,?,?,?,?,?,?)', (event.client_id, *expected, parent['created']))
            c.execute('insert into execution_limits(intent,account,asset_id,manifest,limit_price) '
                      'values(?,?,?,?,NULL)', (event.client_id, event.account, event.asset_id, parent['manifest']))
        elif tuple(old) != expected:
            raise ProtectionMismatch('conflicting native execution')


def verify_protection(path, broker, account, rows, require_fence):
    """After ledger replay, compare every confirmed open lot with independent coverage."""
    try:
        evidence = tuple(broker.protection_snapshot())
        if len(evidence) != len(rows):
            raise ProtectionMismatch('protection_count')
        with db(path) as c:
            for lot in rows:
                matches = [item for item in evidence if isinstance(item, ProtectedLot) and item.lot == lot['id']]
                if len(matches) != 1:
                    raise ProtectionMismatch('protection_identity')
                item = matches[0]
                identity = c.execute('select account,asset_id from execution_limits where intent=?',
                                     (item.parent,)).fetchone()
                if not identity or tuple(identity) != (item.account, item.asset_id):
                    raise ProtectionMismatch('protection_identity')
                qty = amt(lot['qty'], True)
                gap = amt(lot['gap'], True)
                _, target = protection_prices(amt(lot['basis'], True) / qty, gap)
                # A subsequent partial entry at a lower basis cannot widen the
                # stop. Derive the floor from confirmed entries even on restart.
                fills = c.execute("""select i.id,f.price,f.qty from fills f join intents i on i.id=f.intent
                    where i.lot=? and i.side='buy' order by f.at,f.id""", (lot['id'],))
                total = basis = stop_floor = Decimal(0)
                for fill in fills:
                    if fill['id'] != item.parent:
                        raise ProtectionMismatch('protection_parent')
                    filled = amt(fill['qty'], True)
                    total += filled
                    basis += amt(fill['price'], True) * filled
                    stop, _ = protection_prices(basis / total, gap)
                    stop_floor = max(stop_floor, stop)
                if (total < qty or not item.parent or item.account != account or item.symbol != lot['symbol']
                        or item.reduce_only_oco is not True or item.quantity != qty
                        or item.stop != stop_floor or item.target != target or item.stop >= item.target):
                    raise ProtectionMismatch('protection_terms')
    except Exception as exc:
        allowed = {'protection_count', 'protection_identity', 'protection_parent', 'protection_terms'}
        reason = str(exc) if type(exc) is ProtectionMismatch and str(exc) in allowed else 'protection_unavailable'
        with db(path, True) as c:
            require_fence(c)
            put(c, 'protection_status', 'unknown')
            put(c, 'protection_incident', reason)
            put(c, 'protection_incident_at', now())
        raise ProtectionMismatch('protection observation failed') from exc
    with db(path, True) as c:
        require_fence(c)
        put(c, 'protection_status', 'verified')
        put(c, 'protection_at', now())
    return {item.lot: (item.stop, item.target) for item in evidence}
