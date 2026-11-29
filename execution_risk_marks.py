"""Supervisor consumer of allocated, marked-equity evidence from portfolio accounting."""
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
import json

from paper_order_policy import age, instant
from paper_store import get, put


@dataclass(frozen=True)
class AllocatedRiskMark:
    ledger_id: str
    account: str
    fill_sequence: int
    sequence: int
    as_of: str
    equity: Decimal
    peak: Decimal
    day_open_equity: Decimal
    day_low_pnl: Decimal
    max_drawdown: Decimal


def record_mark(c, mark, checked):
    """Replace current permission, preserving last accepted identity and history on failure."""
    put(c, 'allocated_mark_status', 'unavailable')
    if not isinstance(mark, AllocatedRiskMark):
        return
    previous_seq = int(get(c, 'allocated_mark_sequence', '-1'))
    try:
        event = instant(mark.as_of)
        fill_sequence, last_fill = c.execute('select coalesce(max(rowid),0), max(at) from fills').fetchone()
        if (mark.account != get(c, 'account') or mark.ledger_id != get(c, 'execution_risk_ledger_id')
                or type(mark.fill_sequence) is not int or mark.fill_sequence != fill_sequence
                or type(mark.sequence) is not int or not 0 <= mark.sequence or mark.sequence < previous_seq
                or event.date() != instant(checked).date() or not 0 <= age(mark.as_of) <= 10
                or (last_fill and event < instant(last_fill))):
            return
        if any(not isinstance(v, Decimal) or not v.is_finite() for v in (
                mark.equity, mark.peak, mark.day_open_equity, mark.day_low_pnl, mark.max_drawdown)):
            return
        if (mark.equity < 0 or mark.day_open_equity < 0 or mark.peak <= 0
                or mark.peak < max(mark.equity, mark.day_open_equity)
                or mark.day_low_pnl > min(0, mark.equity - mark.day_open_equity)
                or not 0 <= mark.max_drawdown <= 1
                or mark.max_drawdown * mark.peak < mark.peak - mark.equity):
            return
        payload = json.dumps(asdict(mark), default=str, sort_keys=True)
        previous = get(c, 'allocated_mark_receipt')
        if previous:
            old = json.loads(previous)
            if (event < instant(old['as_of']) or mark.peak < Decimal(old['peak'])
                    or mark.max_drawdown < Decimal(old['max_drawdown'])
                    or (previous_seq == mark.sequence and payload != previous)):
                return
            if event.date() == instant(old['as_of']).date() and (
                Decimal(old['day_open_equity']) != mark.day_open_equity
                or mark.day_low_pnl > Decimal(old['day_low_pnl'])
            ):
                return
    except (InvalidOperation, ValueError, OverflowError, TypeError, KeyError):
        return
    put(c, 'allocated_mark_sequence', mark.sequence)
    put(c, 'allocated_mark_receipt', payload)
    put(c, 'allocated_mark_status', 'verified')


def current_mark(c, checked):
    if get(c, 'allocated_mark_status') != 'verified':
        return None
    mark = json.loads(get(c, 'allocated_mark_receipt'))
    if instant(mark['as_of']).date() != instant(checked).date() or not 0 <= age(mark['as_of']) <= 10:
        return None
    return mark
