"""Paper supervision and simulated order lifecycle."""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, InvalidOperation

from operational_account import allocated_funds, reconcile_account, record_fill_fee, record_reservation
from portfolio_events import VERSION, ExecutionPolicy, Quote, entry_quantity, exit_reason
from config import PAPER_ORIGIN as PAPER, PAPER_EQUITIES
from paper_gateway import AlpacaPaper
from paper_reconciliation import (MismatchReason, ReconciliationMismatch, orders_to_check, read_order,
                                  record_fill, record_order_state, safe_failure_reason, verify_order_identity)
from paper_order_policy import (DispatchRefused, EntryEvidence, OfflinePaperTransport, OrderCapabilities,
                                WriterBusy, age, fresh, instant, writer_lock)
from portfolio_policy import STOP_ATR, protection_prices
from paper_store import db, stamp, amt, key, get, put, rebuild
from phoenix_integrity import learning_halted, entry_allowed
from strategy_worker import FEATURES
from supervisor_fence import SupervisorFence

TERMINAL_SQL = "('filled','canceled','expired','rejected','rejected_locally')"


def sym(s):
    return str(s).replace('/', '').upper()


class StrategyExecutor:

    def __init__(self, path, broker, settings, *, clock=None, evidence_trust=None, execution_channel=None):
        self.path = path
        self.b = broker
        self.s = settings
        self.evidence_trust = evidence_trust
        self.execution_channel = execution_channel
        self._simulation_broker = None
        self._transfer_supervisor = False
        self.risk = settings.risk
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.policy = ExecutionPolicy(capital=amt(self.risk.max_capital_usd, True),
                                      order_cap=amt(self.risk.max_order_size_usd, True),
                                      position_cap=amt(self.risk.max_position_usd, True),
                                      minimum=max(D(1), amt(self.risk.min_order_size_usd, True)),
                                      daily_loss=amt(self.risk.max_daily_loss_usd, True),
                                      fee_per_order=amt(self.risk.commission_per_order_usd))
        self._fence = SupervisorFence(path, settings.alpaca.expected_account_id)

    def _now(self):
        return stamp(self.clock())

    def _recent_quote(self, symbol, *, entry, track=False):
        try:
            quote = self.b.quote(symbol)
        except Exception:
            return None
        try:
            at = self.clock()
            if not fresh(quote, at=at, entry=False):
                return None
            bid, ask, ts = quote
            ts = stamp(ts)
            # Market data can arrive late or be re-delivered after a restart.
            # Track valid source times even when the spread prevents a new entry.
            with db(self.path, track) as c:
                if track:
                    self._require_reconciliation_fence(c)
                name = 'last_quote_' + symbol
                stored = get(c, name)
                if stored:
                    last, last_bid, last_ask = json.loads(stored)
                    if ts < last or (ts == last and (bid != D(last_bid) or ask != D(last_ask))):
                        return None
                if track and (not stored or ts > last):
                    put(c, name, json.dumps([ts, str(bid), str(ask)]))
            return quote if not entry or fresh(quote, at=at, entry=True) else None
        except (ValueError, TypeError, AttributeError, InvalidOperation, OSError, KeyError):
            return None

    @classmethod
    def for_simulation(cls, path, broker, settings, *, clock=None, evidence_trust=None, execution_channel=None):
        """Explicit test-only dispatch. Normal construction always selects observation."""
        if (not isinstance(broker, OfflinePaperTransport) or isinstance(broker, AlpacaPaper)
                or not settings.alpaca.is_paper or settings.alpaca.api_key or settings.alpaca.api_secret):
            raise ValueError("offline simulation requires an uncredentialed test transport")
        executor = cls(path, broker, settings, clock=clock, evidence_trust=evidence_trust,
                       execution_channel=execution_channel)
        executor._simulation_broker = broker
        return executor

    @property
    def _simulated_writer(self):
        return (self._simulation_broker is self.b and isinstance(self.b, OfflinePaperTransport)
                and not isinstance(self.b, AlpacaPaper) and self.s.alpaca.is_paper
                and not self.s.alpaca.api_key and not self.s.alpaca.api_secret
                and getattr(self.b, "orders_enabled", False) is True)

    @property
    def _dispatch_enabled(self):
        return self._simulated_writer

    def close(self):
        self._fence.close()

    def enable_transfer_supervision(self):
        """Acquire account authority for observing and transferring confirmed facts."""
        self._transfer_supervisor = True

    def _writer_operation(self):
        if self._dispatch_enabled or self._transfer_supervisor:
            return self._fence.operation()
        return writer_lock(self.path)

    def _fence_current(self, c):
        return (self.s.alpaca.expected_account_id == self._fence.account
                and self._fence.current(c))

    def _reconciliation_fence_current(self, c):
        return ((self._simulation_broker is None and not self._dispatch_enabled and not self._transfer_supervisor)
                or self._fence_current(c))

    def _require_reconciliation_fence(self, c):
        if not self._reconciliation_fence_current(c):
            raise ReconciliationMismatch(MismatchReason.SUPERVISOR_FENCE_CHANGED)

    def receive_verified_features(self, observation, signature):
        from supervisor_transfers import record_observation
        return record_observation(self, observation, signature)

    def receive_decision(self, channel, packet):
        from supervisor_transfers import import_decision
        return import_decision(self, channel, packet)

    def admit_activation_evidence(self, certificate):
        if not self._simulated_writer:
            return 'blocked'
        from supervisor_activation import admit
        try:
            return admit(self, certificate)
        except (WriterBusy, OSError, sqlite3.Error, ValueError, KeyError, TypeError, IndexError):
            return 'blocked'

    def advance_activation(self, certificate):
        """Only the fenced offline supervisor can consume promotion evidence."""
        if not self._simulated_writer or not isinstance(certificate, str):
            return 'blocked'
        from supervisor_activation import advance
        try:
            return advance(self, certificate)
        except (WriterBusy, sqlite3.Error, ValueError, KeyError, TypeError):
            return 'blocked'

    def reconcile_trades(self, open_trades=None, latest_prices=None):
        try:
            with self._writer_operation():
                return self._reconcile_locked()
        except WriterBusy:
            return [], False

    def _reconcile_locked(self, reserved_id="", market_quotes=None):
        try:
            snapshot_started = self._now()
            account, equity, bp, positions, orders, blocked = self.b.snapshot()
            with db(self.path) as c:
                account_was = get(c, 'account')
                since = get(c, 'since')
                full_scan = get(c, 'full_scan_day') != self._now()[:10]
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
            with db(self.path, True) as c:
                self._require_reconciliation_fence(c)
                put(c, 'broker_observation', json.dumps({
                    'observed_at': self._now(), 'equity': str(equity), 'available_buying_power': str(bp),
                    'account_blocked': blocked, 'open_order_count': len(orders),
                    'open_orders': getattr(self.b, 'order_observations', None),
                    'positions': {symbol: str(qty) for symbol, qty in positions.items()},
                }))
            quotes = {symbol: self._recent_quote(symbol, entry=False, track=True)
                      for symbol in positions if symbol in PAPER_EQUITIES}
            sessions = {symbol: self._broker_session(symbol) for symbol in quotes}
            activities = self.b.fills(since)
            with db(self.path) as c:
                to_check = orders_to_check(c, pending, activities)
                terms = {cid: c.execute('select asset_id,limit_price from execution_limits where intent=?',
                                        (cid,)).fetchone() for cid in to_check}
            observed = {cid: read_order(self.b, intent, terms[cid]) for cid, intent in to_check.items()}
            simulated_dispatch = self._simulated_writer
            if simulated_dispatch:
                from paper_protection import collect_protective_exits, record_protective_exits, verify_protection
                exits = collect_protective_exits(self.path, self.b, account)
            with db(self.path, True) as c:
                self._require_reconciliation_fence(c)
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
                    if record_fill(c, activity, at=self.clock()):
                        changed = True
                    record_fill_fee(c, activity['id'], activity.get('fee'))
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
                    if age(r['opened'], self.clock()) < -2:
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
                at = self.clock()
                bids = {}
                for lot in rows:
                    symbol = lot['symbol']
                    quote = quotes.get(symbol)
                    opened, close = self._session_window(c, lot, sessions.get(symbol))
                    if self._eligible_mark(lot, quote, at, opened, close):
                        bids[symbol] = quote[0]
                self._broker_risk_halts(c, equity, self._now())
                reconcile_account(c, self.risk, at, bids)

            if simulated_dispatch:
                verified = verify_protection(self.path, self.b, account, rows, self._require_reconciliation_fence)
                for row in rows:
                    row['protected_stop'], row['protected_target'] = verified[row['id']]
            with db(self.path, True) as c:
                self._require_reconciliation_fence(c)
                if get(c, 'execution_limit_breach'):
                    raise ReconciliationMismatch(MismatchReason.EXECUTION_LIMIT_BREACH)
                if not 0 <= age(snapshot_started, self.clock()) <= 30:
                    raise ReconciliationMismatch(MismatchReason.SNAPSHOT_EXPIRED)
                put(c, 'snapshot', 'ok')
                put(c, 'snapshot_reason', 'reconciled')
                put(c, 'snapshot_attempt_at', self._now())
                put(c, 'sync_at', snapshot_started)
                if full_scan:
                    put(c, 'full_scan_day', snapshot_started[:10])
            if self.execution_channel is not None:
                # Fills and fees are the durable source. A failed cross-service
                # transfer must leave reconciliation and protection available.
                try:
                    self._export_confirmed()
                except (OSError, ValueError, sqlite3.Error):
                    import logging
                    logging.getLogger('paper_daemon').warning('Execution facts await transfer')
            if market_quotes is not None:
                market_quotes.update(quotes)
            return (rows, True)
        except Exception as exc:
            with db(self.path, True) as c:
                if self._reconciliation_fence_current(c):
                    put(c, 'snapshot', 'unknown')
                    # Remote exception messages can contain account data.
                    put(c, 'snapshot_reason', safe_failure_reason(exc))
                    put(c, 'snapshot_attempt_at', self._now())
                rows = [dict(r, reconciliation='unknown') for r in c.execute('select * from lots') if D(r['qty'])]
            return (rows, False)

    def _export_confirmed(self):
        from execution_transfer import reissue_pending
        from supervisor_transfers import export_facts
        with db(self.path, True) as c:
            if not self._fence_current(c):
                raise ValueError('execution export may only run under the supervisor fence')
            # Include late fees and facts that predate an interrupted transfer.
            # A new recovery channel starts its own cursor; fact IDs stay stable.
            checked = self._now()
            reissue_pending(c, self.execution_channel, published_at=checked)
            fills = c.execute('SELECT id FROM fills ORDER BY at,id').fetchall()
            export_facts(c, self.execution_channel, fills, checked, self.policy)

    def _entry_evidence(self, symbol, decision):
        quote = self._recent_quote(symbol, entry=True, track=True)
        if quote is None:
            return None
        try:
            evidence = self.b.entry_evidence(symbol, decision)
            if isinstance(evidence, EntryEvidence):
                return quote, evidence
        except Exception:
            pass
        return None

    def _sized_quantity(self, c, quote, gap, exclude_intent=None, *, policy=None):
        if amt(get(c, 'equity')) <= amt(get(c, 'peak')) * D('.90'):
            return D(0)
        equity, available = allocated_funds(c, self.risk, self.clock(), exclude_intent)
        available = min(available, amt(get(c, 'buying_power')), amt(get(c, 'equity')))
        return entry_quantity(policy or self.policy, equity, available, quote[0], quote[1], gap)

    def _decision_fact(self, c, symbol, decision, strategy):
        if get(c, 'supervisor_routing'):
            from supervisor_transfers import active_policy, current_decision
            from supervisor_activation import _recovery, _routing
            from execution_transfer import policy_id
            fact = current_decision(c, symbol)
            if (fact and fact['t'] == stamp(decision) and fact['strategy'] == strategy
                    and fact['routing_generation'] == _routing(c)['generation']
                    and fact['owner_generation'] == int(get(c, 'writer_generation'))
                    and fact['recovery_generation'] == _recovery(c)
                    and fact['policy'] == policy_id(self.policy)
                    and active_policy(c, fact['regime'], strategy) is not None):
                return fact
            return None
        return c.execute("""select b.interval_start,b.interval_end,b.received_at,s.decided_at,d.*
            from usable_bars b join decision_snapshots s on s.symbol=b.symbol and s.t=b.t
            join decisions d on d.symbol=s.symbol and d.t=s.t and d.strategy=s.strategy
            where b.symbol=? and b.t=? and s.strategy=? and s.lot=? and s.regime=d.regime
            and s.content_hash=b.content_hash and s.received_at=b.received_at
            and s.history_ready=1 and s.readiness_mask=? and s.flags is not null and b.interval_kind='XNYS_1m'""",
            (symbol, decision, strategy, key('lot', symbol, decision),
             (1 << len(FEATURES)) - 1)).fetchone()

    def _decision_permits(self, fact, evidence, account, quote, *, entry):
        try:
            return (fact is not None and isinstance(evidence, EntryEvidence)
                    and instant(fact['interval_start']) == instant(evidence.interval_start)
                    and instant(fact['interval_end']) == instant(fact['t'])
                    and instant(fact['received_at']) == instant(evidence.published_at)
                    and (fact['decided_at'] is None or instant(fact['decided_at']) == instant(evidence.decided_at))
                    and evidence.permits(account, fact['symbol'], fact, quote, self.clock(), entry=entry))
        except (ValueError, TypeError, AttributeError, OverflowError):
            return False

    def _order_capabilities(self, symbol):
        try:
            caps = self.b.order_capabilities(symbol)
        except Exception:
            return None
        return caps if isinstance(caps, OrderCapabilities) else None

    def _broker_risk_halts(self, c, equity, at):
        """An independent dedicated-account veto. Allocated valuation is canonical."""
        today = at[:10]
        previous_day = get(c, 'risk_observation_day', '')
        if today < previous_day:
            raise ValueError('broker risk clock regressed')
        if today != previous_day:
            put(c, 'account_day_open_equity', get(c, 'risk_last_equity', str(equity)))
            put(c, 'risk_observation_day', today)
        if equity <= amt(get(c, 'peak'), True) * D('.90'):
            if get(c, 'allocated_drawdown_halt') != 'YES':
                put(c, 'drawdown_halt_reason', 'broker_equity_drawdown')
                put(c, 'drawdown_halt_observed_at', at)
            put(c, 'allocated_drawdown_halt', 'YES')
        if equity <= amt(get(c, 'account_day_open_equity')) - self.policy.daily_loss:
            if get(c, 'daily_halt_utc', '') < today:
                put(c, 'daily_halt_reason_' + today, 'broker_equity_daily_loss')
                put(c, 'daily_halt_observed_at_' + today, at)
            put(c, 'daily_halt_utc', today)
        put(c, 'risk_last_equity', equity)

    def _risk_halted(self, c):
        # Spendable cash can legitimately be zero because the pending entry
        # reserves it. Risk cancellation uses equity and latches, not free cash.
        return allocated_funds(c, self.risk, self.clock())[0] <= 0

    def _inventory_allows_order(self, c, cid, symbol, side, qty, limit_price, caps):
        if not self._fence_current(c):
            return False
        if (not self._dispatch_enabled or not self.s.alpaca.is_paper
                or get(c, 'snapshot') != 'ok' or not 0 <= age(get(c, 'sync_at'), self.clock()) <= 30
                or not get(c, 'account') or get(c, 'account_blocked') != '0'
                or qty != qty.quantize(D('.000000001'))):
            return False
        return (caps is not None
                and caps.permits(self.s.alpaca, get(c, 'account'), symbol, side, qty, limit_price, at=self.clock())
                and not c.execute(f"select 1 from intents where state not in {TERMINAL_SQL} and id!=?", (cid,)).fetchone())

    def _authorized(self, c, cid, symbol, side, qty, lot, strategy, gap, decision, evidence, caps):
        limit_price = evidence[0][1] if side == 'buy' and evidence else None
        if (not callable(getattr(self.b, 'submit_protected', None))
                or not callable(getattr(self.b, 'reduce_protected', None))
                or not self._inventory_allows_order(c, cid, symbol, side, qty, limit_price, caps)):
            return False
        held = [r for r in c.execute('select * from lots') if amt(r['qty'])]
        if side == 'sell':
            return any(r['id'] == lot and r['symbol'] == symbol and r['strategy'] == strategy
                       and amt(r['gap'], True) == gap and amt(r['qty']) >= qty for r in held)
        if (side != 'buy' or held or os.getenv('PAPER_ENTRIES_ENABLED') != 'YES'
                or symbol not in PAPER_EQUITIES or lot != key('lot', symbol, decision)
                or symbol not in self.s.universe.equities or not evidence
                or (not get(c, 'supervisor_routing') and not entry_allowed(c, symbol, decision, strategy))
                or (get(c, 'supervisor_routing') and get(c, 'integrity_entries_paused', 'YES') != 'NO')):
            return False
        quote, capabilities = evidence
        if not fresh(quote, at=self.clock()):
            return False
        fact = self._decision_fact(c, symbol, decision, strategy)
        if not self._decision_permits(fact, capabilities, get(c, 'account'), quote, entry=True):
            return False
        atr = fact['atr']
        if atr is None or gap != amt(atr, True) * STOP_ATR:
            return False
        return (qty == self._sized_quantity(c, quote, gap, cid)
                and qty * quote[1] >= capabilities.minimum_notional)

    def _order(self, symbol, side, qty, lot, strategy, gap, decision):
        if not self._dispatch_enabled or not self.s.alpaca.is_paper:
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
        if get(c, 'supervisor_routing'):
            from supervisor_transfers import active_policy
            fact = self._decision_fact(c, symbol, decision, strategy)
            spec = active_policy(c, fact['regime'], strategy) if fact else None
            origin = (dict(source=spec.get('source', 'declarative'), spec=spec, regime=fact['regime'],
                           content_hash=fact['content_hash'], feature_version=fact['feature_version'],
                           route_generation=fact['routing_generation'])
                      if spec else None)
        else:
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
                        if self._fence_current(c):
                            c.execute("update intents set state='rejected_locally' "
                                      "where id=? and state='reserved_local'", (cid,))
                return None
            # Read the broker and sidecar outside the operational write transaction.
            caps = self._order_capabilities(symbol)
            evidence = self._entry_evidence(symbol, decision) if side == 'buy' else None
            halted = side == 'buy' and self._legacy_learning_halt()
            with db(self.path, True) as c:
                if not self._fence_current(c):
                    return None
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
                                  [(cid, state, self._now()) for state in ('proposed', 'authorized')])
                    c.execute("insert into intents(id,lot,symbol,strategy,side,qty,stop_gap,state,created) "
                              "values(?,?,?,?,?,?,?,'reserved_local',?)",
                              (cid, lot, symbol, strategy, side, str(qty), str(gap), self._now()))
                    c.execute("insert into execution_limits(intent,account,asset_id,manifest,limit_price) "
                              "values(?,?,?,?,?)", (cid, *terms))
                    record_reservation(c, cid, terms[3], self.policy.fee_per_order)
                    if side == 'buy':
                        self._record_entry_authority(c, cid, evidence)
                        put(c, 'lot_session_open_' + lot, stamp(evidence[1].session_open))
                        put(c, 'lot_session_close_' + lot, stamp(evidence[1].session_close))
                else:
                    reserved = c.execute("select account,asset_id,manifest,limit_price from execution_limits "
                                         "where intent=?", (cid,)).fetchone()
                    allowed = terms is not None and reserved is not None and terms == tuple(reserved)
                    state = 'dispatching' if allowed else 'rejected_locally'
                    updated = c.execute("update intents set state=? where id=? and state='reserved_local'", (state, cid))
                    if updated.rowcount != 1 or not allowed:
                        return None
        try:
            order = self._send_order(cid, symbol, side, qty, lot, gap, terms[3])
            verify_order_identity(order, dict(id=cid, symbol=symbol, side=side, qty=qty, broker=None),
                                  dict(asset_id=terms[1], limit_price=terms[3]))
            with db(self.path, True) as c:
                if not self._fence_current(c):
                    return None
                saved = c.execute("update intents set broker=?,state='acknowledged' "
                                  "where id=? and state='dispatching'", (order.id, cid))
                if saved.rowcount != 1:
                    return None
        except Exception as error:
            with db(self.path, True) as c:
                if self._fence_current(c):
                    state = "rejected_locally" if type(error) is DispatchRefused else "submission_unknown"
                    c.execute("update intents set state=? where id=? and state='dispatching'", (state, cid))
            return None
        return order

    def _legacy_learning_halt(self):
        with db(self.path) as c:
            legacy = not get(c, 'supervisor_routing')
        return legacy and learning_halted(self.path)

    def _record_entry_authority(self, c, cid, evidence):
        """A separately authorized profile can record its own permit with the reservation."""

    def _send_order(self, cid, symbol, side, qty, lot, gap, limit):
        if side == 'buy':
            return self.b.submit_protected(cid, symbol, qty, lot, gap, D(limit))
        return self.b.reduce_protected(cid, symbol, qty, lot)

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
            entries = c.execute(f"""select id, broker, symbol, state from intents
                    where lot=? and side='buy' and state not in {TERMINAL_SQL}""", (lot['id'],)).fetchall()
        if not entries:
            return True
        if len(entries) != 1 or not self._dispatch_enabled:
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
                    or get(c, 'snapshot') != 'ok' or not 0 <= age(get(c, 'sync_at'), self.clock()) <= 30
                    or not capabilities.permits_cancel(
                        self.s.alpaca, get(c, 'account'), entry['symbol'], at=self.clock())
                    or get(c, 'cancel_requested_' + entry['id'])):
                return False
            changed = c.execute("""update intents set state='cancel_requested'
                where id=? and broker=? and side='buy' and symbol=? and lot=?
                and state in ('accepted','new','pending_new','partially_filled')""",
                (entry['id'], entry['broker'], entry['symbol'], lot['id']))
            if changed.rowcount != 1:
                return False
            put(c, 'cancel_requested_' + entry['id'], self._now())
        try:
            cancel(entry['broker'])
        except DispatchRefused:
            # This exception proves the transport was never invoked. Retain
            # the transition history and let a later reconciliation decide.
            with db(self.path, True) as c:
                if self._fence_current(c):
                    restored = c.execute("""update intents set state=?
                        where id=? and broker=? and state='cancel_requested'""",
                        (entry['state'], entry['id'], entry['broker']))
                    if restored.rowcount == 1:
                        c.execute('delete from meta where k=?', ('cancel_requested_' + entry['id'],))
            return False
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
                    if not self._risk_halted(c):
                        return True
                    entries = c.execute(f"""select distinct lot as id from intents where side='buy'
                        and state not in {TERMINAL_SQL}""").fetchall()
                return all(self._cancel_remainder(entry) for entry in entries)
        except WriterBusy:
            return False

    def get_active_orders(self):
        return self.b.get_active_orders()

    def _exit_signal(self, lot, decision, quote, account):
        if (not decision or decision['strategy'] != lot['strategy'] or decision['target'] != 0
                or instant(decision['t']) < instant(lot['opened'])):
            return False
        try:
            capabilities = self.b.entry_evidence(lot['symbol'], decision['t'])
            with db(self.path) as c:
                fact = self._decision_fact(c, lot['symbol'], decision['t'], lot['strategy'])
                return self._decision_permits(fact, capabilities, account, quote, entry=False)
        except (AttributeError, ValueError, TypeError, OSError, InvalidOperation):
            return False

    def _broker_session(self, symbol):
        try:
            start = getattr(self.b, 'session_open', None)
            close = getattr(self.b, 'session_close', None)
            return (start(symbol) if start else None, close(symbol) if close else None)
        except Exception:
            return None, None

    @staticmethod
    def _session_window(c, lot, current):
        start, close = current or (None, None)
        start = start or get(c, 'lot_session_open_' + lot['id'])
        close = close or get(c, 'lot_session_close_' + lot['id'])
        return instant(start) if start else None, instant(close) if close else None

    @staticmethod
    def _eligible_mark(lot, quote, at, opened, close):
        if not fresh(quote, at=at, entry=False):
            return False
        quoted_at = instant(quote[2])
        return (quoted_at >= instant(lot['opened'])
                and (opened is None or opened <= min(at, quoted_at))
                and (close is None or max(at, quoted_at) <= close))

    def sync_positions(self):
        quotes = {}
        try:
            with self._writer_operation():
                lots, ok = self._reconcile_locked(market_quotes=quotes)
        except WriterBusy:
            return 'unknown: no order'
        if not ok:
            return 'unknown: no order'
        with db(self.path) as c:
            decisions = {r['symbol']: dict(r) for r in c.execute("""
                select d.* from decisions d join watermarks w on w.symbol=d.symbol and w.t=d.t
                order by d.symbol""")}
            if get(c, 'supervisor_routing'):
                from supervisor_transfers import current_decision
                decisions = {symbol: fact for symbol in sorted(PAPER_EQUITIES)
                             if (fact := current_decision(c, symbol))}
            account = get(c, 'account')
            halted = self._risk_halted(c)
            pending = c.execute(f"select 1 from intents where side='buy' and state not in {TERMINAL_SQL}").fetchone()
            capture = get(c, 'shadow_quote_capture') == 'v3'
        if halted and pending and self._simulated_writer:
            if not self._risk_cancel_entries():
                return 'entry halted; remainder cancellation unresolved'
            try:
                with self._writer_operation():
                    lots, ok = self._reconcile_locked(market_quotes=quotes)
            except WriterBusy:
                return 'unknown: no order'
            if not ok:
                return 'unknown: no order'
        capabilities = {}
        try:
            return self._manage(lots, quotes, decisions, account, halted, capabilities)
        finally:
            if capture:
                self._capture_shadow(quotes, decisions, account, capabilities)

    def _capture_shadow(self, quotes, decisions, account, capabilities):
        """Record this poll after owned reductions have been handled."""
        try:
            from learning_runtime import record_shadow_quotes

            tape_quotes = []
            unknown = []
            for symbol in sorted(PAPER_EQUITIES.intersection(self.s.universe.equities)):
                if symbol not in quotes:
                    quotes[symbol] = self._recent_quote(symbol, entry=False)
                raw = quotes.get(symbol)
                if raw is None:
                    unknown.append(symbol)
                    continue
                evidence = capabilities.get(symbol)
                if evidence is None and symbol in decisions:
                    try:
                        evidence = self.b.entry_evidence(symbol, decisions[symbol]['t'])
                    except Exception:
                        evidence = None
                if not isinstance(evidence, EntryEvidence) or evidence.account != account or evidence.symbol != symbol:
                    unknown.append(symbol)
                    allowed = False
                else:
                    allowed = (evidence.regular_session is True and evidence.fractionable is True
                               and evidence.protection_verified is True and evidence.feature_ready is True
                               and abs(evidence.clock_offset_seconds) <= 2
                               and D(0) < evidence.minimum_notional <= self.policy.order_cap)
                tape_quotes.append(Quote(symbol, instant(raw[2]), raw[0], raw[1], entry_ok=allowed))
            record_shadow_quotes(self.path, self.clock(), tape_quotes, unknown=unknown)
        except Exception as exc:
            # A failed research journal cannot change an owned protective transition.
            import logging
            logging.getLogger('paper_daemon').warning('Shadow quote capture unavailable (%s)', type(exc).__name__)

    def _manage(self, lots, quotes, decisions, account, halted, capabilities):
        for lot in lots:
            symbol = lot['symbol']
            quote = quotes.get(symbol)
            at = self.clock()
            if not fresh(quote, at=at, entry=False):
                continue
            current_session = self._broker_session(symbol)
            with db(self.path) as c:
                opened, close = self._session_window(c, lot, current_session)
            if not self._eligible_mark(lot, quote, at, opened, close):
                continue
            flat = self._exit_signal(lot, decisions.get(symbol), quote, account)
            basis = amt(lot['basis'], True) / amt(lot['qty'], True)
            session_exit = ((close is not None and at >= close - timedelta(minutes=5))
                            or (opened is not None and instant(lot['opened']) < opened))
            why = exit_reason(quote[0], basis, amt(lot['gap'], True), session_exit, flat, halted)
            if why is None and 'protected_stop' in lot and (
                    quote[0] <= lot['protected_stop'] or quote[0] >= lot['protected_target']):
                why = 'independent_protection'
            if why:
                return 'exit submitted' if self._close_position(lot, self._now()[:16]) else 'exit pending or blocked'

        if lots or not self._simulated_writer or os.getenv('PAPER_ENTRIES_ENABLED') != 'YES':
            return 'entries paused or exposure held'
        for d in decisions.values():
            symbol, decision, strategy = d['symbol'], d['t'], d['strategy']
            if (d['target'] != 1 or symbol not in PAPER_EQUITIES or not 0 <= age(decision, self.clock()) <= 300
                    or d['atr'] is None or not D(str(d['atr'])).is_finite() or D(str(d['atr'])) <= 0):
                continue
            quote = self._recent_quote(symbol, entry=False)
            quotes[symbol] = quote
            if not fresh(quote, at=self.clock()):
                continue
            try:
                capabilities[symbol] = self.b.entry_evidence(symbol, decision)
            except Exception:
                continue
            evidence = (quote, capabilities[symbol])
            gap = amt(d['atr'], True) * STOP_ATR
            lot = key('lot', symbol, decision)
            cid = key('order', 'buy', symbol, decision, lot)
            with db(self.path) as c:
                qty = self._sized_quantity(c, evidence[0], gap)
                if (not qty or c.execute('select 1 from intents where id=?', (cid,)).fetchone()
                        or not self._decision_permits(self._decision_fact(c, symbol, decision, strategy),
                                                      evidence[1], account, quote, entry=True)):
                    continue
            return 'entry submitted' if self._open_position(symbol, qty, strategy, gap, decision) else 'entry pending or blocked'
        return 'no new order'
