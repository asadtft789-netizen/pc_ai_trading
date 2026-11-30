"""Match local client intents to immutable broker execution evidence."""
from datetime import timedelta
from decimal import Decimal
from enum import Enum

from paper_order_policy import age, instant
from paper_store import amt, get, put, stamp

TERMINAL = {'filled', 'canceled', 'expired', 'rejected', 'rejected_locally'}
BROKER_STATES = {'accepted', 'new', 'pending_new', 'partially_filled', 'pending_cancel',
                 'filled', 'canceled', 'expired', 'rejected'}


class MismatchReason(str, Enum):
    INVALID_ACCOUNT_INVENTORY = 'invalid_account_inventory'
    ORDER_IDENTITY_MISMATCH = 'order_identity_mismatch'
    UNSUPPORTED_ORDER_STATE = 'unsupported_order_state'
    ORDER_STATE_QUANTITY_MISMATCH = 'order_state_quantity_mismatch'
    TERMINAL_ORDER_REGRESSED = 'terminal_order_regressed'
    UNMATCHED_FILL = 'unmatched_fill'
    CHANGED_FILL = 'changed_fill'
    INVALID_EXECUTION_TIME = 'invalid_execution_time'
    ORDER_FILL_TOTAL_MISMATCH = 'order_fill_total_mismatch'
    POSITION_OWNERSHIP_MISMATCH = 'position_ownership_mismatch'
    OPEN_ORDER_SET_MISMATCH = 'open_order_set_mismatch'
    EXECUTION_LIMIT_BREACH = 'execution_limit_breach'
    SNAPSHOT_EXPIRED = 'snapshot_expired'
    SUPERVISOR_FENCE_CHANGED = 'supervisor_fence_changed'


class ReconciliationMismatch(ValueError):
    """A fixed local reason code that is safe to persist in health diagnostics."""


def safe_failure_reason(exc):
    if type(exc) is ReconciliationMismatch and len(exc.args) == 1 and type(exc.args[0]) is MismatchReason:
        return exc.args[0].value
    # Remote exceptions sometimes contain credentials in their arguments.
    return type(exc).__name__


def orders_to_check(c, pending, activities):
    """A new execution for an already canceled order needs a fresh cumulative total."""
    result = {order['id']: order for order in pending}
    for activity in activities:
        if not c.execute('select 1 from fills where id=?', (activity['id'],)).fetchone():
            order = c.execute('select * from intents where broker=?', (activity['order_id'],)).fetchone()
            if order is not None:
                result[order['id']] = order
    return result


def verify_order_identity(order, intent, terms):
    side = str(getattr(order.side, 'value', order.side)).lower()
    if (not isinstance(order.id, str) or not order.id.strip() or order.client_order_id != intent['id']
            or order.symbol != intent['symbol'] or side != intent['side']
            or amt(order.qty, True) != amt(intent['qty'], True)
            or intent['broker'] and intent['broker'] != order.id
            or terms and getattr(order, 'asset_id', None) != terms['asset_id']):
        raise ReconciliationMismatch(MismatchReason.ORDER_IDENTITY_MISMATCH)
    if terms and terms['limit_price'] is not None:
        limit = getattr(order, 'limit_price', None)
        if limit is None or amt(limit, True) != amt(terms['limit_price'], True):
            raise ReconciliationMismatch(MismatchReason.ORDER_IDENTITY_MISMATCH)


def read_order(broker, intent, terms):
    order = broker.lookup(intent['id'])
    verify_order_identity(order, intent, terms)
    state = str(getattr(order.status, 'value', order.status)).lower()
    quantity = amt(intent['qty'], True)
    filled = amt(order.filled_qty)
    if state not in BROKER_STATES:
        raise ReconciliationMismatch(MismatchReason.UNSUPPORTED_ORDER_STATE)
    if (filled > quantity or (state == 'filled') != (filled == quantity)
            or state == 'partially_filled' and filled == 0
            or state in {'new', 'accepted', 'pending_new', 'rejected'} and filled != 0):
        raise ReconciliationMismatch(MismatchReason.ORDER_STATE_QUANTITY_MISMATCH)
    # A newly delivered fill may establish that cancellation lost to a complete fill.
    # Partial fills may arrive after the terminal cancellation report too.
    if (intent['state'] in TERMINAL and intent['state'] != state
            and not (intent['state'] in {'canceled', 'expired'} and state == 'filled')):
        raise ReconciliationMismatch(MismatchReason.TERMINAL_ORDER_REGRESSED)
    return order.id, state, filled


def record_fill(c, activity, *, at):
    intent = c.execute('select * from intents where broker=?', (activity['order_id'],)).fetchone()
    if (not intent or not isinstance(activity['id'], str) or not activity['id']
            or activity['symbol'] != intent['symbol'] or activity['side'] != intent['side']):
        raise ReconciliationMismatch(MismatchReason.UNMATCHED_FILL)
    observed_at = at
    at = stamp(activity['transaction_time'])
    quantity = amt(activity['qty'], True)
    price = amt(activity['price'], True)
    row = (activity['id'], intent['id'], str(quantity.normalize()), str(price.normalize()), at)
    old = c.execute('select id,intent,qty,price,at from fills where id=?', (row[0],)).fetchone()
    if old:
        if tuple(old) != row:
            raise ReconciliationMismatch(MismatchReason.CHANGED_FILL)
        return False
    if age(at, observed_at) < -2 or instant(at) + timedelta(seconds=2) < instant(intent['created']):
        raise ReconciliationMismatch(MismatchReason.INVALID_EXECUTION_TIME)
    c.execute('insert into fills(id,intent,qty,price,at) values(?,?,?,?,?)', row)
    limit = c.execute('select limit_price from execution_limits where intent=?', (intent['id'],)).fetchone()
    if intent['side'] == 'buy' and limit and price > amt(limit[0], True):
        put(c, 'execution_limit_breach', intent['id'])
    return True


def record_order_state(c, cid, broker_state, broker_filled):
    filled = sum((amt(row[0], True) for row in c.execute(
        'select qty from fills where intent=?', (cid,))), Decimal(0))
    if filled != broker_filled:
        raise ReconciliationMismatch(MismatchReason.ORDER_FILL_TOTAL_MISMATCH)
    # A pending cancel remains durable even when lookup still returns the previous
    # open state after a lost response. Only terminal broker evidence releases it.
    state = ('cancel_requested' if broker_state not in TERMINAL and
             get(c, 'cancel_requested_' + cid) else broker_state)
    c.execute('update intents set state=? where id=?', (state, cid))
