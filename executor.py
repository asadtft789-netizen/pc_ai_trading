"""Paper supervision and simulated order lifecycle."""
import json
import os
from uuid import uuid4
from datetime import datetime, timedelta
from decimal import Decimal as D, InvalidOperation, ROUND_DOWN

from execution_risk_marks import current_mark, record_mark
from config import PAPER_ORIGIN as PAPER, PAPER_EQUITIES
from paper_gateway import AlpacaPaper
from paper_reconciliation import (MismatchReason, ReconciliationMismatch, orders_to_check, read_order,
                                  record_fill, record_order_state, safe_failure_reason)
from paper_order_policy import EntryEvidence, OfflinePaperTransport, OrderCapabilities, WriterBusy, age, fresh, instant, writer_lock
from portfolio_policy import VERSION, STOP_ATR, portfolio_entry_budget, protection_prices
from paper_store import db, now, stamp, amt, key, get, put, rebuild
from phoenix_integrity import learning_halted, entry_allowed
from strategy_worker import FEATURES
from supervisor_fence import SupervisorFence

TERMINAL_SQL = "('filled','canceled','expired','rejected','rejected_locally')"


def sym(s):
    return str(s).replace('/', '').upper()


def status(x):
    return str(getattr(x, 'value', x)).lower()


class StrategyExecutor:

    def __init__(self, path, broker, settings):
        self.path = path
        self.b = broker
        self.s = settings
        self._simulation_broker = None
        self.risk = settings.risk
        self._fence = SupervisorFence(path, settings.alpaca.expected_account_id)

    @classmethod
    def for_simulation(cls, path, broker, settings):
        """Explicit test-only dispatch. Normal construction always selects observation."""
        if (not isinstance(broker, OfflinePaperTransport) or isinstance(broker, AlpacaPaper)
                or not settings.alpaca.is_paper or settings.alpaca.api_key or settings.alpaca.api_secret):
            raise ValueError("offline simulation requires an uncredentialed test transport")
        executor = cls(path, broker, settings)
        executor._simulation_broker = broker
        return executor

    @property
    def _simulated_writer(self):
        return (self._simulation_broker is self.b and isinstance(self.b, OfflinePaperTransport)
                and not isinstance(self.b, AlpacaPaper) and self.s.alpaca.is_paper
                and not self.s.alpaca.api_key and not self.s.alpaca.api_secret
                and getattr(self.b, "orders_enabled", False) is True)

    def close(self):
        self._fence.close()

    def _writer_operation(self):
        if self._simulated_writer:
            return self._fence.operation()
        return writer_lock(self.path)

    def _fence_current(self, c):
        return (self.s.alpaca.expected_account_id == self._fence.account
                and self._fence.current(c))

    def advance_activation(self, certificate):
        """Only the fenced offline supervisor can consume promotion evidence."""
        if not self._simulated_writer or not isinstance(certificate, str):
            return 'blocked'
        from supervisor_activation import advance
        try:
            return advance(self, certificate)
        except (WriterBusy, ValueError, KeyError, TypeError):
            return 'blocked'

    def reconcile_trades(self, open_trades=None, latest_prices=None):
        try:
            with self._writer_operation():
                return self._reconcile_locked()
        except WriterBusy:
            return [], False

    def _reconcile_locked(self, reserved_id=""):
        try:
            snapshot_started = now()
            account, equity, bp, positions, orders, blocked = self.b.snapshot()
            with db(self.path) as c:
                account_was = get(c, 'account')
                since = get(c, 'since')
                full_scan = get(c, 'full_scan_day') != now()[:10]
                previous = get(c, 'sync_at')
                if previous and not full_scan:
                    since = max(since,(datetime.fromisoformat(previous)-timedelta(days=2)).isoformat())
                pending = [dict(r) for r in c.execute(
                    f"select * from intents where state not in {TERMINAL_SQL} and state!='reserved_local'")]
            if not isinstance(account, str) or not account or not isinstance(blocked, bool):
                raise ValueError("invalid account snapshot")
            expected_account = self.s.alpaca.expected_account_id
            if expected_account and account != expected_account:
                raise ValueError('unexpected dedicated account identity')
            if account_was and account_was != account:
                raise ValueError('account changed')
            equity, bp = amt(equity, True), amt(bp)
            if (not isinstance(positions, dict) or not isinstance(orders, (list, tuple))
                    or any(not isinstance(cid, str) or not cid for cid in orders)):
                raise ReconciliationMismatch(MismatchReason.INVALID_ACCOUNT_INVENTORY)
            positions = {symbol: amt(qty, True) for symbol, qty in positions.items()}
            activities = self.b.fills(since)
            with db(self.path) as c:
                to_check = orders_to_check(c, pending, activities)
            observed = {cid: read_order(self.b, intent) for cid, intent in to_check.items()}
            simulated_dispatch = self._simulated_writer
            if simulated_dispatch:
                from paper_protection import collect_protective_exits, record_protective_exits, verify_protection
                exits = collect_protective_exits(self.path, self.b, account)
            with db(self.path, True) as c:
                if get(c, 'account', account) != account:
                    raise ValueError('account mismatch')
                put(c, 'account', account)
                # Only the new protocol proves these abandoned reservations never crossed dispatch.
                c.execute("update intents set state='rejected_locally' where state='reserved_local' and id!=?", (reserved_id,))
                for cid, (oid, _, _) in observed.items():
                    c.execute('update intents set broker=? where id=?', (oid, cid))
                if simulated_dispatch:
                    record_protective_exits(c, exits)
                changed = False
                for activity in activities:
                    if record_fill(c, activity):
                        changed = True
                for cid, (_, state, filled) in observed.items():
                    record_order_state(c, cid, state, filled)
                if simulated_dispatch:
                    for event in exits:
                        record_order_state(c, event.client_id, 'filled', event.quantity)
                if changed:
                    rebuild(c)
                rows = [dict(r) for r in c.execute('select * from lots') if D(r['qty'])]
                local = {}
                for r in rows:
                    if age(r['opened']) < -2:
                        raise ValueError('future position timestamp')
                    local[sym(r['symbol'])] = local.get(sym(r['symbol']), D(0)) + D(r['qty'])
                known = {r[0] for r in c.execute(f"select id from intents where state not in {TERMINAL_SQL} and broker is not null")}
                if positions != local:
                    raise ReconciliationMismatch(MismatchReason.POSITION_OWNERSHIP_MISMATCH)
                if len(orders) != len(set(orders)) or set(orders) != known:
                    raise ReconciliationMismatch(MismatchReason.OPEN_ORDER_SET_MISMATCH)
                # Preserve corroborated fills even if independent protection is missing.
                put(c, 'snapshot', 'unknown')
                put(c, 'snapshot_reason', 'verifying_protection')
                put(c, 'equity', equity)
                put(c, 'buying_power', bp)
                put(c, 'account_blocked', int(blocked))
                put(c, 'peak', max(equity, D(get(c, 'peak', str(equity)))))
                if not get(c, 'execution_risk_ledger_id'):
                    put(c, 'execution_risk_ledger_id', uuid4().hex)
                put(c, 'allocated_mark_status', 'unavailable')
                self._allocated_capital(c, reconciled=True)
            # A missing accounting receipt suspends entries; native protection and
            # confirmed reductions must remain available during a mark outage.
            reader = getattr(self.b, 'allocated_risk_mark', None)
            try:
                mark = reader(self.path) if callable(reader) else None
            except Exception:
                mark = None
            with db(self.path, True) as c:
                record_mark(c, mark, now())
                self._allocated_capital(c, reconciled=True)
            if simulated_dispatch:
                verified = verify_protection(self.path, self.b, account, rows)
                for row in rows:
                    row['protected_stop'], row['protected_target'] = verified[row['id']]
            with db(self.path, True) as c:
                if get(c, 'execution_limit_breach'):
                    raise ReconciliationMismatch(MismatchReason.EXECUTION_LIMIT_BREACH)
                if not 0 <= age(snapshot_started) <= 30:
                    raise ReconciliationMismatch(MismatchReason.SNAPSHOT_EXPIRED)
                put(c, 'snapshot', 'ok')
                put(c, 'snapshot_reason', 'reconciled')
                put(c, 'snapshot_attempt_at', now())
                put(c, 'sync_at', snapshot_started)
                if full_scan:
                    put(c, 'full_scan_day', snapshot_started[:10])
            return (rows, True)
        except Exception as exc:
            with db(self.path, True) as c:
                put(c, 'snapshot', 'unknown')
                # Categories only. Remote exception messages can contain account data.
                put(c, 'snapshot_reason', safe_failure_reason(exc))
                put(c, 'snapshot_attempt_at', now())
                rows = [dict(r, reconciliation='unknown') for r in c.execute('select * from lots') if D(r['qty'])]
            return (rows, False)

    def _entry_evidence(self, symbol, decision):
        try:
            quote = self.b.quote(symbol)
            evidence = self.b.entry_evidence(symbol, decision)
            if not fresh(quote) or not isinstance(evidence, EntryEvidence):
                return None
            return quote, evidence
        except Exception:
            return None

    def _order_capabilities(self, symbol):
        try:
            caps = self.b.order_capabilities(symbol)
        except Exception:
            return None
        return caps if isinstance(caps, OrderCapabilities) else None

    def _allocated_capital(self, c, *, reconciled=False):
        allocation_limit = min(D(10), amt(self.risk.max_capital_usd, True))
        allocated = peak = allocation_limit
        daily_gross = daily_net = D(0)
        checked = now()
        today = checked[:10]
        daily_limit = min(D('.50'), amt(self.risk.max_daily_loss_usd, True))

        def latch_drawdown(reason):
            if get(c, 'allocated_drawdown_halt') != 'YES':
                put(c, 'allocated_drawdown_halt', 'YES')
                put(c, 'drawdown_halt_reason', reason)
                put(c, 'drawdown_halt_observed_at', checked)

        def latch_day(reason):
            if get(c, 'daily_halt_utc', '') < today:
                put(c, 'daily_halt_utc', today)
                put(c, 'daily_halt_reason_' + today, reason)
                put(c, 'daily_halt_observed_at_' + today, checked)

        for outcome in c.execute("select gross,qty,entry,exit,at from outcomes order by at,id"):
            gross = D(str(outcome['gross']))
            # Retain the existing realized-cost scenario pending the shared marked ledger.
            turnover = (D(str(outcome['entry'])) + D(str(outcome['exit']))) * D(outcome['qty'])
            net = gross - D('.001') * turnover
            allocated += net
            peak = max(peak, allocated)
            if allocated <= peak * D('.90'):
                latch_drawdown('allocated_realized_drawdown')
            if outcome['at'][:10] == today:
                daily_gross += gross
                daily_net += net
                if min(daily_gross, daily_net) <= -daily_limit:
                    latch_day('allocated_realized_daily_loss')

        # Independent veto from the reconciled, dedicated account. Broker gains never
        # enlarge the strategy's allocation. Carry the last observation across midnight.
        equity = amt(get(c, 'equity'))
        previous_day = get(c, 'risk_observation_day', '')
        if previous_day > today:
            return D(0)
        if previous_day != today:
            if not reconciled:
                return D(0)
            put(c, 'account_day_open_equity', get(c, 'risk_last_equity', equity))
            put(c, 'risk_observation_day', today)
        if equity <= amt(get(c, 'peak'), True) * D('.90'):
            latch_drawdown('broker_equity_drawdown')
        if equity <= amt(get(c, 'account_day_open_equity')) - daily_limit:
            latch_day('broker_equity_daily_loss')
        put(c, 'risk_last_equity', equity)
        mark = current_mark(c, checked)
        if mark is None:
            return D(0)
        if D(mark['max_drawdown']) >= D('.10'):
            latch_drawdown('allocated_marked_drawdown')
        if D(mark['day_low_pnl']) <= -daily_limit:
            latch_day('allocated_marked_daily_loss')
        if (get(c, 'allocated_drawdown_halt') == 'YES'
                or get(c, 'daily_halt_utc', '') >= today):
            return D(0)
        return max(D(0), min(allocated, allocation_limit, D(mark['equity'])))

    def _authorized(self, c, cid, symbol, side, qty, lot, strategy, gap, decision, evidence, caps):
        if not self._fence_current(c):
            return False
        if (not callable(getattr(self.b, 'submit_protected', None))
                or not callable(getattr(self.b, 'reduce_protected', None))
                or not self._simulated_writer or not self.s.alpaca.is_paper
                or get(c, 'snapshot') != 'ok' or not 0 <= age(get(c, 'sync_at')) <= 30
                or not get(c, 'account') or get(c, 'account_blocked') != '0'
                or qty != qty.quantize(D('.000000001'))):
            return False
        limit_price = evidence[0][1] if side == 'buy' and evidence else None
        if caps is None or not caps.permits(self.s.alpaca, get(c, 'account'), symbol, side, qty, limit_price):
            return False
        if c.execute(f"select 1 from intents where state not in {TERMINAL_SQL} and id!=?", (cid,)).fetchone():
            return False
        held = [r for r in c.execute('select * from lots') if amt(r['qty'])]
        if side == 'sell':
            return any(r['id'] == lot and r['symbol'] == symbol and r['strategy'] == strategy
                       and amt(r['gap'], True) == gap and amt(r['qty']) >= qty for r in held)
        if (side != 'buy' or held or get(c, 'supervisor_routing') or os.getenv('PAPER_ENTRIES_ENABLED') != 'YES'
                or symbol not in PAPER_EQUITIES or lot != key('lot', symbol, decision)
                or symbol not in self.s.universe.equities or not evidence
                or not entry_allowed(c, symbol, decision, strategy)):
            return False
        quote, capabilities = evidence
        if not fresh(quote) or not capabilities.permits(get(c, 'account'), symbol, decision, quote[2]):
            return False
        fact = c.execute("""select b.interval_start,b.interval_end,b.received_at,d.atr
            from usable_bars b join decision_snapshots s on s.symbol=b.symbol and s.t=b.t
            join decisions d on d.symbol=s.symbol and d.t=s.t and d.strategy=s.strategy
            where b.symbol=? and b.t=? and s.strategy=? and s.lot=? and s.regime=d.regime
            and s.content_hash=b.content_hash and s.received_at=b.received_at
            and s.history_ready=1 and s.readiness_mask=? and s.flags is not null and b.interval_kind='XNYS_1m'""",
            (symbol, decision, strategy, lot, (1 << len(FEATURES)) - 1)).fetchone()
        if (not fact or instant(fact['interval_start']) != instant(capabilities.interval_start)
                or instant(fact['interval_end']) != instant(decision)
                or instant(fact['received_at']) != instant(capabilities.published_at)):
            return False
        atr = fact['atr']
        if atr is None or gap != amt(atr, True) * STOP_ATR or gap >= quote[0]:
            return False
        cash = self._allocated_capital(c)
        notional = qty * quote[1]
        minimum = max(D(1), amt(self.risk.min_order_size_usd, True), capabilities.minimum_notional)
        maximum = portfolio_entry_budget(cash, min(amt(get(c, 'buying_power')), amt(get(c, 'equity'))),
                      amt(self.risk.max_order_size_usd, True), amt(self.risk.max_position_usd, True))
        return minimum <= notional <= maximum and gap * qty <= cash * D('.01')

    def _order(self, symbol, side, qty, lot, strategy, gap, decision):
        if not self._simulated_writer or not self.s.alpaca.is_paper:
            return None
        try:
            qty, gap = amt(qty, True), amt(gap, True)
            with self._writer_operation():
                return self._order_locked(symbol, side, qty, lot, strategy, gap, decision)
        except (WriterBusy, ValueError, InvalidOperation, OverflowError):
            return None

    def _execution_terms(self, c, symbol, side, lot, strategy, decision, caps, evidence):
        """Bind both authorization passes to the original entry and shared policy."""
        if side == 'sell':
            original = c.execute("""select e.* from execution_limits e join intents i on i.id=e.intent
                where i.lot=? and i.side='buy' and i.symbol=? and i.strategy=?""",
                (lot, symbol, strategy)).fetchall()
            if (len(original) != 1 or original[0]['account'] != caps.account
                    or original[0]['asset_id'] != caps.asset_id):
                return None
            return caps.account, caps.asset_id, original[0]['manifest'], None
        origin = c.execute("""select s.source,s.rule_ids,b.feature_version,b.content_hash,b.regime
            from strategies s join decision_snapshots b on b.strategy=s.id
            where s.id=? and b.lot=? and b.symbol=? and b.t=?""",
            (strategy, lot, symbol, decision)).fetchone()
        if origin is None or not origin['source']:
            return None
        manifest = json.dumps(dict(origin, policy_version=VERSION, strategy=strategy,
                                   decision=decision, lot=lot), sort_keys=True)
        return caps.account, caps.asset_id, manifest, str(evidence[0][1].normalize())

    def _order_locked(self, symbol, side, qty, lot, strategy, gap, decision):
        with db(self.path) as c:
            if not self._fence_current(c):
                return None
        cid = key('order', side, symbol, decision, lot)
        for phase in ('reserve', 'dispatch'):
            if not self._reconcile_locked(reserved_id=cid if phase == 'dispatch' else '')[1]:
                if phase == 'dispatch':
                    with db(self.path, True) as c:
                        c.execute("update intents set state='rejected_locally' where id=? and state='reserved_local'", (cid,))
                return None
            # Read the broker and sidecar outside the operational write transaction.
            caps = self._order_capabilities(symbol)
            evidence = self._entry_evidence(symbol, decision) if side == 'buy' else None
            halted = side == 'buy' and learning_halted(self.path)
            with db(self.path, True) as c:
                allowed = not halted and self._authorized(
                    c, cid, symbol, side, qty, lot, strategy, gap, decision, evidence, caps)
                terms = self._execution_terms(c, symbol, side, lot, strategy, decision,
                                              caps, evidence) if allowed else None
                if phase == 'reserve':
                    if c.execute('select 1 from intents where id=?', (cid,)).fetchone():
                        return None
                    if not terms:
                        return None
                    c.executemany("insert into order_transitions(intent,state,at) values(?,?,?)",
                                  [(cid, state, now()) for state in ('proposed', 'authorized')])
                    c.execute("insert into intents(id,lot,symbol,strategy,side,qty,stop_gap,state,created) "
                              "values(?,?,?,?,?,?,?,'reserved_local',?)",
                              (cid, lot, symbol, strategy, side, str(qty), str(gap), now()))
                    c.execute("insert into execution_limits(intent,account,asset_id,manifest,limit_price) "
                              "values(?,?,?,?,?)", (cid, *terms))
                else:
                    reserved = c.execute("select account,asset_id,manifest,limit_price from execution_limits "
                                         "where intent=?", (cid,)).fetchone()
                    allowed = terms is not None and reserved is not None and terms == tuple(reserved)
                    state = 'dispatching' if allowed else 'rejected_locally'
                    updated = c.execute("update intents set state=? where id=? and state='reserved_local'", (state, cid))
                    if updated.rowcount != 1 or not allowed:
                        return None
        try:
            if side == 'buy':
                order = self.b.submit_protected(cid, symbol, qty, lot, gap, D(terms[3]))
            else:
                order = self.b.reduce_protected(cid, symbol, qty, lot)
            if (order is None or not order.id or str(order.client_order_id) != cid
                    or order.symbol != symbol or status(order.side) != side or amt(order.qty, True) != qty):
                raise ValueError("acknowledgement identity mismatch")
        except Exception:
            with db(self.path, True) as c:
                c.execute("update intents set state='submission_unknown' where id=? and state='dispatching'", (cid,))
            return None
        with db(self.path, True) as c:
            c.execute("update intents set broker=?,state='acknowledged' where id=? and state='dispatching'",
                      (str(order.id), cid))
        return order

    def _open_position(self, symbol, qty, strategy, gap, bar):
        return self._order(symbol, 'buy', qty, key('lot', symbol, bar), strategy, gap, bar)

    def _close_position(self, lot, reason):
        if not self._simulated_writer or not self.s.alpaca.is_paper:
            return False
        try:
            with self._writer_operation():
                lots, ok = self._reconcile_locked()
                held = next((row for row in lots if row['id'] == lot['id']), None)
                if (not ok or not held or any(held[name] != lot[name] for name in ('symbol','strategy','gap'))
                        or amt(held['qty']) < amt(lot['qty'], True)):
                    return False
                if not self._cancel_remainder(held):
                    return False
                return self._order_locked(held['symbol'], 'sell', amt(lot['qty'], True), held['id'],
                                          held['strategy'], amt(held['gap'], True), reason) is not None
        except (WriterBusy, ValueError, InvalidOperation, OverflowError):
            return False

    def _cancel_remainder(self, lot):
        """A confirmed partial fill belongs to the lot even if cancel races another fill."""
        with db(self.path) as c:
            entries = c.execute(f"""select id, broker, symbol from intents
                    where lot=? and side='buy' and state not in {TERMINAL_SQL}""", (lot['id'],)).fetchall()
        if not entries:
            return True
        if len(entries) != 1 or not self._simulated_writer:
            return False
        entry = entries[0]
        cancel = getattr(self.b, 'cancel', None)
        capabilities = self._order_capabilities(entry['symbol'])
        with db(self.path, True) as c:
            original = c.execute('select account,asset_id from execution_limits where intent=?',
                                 (entry['id'],)).fetchone()
            if (not callable(cancel) or not entry['broker'] or not self._fence_current(c)
                    or not original or not capabilities
                    or tuple(original) != (capabilities.account, capabilities.asset_id)
                    or get(c, 'snapshot') != 'ok' or not 0 <= age(get(c, 'sync_at')) <= 30
                    or not capabilities.permits_cancel(
                        self.s.alpaca, get(c, 'account'), entry['symbol'])
                    or get(c, 'cancel_requested_' + entry['id'])):
                return False
            changed = c.execute("""update intents set state='cancel_requested'
                where id=? and broker=? and side='buy' and symbol=? and lot=?
                and state in ('accepted','new','pending_new','partially_filled')""",
                (entry['id'], entry['broker'], entry['symbol'], lot['id']))
            if changed.rowcount != 1:
                return False
            put(c, 'cancel_requested_' + entry['id'], now())
        try:
            cancel(entry['broker'])
        except Exception:
            return False
        # A cancel acknowledgement only confirms receipt. Actual fills and terminal status decide.
        if not self._reconcile_locked()[1]:
            return False
        with db(self.path) as c:
            return c.execute(f"select 1 from intents where id=? and state in {TERMINAL_SQL}",
                             (entry['id'],)).fetchone() is not None

    def _risk_cancel_entries(self):
        """Under the account fence, recheck the halt and cancel owned entry remainders."""
        try:
            with self._writer_operation():
                if not self._reconcile_locked()[1]:
                    return False
                with db(self.path, True) as c:
                    if self._allocated_capital(c) > 0:
                        return True
                    entries = c.execute(f"""select distinct lot as id from intents where side='buy'
                        and state not in {TERMINAL_SQL}""").fetchall()
                return all(self._cancel_remainder(entry) for entry in entries)
        except WriterBusy:
            return False

    def get_active_orders(self):
        return self.b.get_active_orders()

    def sync_positions(self):
        lots, ok = self.reconcile_trades()
        if not ok:
            return 'unknown: no order'
        now_iso = now()[:16]
        with db(self.path) as c:
            decisions = {r['symbol']: dict(r) for r in c.execute('select d.* from decisions d join watermarks w on w.symbol=d.symbol and w.t=d.t')}
            risk_halt = (not current_mark(c, now()) or get(c, 'allocated_drawdown_halt') == 'YES'
                         or get(c, 'daily_halt_utc', '') >= now_iso[:10])
            pending_entry = c.execute(f"""select 1 from intents where side='buy'
                and state not in {TERMINAL_SQL} limit 1""").fetchone()
        if risk_halt and pending_entry and self._simulated_writer:
            if not self._risk_cancel_entries():
                return 'entry halted; remainder cancellation unresolved'
            # A cancellation can race additional fills. Supervise the resulting lot.
            lots, ok = self.reconcile_trades()
            if not ok:
                return 'unknown: no order'
        for lot in lots:
            try:
                quote = self.b.quote(lot['symbol'])
            except Exception:
                return 'exit quote unavailable'
            if not fresh(quote, entry=False):
                return 'exit quote stale or invalid'
            bid, ask, _ = quote
            basis = amt(lot['basis'], True) / amt(lot['qty'], True)
            gap = amt(lot['gap'], True)
            d = decisions.get(lot['symbol'])
            flat = (d and d['strategy'] == lot['strategy'] and d['target'] == 0
                    and instant(d['t']) >= instant(lot['opened']) and 0 <= age(d['t']) <= 300)
            close_clock = getattr(self.b, 'session_close', None)
            try:
                close = close_clock(lot['symbol']) if close_clock else None
                session_exit = close and -300 <= age(close) <= 0
            except Exception:
                # Keep supervising the frozen price triggers when the clock is unavailable.
                session_exit = False
            if 'protected_stop' in lot:
                stop, target = lot['protected_stop'], lot['protected_target']
            else:
                stop, target = protection_prices(basis, gap)
            if bid <= stop or bid >= target or session_exit or flat:
                return 'exit submitted' if self._close_position(lot, now_iso) else 'exit pending or blocked'
        if lots or not self._simulated_writer or os.getenv('PAPER_ENTRIES_ENABLED') != 'YES':
            return 'entries paused or exposure held'
        for d in decisions.values():
            if d['target'] != 1 or d['symbol'] not in PAPER_EQUITIES or not 0 <= age(d['t']) <= 300:
                continue
            evidence = self._entry_evidence(d['symbol'], d['t'])
            if not evidence or d['atr'] is None or not D(str(d['atr'])).is_finite() or D(str(d['atr'])) <= 0:
                continue
            quote, _ = evidence
            bid, ask, _ = quote
            gap = amt(d['atr'], True) * 2
            with db(self.path, True) as c:
                cash = self._allocated_capital(c)
                size = min(cash * D('.01') / gap * ask, cash, amt(get(c, 'buying_power')),
                           amt(get(c, 'equity')), D(1), amt(self.risk.max_order_size_usd, True),
                           amt(self.risk.max_position_usd, True))
            qty = (size / ask).quantize(D('.000000001'), rounding=ROUND_DOWN)
            if qty > 0 and qty * ask >= amt(self.s.risk.min_order_size_usd, True) and (gap < bid):
                return 'entry submitted' if self._open_position(d['symbol'], qty, d['strategy'], gap, d['t']) else 'entry pending or blocked'
        return 'no new order'
