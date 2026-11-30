"""Fenced software-managed execution for the separately authorized paper profile."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, DecimalException
import json
from subprocess import SubprocessError
from types import SimpleNamespace

from config import PAPER_ORIGIN
from execution_transfer import require, sha
from executor import StrategyExecutor, TERMINAL_SQL
from experiment_store import append, read
from experimental_paper_authority import (ATTEMPT, INBOX, PERMIT, PROFILE, REVOKED, InstalledAuthority,
                                          allows_entry, regular_window)
from experimental_paper_gateway import ExperimentalPaperGateway
from learning_loop import digest
from market_data_collector import NEW_YORK, read_publication
from paper_order_policy import OrderCapabilities, WriterBusy, age, instant
from paper_protection import entry_stop_floor
from paper_reconciliation import MismatchReason, ReconciliationMismatch
from paper_store import amt, db, get, key, put, stamp
from portfolio_events import Decision, MarketFrame, decision_ok, exit_reason
from portfolio_policy import STOP_ATR
from supervisor_quote_poll import validated_quotes

UNAVAILABLE = (OSError, ValueError, KeyError, TypeError, AttributeError, DecimalException, OverflowError,
               SubprocessError)


class ExperimentalPaperExecutor(StrategyExecutor):
    def __init__(self, path, settings, *, clock=None):
        super().__init__(path, None, settings, clock=clock)
        self.authority = InstalledAuthority(path, settings, self.policy)
        self.b = ExperimentalPaperGateway(settings, self._at_wire_boundary, self._quote, clock=self.clock)
        self.capabilities = {}

    @property
    def _dispatch_enabled(self):
        return isinstance(self.b, ExperimentalPaperGateway)

    def _legacy_learning_halt(self):
        # The isolated experimental authority never uses a research route or certificate.
        return False

    def _poll(self, collector, *, symbol=None):
        packet = read_publication(INBOX, collector["uid"], "quotes")
        require(packet["origin"] == "authorized_equity", "experimental quotes require authorized source receipts")
        quotes = validated_quotes(packet, source=collector["source"], generation=collector["generation"],
                                  checked_at=self.clock(), symbol=symbol)
        return quotes, packet

    def _quote(self, symbol):
        qualification, _ = self.authority.qualification()
        quotes, _ = self._poll(qualification["collector"], symbol=symbol)
        quote = quotes[symbol]
        return quote.bid, quote.ask, stamp(quote.at)

    def _entry_evidence(self, symbol, decision=None):
        try:
            permit, permit_pin = self.authority.permit()
            feature = self.authority.feature(symbol, permit)
            quotes, packet = self._poll(permit["collector"])
            quote = quotes[symbol]
            opened, close = regular_window(permit["session"])
            start, end, published, decided = (instant(feature[k]) for k in (
                "interval_start", "interval_end", "published_at", "decided_at"))
            at = self.clock()
            decision_fact = Decision(symbol, permit["strategy"], start, end, published, decided,
                                     feature["target"], amt(feature["atr"], True))
            if ((decision is not None and instant(decision) != end)
                    or not decision_ok(decision_fact, MarketFrame(at, opened, close), quote, entry=True)):
                return None
            member = packet["quotes"][symbol]
            witness = {k: member[k] for k in ("sequence", "event_at", "receipt", "payload_sha256",
                                              "observation_sha256")}
            witness["poll_receipt"] = packet["poll_receipt"]
            return (quote.bid, quote.ask, stamp(quote.at)), SimpleNamespace(
                permit=permit, permit_pin=permit_pin, feature=feature, decision=decision_fact,
                session_open=opened, session_close=close, quote_witness=witness)
        except UNAVAILABLE:
            return None

    def _order_capabilities(self, symbol):
        try:
            qualification, _ = self.authority.qualification()
            terms = qualification["instruments"][symbol]
            asset = self.b.asset(symbol)
            if asset["id"] != terms["asset"] or asset["symbol"] != symbol:
                return None
            caps = OrderCapabilities(PAPER_ORIGIN, self.s.alpaca.expected_account_id, symbol, asset["id"],
                                     asset["class"], asset["status"], self._now(), asset["tradable"],
                                     asset["fractionable"], True, True, amt(terms["quantity_step"], True),
                                     amt(terms["price_step"], True))
            self.capabilities[symbol] = caps
            return caps
        except UNAVAILABLE:
            return None

    @staticmethod
    def _session_identity(permit):
        return digest([PROFILE, permit["account"], permit["session"]])

    def _owned_terms(self, c, lot):
        row = c.execute("""SELECT i.id,e.account,e.asset_id,e.manifest FROM intents i
            JOIN execution_limits e ON e.intent=i.id WHERE i.lot=? AND i.side='buy'""", (lot,)).fetchone()
        if not row:
            return None
        manifest = json.loads(row["manifest"])
        identity = manifest.get("permit")
        if manifest.get("profile") != PROFILE or not sha(identity):
            return None
        receipt = read(c, PERMIT, identity)
        if not receipt:
            return None
        permit = receipt["body"]
        attempt = read(c, ATTEMPT, self._session_identity(permit))
        if (digest(permit) != identity or not attempt or attempt["client_order_id"] != row["id"]
                or attempt["permit"] != identity or permit["account"] != get(c, "writer_account_hash")
                or permit["ledger"] != get(c, "writer_ledger_identity")
                or permit["writer_generation"] > int(get(c, "writer_generation"))
                or row["account"] != self.s.alpaca.expected_account_id):
            return None
        return row

    def _size(self, c, symbol, quote, gap, cid=None):
        qualification, _ = self.authority.qualification()
        terms = qualification["instruments"][symbol]
        if quote[1] % amt(terms["price_step"], True):
            return Decimal(0), "ask_off_qualified_price_grid"
        policy = replace(self.policy, minimum=max(self.policy.minimum, amt(terms["minimum"], True)),
                         quantity_step=amt(terms["quantity_step"], True))
        ceiling = min(policy.order_cap, policy.position_cap)
        if policy.minimum > ceiling:
            return Decimal(0), "broker_minimum_exceeds_order_or_position_cap"
        # Use the canonical sizer for both the venue feasibility bound and actual account sizing.
        from portfolio_events import entry_quantity

        if not entry_quantity(policy, policy.capital, policy.capital, quote[0], quote[1], gap):
            return Decimal(0), "no_quantity_on_qualified_grid_meets_minimum_caps_and_stop_risk"
        qty = self._sized_quantity(c, quote, gap, cid, policy=policy)
        return qty, "entry_eligible" if qty else "insufficient_reconciled_allocation_or_risk_budget"

    def _authorized(self, c, cid, symbol, side, qty, lot, strategy, gap, decision, evidence, caps):
        limit = evidence[0][1] if side == "buy" and evidence else None
        if not self._inventory_allows_order(c, cid, symbol, side, qty, limit, caps):
            return False
        if get(c, "state_role") != "supervisor":
            return False
        if side == "sell":
            owned = self._owned_terms(c, lot)
            row = c.execute("SELECT * FROM lots WHERE id=?", (lot,)).fetchone()
            return (owned and row and row["symbol"] == symbol and row["strategy"] == strategy
                    and amt(row["qty"]) == qty and amt(row["gap"], True) == gap)
        if side != "buy" or not evidence or get(c, "integrity_entries_paused") == "YES":
            return False
        quote, context = evidence
        permit = context.permit
        attempt = read(c, ATTEMPT, self._session_identity(permit))
        return (allows_entry(c, permit, self.clock()) and symbol in permit["symbols"]
                and symbol in self.s.universe.equities and strategy == permit["strategy"]
                and lot == key("lot", symbol, decision) and gap == context.decision.atr * STOP_ATR
                and (attempt is None or attempt == {"client_order_id": cid, "permit": digest(permit)})
                and not any(amt(row["qty"]) for row in c.execute("SELECT qty FROM lots"))
                and not c.execute("""SELECT 1 FROM fills f LEFT JOIN portfolio_fees p ON p.fill=f.id
                                     WHERE p.fill IS NULL LIMIT 1""").fetchone()
                and qty == self._size(c, symbol, quote, gap, cid)[0])

    def _record_entry_authority(self, c, cid, evidence):
        context = evidence[1]
        permit = context.permit
        identity = digest(permit)
        append(c, PERMIT, identity, {"body": permit, "pin": context.permit_pin})
        append(c, ATTEMPT, self._session_identity(permit), {"client_order_id": cid, "permit": identity})

    def _execution_terms(self, c, symbol, side, lot, strategy, decision, caps, evidence):
        if side == "sell":
            owned = self._owned_terms(c, lot)
            if owned and (owned["account"], owned["asset_id"]) == (caps.account, caps.asset_id):
                return caps.account, caps.asset_id, owned["manifest"], None
            return None
        context = evidence[1]
        body = {"profile": PROFILE, "permit": digest(context.permit), "strategy": strategy,
                "decision": decision, "lot": lot, "feature": digest(context.feature),
                "feature_artifact": context.feature["artifact_pin"], "original": context.feature["original"],
                "quote_witness": context.quote_witness}
        return caps.account, caps.asset_id, json.dumps(body, sort_keys=True), str(evidence[0][1].normalize())

    def _send_order(self, cid, symbol, side, qty, lot, gap, limit):
        return self.b.submit_order(cid, symbol, side, qty, Decimal(limit) if limit is not None else None)

    def _retain_wire_account(self, account):
        equity = amt(account["equity"], True)
        available = min(amt(account["buying_power"]), amt(account["cash"]))
        with db(self.path, True) as c:
            require(self._fence_current(c) and get(c, "snapshot") == "ok"
                    and 0 <= age(get(c, "sync_at"), self.clock()) <= 30, "uncertain wire ownership")
            # Apply the latest broker observation before evaluating sizing. An
            # intervening balance improvement cannot enlarge this reservation.
            put(c, "peak", max(amt(get(c, "peak"), True), equity))
            self._broker_risk_halts(c, equity, self._now())
            put(c, "equity", min(amt(get(c, "equity"), True), equity))
            put(c, "buying_power", min(amt(get(c, "buying_power")), available))

    def _at_wire_boundary(self, method, identity, payload, holdings, orders, account):
        self.authority.qualification()
        if method == "POST" and payload["side"] == "buy":
            # Loss latches survive a later refusal of the permit or order.
            self._retain_wire_account(account)
        with db(self.path) as c:
            require(self._fence_current(c) and get(c, "snapshot") == "ok"
                    and 0 <= age(get(c, "sync_at"), self.clock()) <= 30, "uncertain wire ownership")
            expected = {r["symbol"]: amt(r["qty"]) for r in c.execute("SELECT symbol,qty FROM lots")
                        if amt(r["qty"])}
            pending = {r["id"]: (r["broker"], r["asset_id"]) for r in c.execute(f"""
                SELECT i.id,i.broker,l.asset_id FROM intents i JOIN execution_limits l ON l.intent=i.id
                WHERE i.state NOT IN {TERMINAL_SQL} AND i.broker IS NOT NULL""")}
            require(holdings == expected and pending == {o.client_order_id: (o.id, o.asset_id) for o in orders},
                    "paper inventory changed before mutation")
            if method == "DELETE":
                row = c.execute("SELECT * FROM intents WHERE broker=? AND state='cancel_requested' AND side='buy'",
                                (identity,)).fetchone()
                owned = self._owned_terms(c, row["lot"]) if row else None
                require(owned and owned["id"] == row["id"], "cancel requires an owned entry remainder")
                return
            row = c.execute("SELECT * FROM intents WHERE id=? AND state='dispatching'", (identity,)).fetchone()
            require(method == "POST" and row and payload["client_order_id"] == identity
                    and (payload["side"], payload["symbol"]) == (row["side"], row["symbol"])
                    and amt(payload["qty"], True) == amt(row["qty"], True), "wire intent differs from reservation")
            at = self.clock()
            opened, close = regular_window(at.astimezone(NEW_YORK).date().isoformat())
            require(opened <= at < close, "paper mutation is outside the regular session")
            caps = self.capabilities.get(row["symbol"])
            qty, gap = amt(row["qty"], True), amt(row["stop_gap"], True)
            terms = c.execute("SELECT account,asset_id,manifest,limit_price FROM execution_limits WHERE intent=?",
                              (identity,)).fetchone()
            manifest = json.loads(terms["manifest"])
            cut = manifest["decision"] if row["side"] == "buy" else self._now()
            evidence = self._entry_evidence(row["symbol"], cut) if row["side"] == "buy" else None
            require(self._authorized(c, identity, row["symbol"], row["side"], qty, row["lot"], row["strategy"],
                                     gap, cut, evidence, caps)
                    and self._execution_terms(c, row["symbol"], row["side"], row["lot"], row["strategy"],
                                              cut, caps, evidence) == tuple(terms)
                    and (row["side"] == "sell" or amt(payload["limit_price"], True) == amt(terms["limit_price"], True)),
                    "experimental order lost authority before the wire boundary")

    def _report(self, state, *, exposure=False):
        with db(self.path, True) as c:
            self._require_reconciliation_fence(c)
            put(c, "experimental_paper_status", json.dumps(
                {"profile": PROFILE, "at": self._now(), "state": state,
                 "exposure": "possible_or_open" if exposure else "none_confirmed",
                 "protection": "software_managed", "broker_protection_confirmed": False}))
        return state

    def _retain_revocations(self):
        try:
            revoked, pin = self.authority.revocations()
        except UNAVAILABLE:
            # Permit admission reads the same artifact and refuses unavailable or malformed authority.
            return
        if revoked:
            with db(self.path, True) as c:
                self._require_reconciliation_fence(c)
                for identity in revoked:
                    if read(c, REVOKED, identity) is None:
                        append(c, REVOKED, identity, {"pin": pin, "at": self._now()})

    def sync_positions(self):
        try:
            with self._writer_operation():
                self._retain_revocations()
                quotes = {}
                lots, ok = self._reconcile_locked(market_quotes=quotes)
                if not ok:
                    return self._report("unresolved_reconciliation", exposure=True)
                return self._experimental_tick(lots, quotes)
        except WriterBusy:
            return "unresolved_writer_authority"
        except ReconciliationMismatch as error:
            if error.args == (MismatchReason.SUPERVISOR_FENCE_CHANGED,):
                return "unresolved_writer_authority"
            raise

    def _experimental_tick(self, lots, quotes):
        try:
            permit, _ = self.authority.permit()
        except UNAVAILABLE:
            permit = None
        at = self.clock()
        with db(self.path) as c:
            active = permit and allows_entry(c, permit, at)
            halted = self._risk_halted(c)
            pending = c.execute(f"SELECT id,lot,side FROM intents WHERE state NOT IN {TERMINAL_SQL}").fetchall()
            lot_ids = {row["lot"] for row in pending} | {row["id"] for row in lots}
            owners = [self._owned_terms(c, identity) for identity in lot_ids]
            if len(lots) > 1 or any(owner is None for owner in owners):
                return self._report("unresolved_order_or_position_ownership", exposure=True)
            if active and any(json.loads(owner["manifest"])["permit"] != digest(permit) for owner in owners):
                active = False
        try:
            opened, close = regular_window(at.astimezone(NEW_YORK).date().isoformat())
        except ValueError:
            opened = close = None
        draining = not active or halted or close is None or at >= close - timedelta(minutes=5)
        lot = lots[0] if lots else None
        trigger = "session_or_risk_drain" if draining else None
        if lot and not trigger:
            quote = quotes.get(lot["symbol"])
            if not self._eligible_mark(lot, quote, at, opened, close):
                return self._report("unresolved_stale_exit_quote", exposure=True)
            qty, gap = amt(lot["qty"], True), amt(lot["gap"], True)
            with db(self.path) as c:
                parent = self._owned_terms(c, lot["id"])
                total, floor = entry_stop_floor(c, lot["id"], gap, parent["id"])
            if total < qty:
                return self._report("unresolved_position_protection_basis", exposure=True)
            trigger = ("stop" if quote[0] <= floor else exit_reason(
                quote[0], amt(lot["basis"], True) / qty, gap, False, False, False))
        if pending:
            order, *others = pending
            if others or order["side"] == "sell" or not trigger:
                return self._report("unresolved_open_order", exposure=True)
            if not self._cancel_remainder({"id": order["lot"]}):
                return self._report("unresolved_cancel_or_fill_race", exposure=True)
            lots, ok = self._reconcile_locked()
            if not ok:
                return self._report("unresolved_post_cancel_inventory", exposure=True)
            lot = lots[0] if lots else None
        if lot:
            if not trigger:
                return self._report("position_monitored_in_software", exposure=True)
            if opened is None or not opened <= at < close:
                return self._report("unresolved_market_closed_exit", exposure=True)
            order = self._order_locked(lot["symbol"], "sell", amt(lot["qty"], True), lot["id"],
                                       lot["strategy"], amt(lot["gap"], True), self._now()[:16])
            return self._report("reduction_acknowledged" if order else "unresolved_reduction", exposure=True)
        if not active or halted:
            return self._report("entries_suspended")
        with db(self.path) as c:
            if read(c, ATTEMPT, self._session_identity(permit)):
                return self._report("experimental_session_attempt_consumed")
        status = "no_fresh_eligible_signal"
        for symbol in permit["symbols"]:
            evidence = self._entry_evidence(symbol)
            if not evidence:
                continue
            context = evidence[1]
            decision = stamp(context.decision.end)
            gap = context.decision.atr * STOP_ATR
            with db(self.path) as c:
                quantity, status = self._size(c, symbol, evidence[0], gap)
                if c.execute("""SELECT 1 FROM fills f LEFT JOIN portfolio_fees p ON p.fill=f.id
                                WHERE p.fill IS NULL LIMIT 1""").fetchone():
                    return self._report("unresolved_fees_block_entry")
            if quantity:
                order = self._order_locked(symbol, "buy", quantity, key("lot", symbol, decision),
                                           context.permit["strategy"], gap, decision)
                return self._report("entry_acknowledged" if order else "entry_refused_or_unresolved", exposure=True)
        return self._report(status)
