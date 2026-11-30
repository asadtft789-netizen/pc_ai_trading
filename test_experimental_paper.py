"""The actual experimental supervisor and HTTP request construction on a fake venue."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from email.message import Message
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, build_opener
from urllib.response import addinfourl

from collector_alpaca import encode
from config import PAPER_ORIGIN, Settings
from experimental_paper import ExperimentalPaperExecutor
from experimental_paper_authority import (ATTEMPT, EVIDENCE, PROFILE, QUALIFICATION, REVOKED, InstalledAuthority,
                                          account_id, risk_id, validate_permit, validate_qualification, verify_review)
from experimental_paper_gateway import ExperimentalPaperGateway
from experiment_store import read
from learning_loop import digest
from market_data_collector import QUOTE_VERSION, SYMBOLS
from paper_gateway import AlpacaPaper, PaperObservationOnly
from paper_store import db, get, init, put, stamp
from strategy_worker import SEED
import statistical_release
from supervisor_quote_poll import VALUES


class ExperimentalPaper(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("supervisor_fence.fence_root", return_value=self.root / "fences"))
        self.path = init(self.root / "super.sqlite", role="supervisor")
        defaults = Settings.load()
        self.settings = replace(defaults, alpaca=replace(defaults.alpaca,
            expected_account_id="fixture-account", expected_asset_ids=(("AAPL", "fixture-asset"),),
            api_key="fixture-key", api_secret="fixture-secret"))
        self.at = datetime(2025, 11, 28, 15, 30, 5, tzinfo=timezone.utc)
        self.cut = self.at.replace(second=0)
        self.ask, self.bid = D("100"), D("99.99")
        self.revoked = False
        self.stale = False
        self.ambiguous = False
        self.foreign = False
        self.revoke_at_wire = False
        self.revoke_fence_at_wire = False
        self.foreign_inventory_at_wire = False
        self.publish_foreign = False
        self.orders, self.fills, self.requests = {}, [], []
        self.position = D(0)
        self.authority = SimpleNamespace(qualification=self.qualification, permit=self.permit, feature=self.feature,
                                         revocations=lambda: ((), None))
        self.enterContext(patch("experimental_paper.InstalledAuthority", return_value=self.authority))
        self.enterContext(patch("experimental_paper.read_publication", side_effect=self.quotes))
        self.enterContext(patch("paper_gateway.build_opener", return_value=SimpleNamespace(open=self.send)))
        self.enterContext(patch("experimental_paper_gateway.build_opener",
                                return_value=SimpleNamespace(open=self.send)))
        self.executor = self.make()
        spec = {"source": SEED, "guard": None, "parameters": {}, "weights": {}}
        self.q = {"version": QUALIFICATION, "revision": "a" * 40,
                  "account": account_id(self.settings.alpaca), "risk": risk_id(self.executor.policy),
                  "attempt": "a" * 32, "recovery_generation": 4, "terminal_pin": "b" * 64,
                  "evidence": {name: digest(name) for name in EVIDENCE},
                  "collector": {"source": "alpaca-iex-raw-v1", "generation": "1" * 32, "uid": 9001},
                  "instruments": {"AAPL": {"asset": "fixture-asset", "minimum": "1",
                                           "quantity_step": "0.000000001", "price_step": "0.01"}}}
        self.p = {name: self.q[name] for name in ("revision", "account", "risk", "collector", "recovery_generation")}
        self.p.update(profile=PROFILE, qualification=digest(self.q), strategy=digest(spec), spec=spec,
                      symbols=["AAPL"], session="2025-11-28",
                      starts_at="2025-11-28T14:30:00Z", ends_at="2025-11-28T17:55:00Z",
                      expires_at="2025-11-28T18:00:00Z")
        with self.executor._writer_operation(), db(self.path) as c:
            self.p.update(ledger=get(c, "writer_ledger_identity"), writer_generation=int(get(c, "writer_generation")))

    def make(self):
        instance = ExperimentalPaperExecutor(self.path, self.settings, clock=lambda: self.at)
        self.addCleanup(instance.close)
        return instance

    def qualification(self):
        return self.q, digest(self.q)

    def permit(self):
        if self.revoked:
            raise ValueError("fixture revocation")
        return self.p, digest(self.p)

    def feature(self, symbol, permit):
        return {"interval_start": stamp(self.cut - timedelta(hours=1)), "interval_end": stamp(self.cut),
                "published_at": stamp(self.cut + timedelta(seconds=1)),
                "decided_at": stamp(self.cut + timedelta(seconds=2)), "target": 1, "atr": "1",
                "original": "c" * 64, "artifact_pin": "d" * 64}

    def quotes(self, *_):
        event = self.at - timedelta(seconds=11 if self.stale else 1)
        source = self.q["collector"]
        fields = {"bid": str(self.bid), "ask": str(self.ask), "bid_size": 1, "ask_size": 1,
                  "bid_exchange": "V", "ask_exchange": "V", "tape": "C", "conditions": ["R"]}
        assert set(fields) == set(VALUES)
        member = dict(fields, quality="observed", event_at=stamp(event), acquired_at=stamp(self.at),
                      receipt="e" * 64, payload_sha256="a" * 64, revision_of=None,
                      observation_sha256=sha256(encode(fields)).hexdigest())
        return {"version": QUOTE_VERSION, "origin": "authorized_equity", "source": source["source"],
                "generation": source["generation"], "session": self.p["session"], "poll_at": stamp(self.at),
                "poll_receipt": "b" * 64, "quotes": {symbol: dict(member, sequence=i + 1,
                    source=f"{source['source']}/{source['generation']}/{symbol}")
                    for i, symbol in enumerate(SYMBOLS)}}

    def send(self, request, timeout):
        url = urlsplit(request.full_url)
        self.assertEqual((url.scheme, url.netloc), ("https", "paper-api.alpaca.markets"))
        path, method = url.path, request.method
        self.requests.append((method, path))
        if method == "POST":
            order = json.loads(request.data)
            order.update(id="broker-" + str(len(self.orders) + 1), asset_id="fixture-asset",
                         status="new", filled_qty="0")
            self.orders[order["client_order_id"]] = order
            if self.ambiguous:
                raise TimeoutError("fixture accepts a write then loses acknowledgement")
            return BytesIO(json.dumps(order).encode())
        if method == "DELETE":
            order = next(order for order in self.orders.values() if path.endswith("/" + order["id"]))
            self.fill(order["client_order_id"], ".002", "100")
            order["status"] = "canceled"
            response = BytesIO()
            response.status = 204
            return response
        if path == "/v2/account":
            payload = {"id": "foreign" if self.foreign else "fixture-account", "status": "ACTIVE",
                       "currency": "USD", "cash": "100", "buying_power": "100", "equity": "100",
                       "trading_blocked": False, "account_blocked": False, "trade_suspended_by_user": False}
        elif path == "/v2/clock":
            if self.revoke_at_wire:
                self.revoked = True
            if self.revoke_fence_at_wire:
                with db(self.path, True) as c:
                    put(c, "writer_generation", self.p["writer_generation"] + 1)
            self.publish_foreign = self.foreign_inventory_at_wire
            payload = {"is_open": True, "timestamp": stamp(self.at)}
        elif path == "/v2/positions":
            payload = [{"symbol": "AAPL", "asset_id": "fixture-asset", "qty": str(self.position),
                        "side": "long"}] if self.position else []
        elif path == "/v2/orders":
            payload = [order for order in self.orders.values() if order["status"] not in ("filled", "canceled")]
            if self.publish_foreign:
                payload.append({"id": "external", "client_order_id": "external", "asset_id": "fixture-asset"})
        elif path == "/v2/orders:by_client_order_id":
            payload = self.orders[parse_qs(url.query)["client_order_id"][0]]
        elif path == "/v2/assets/AAPL":
            payload = {"symbol": "AAPL", "id": "fixture-asset", "class": "us_equity", "status": "active",
                       "tradable": True, "fractionable": True}
        elif path == "/v2/account/activities/FILL":
            payload = self.fills
        else:
            self.fail(f"unexpected request {method} {path}")
        return BytesIO(json.dumps(payload).encode())

    def fill(self, cid, quantity, price):
        order = self.orders[cid]
        qty = D(order["filled_qty"]) + D(quantity)
        order["filled_qty"] = str(qty)
        order["status"] = "filled" if qty == D(order["qty"]) else "partially_filled"
        side = order["side"]
        self.fills.append({"id": "fill-" + str(len(self.fills)), "symbol": "AAPL", "side": side,
                           "price": price, "qty": quantity, "order_id": order["id"],
                           "transaction_time": stamp(self.at)})
        self.position += D(quantity) * (1 if side == "buy" else -1)

    def mutations(self):
        return [method for method, _ in self.requests if method != "GET"]

    def test_one_attempt_and_ambiguous_restart_do_not_resend(self):
        self.ambiguous = True
        self.assertEqual(self.executor.sync_positions(), "entry_refused_or_unresolved")
        cid, = self.orders
        self.executor.close()
        self.executor = self.make()
        self.assertEqual(self.executor.sync_positions(), "unresolved_reduction")
        self.assertEqual(self.executor.sync_positions(), "unresolved_open_order")
        self.assertEqual(sum(order["side"] == "buy" for order in self.orders.values()), 1)
        with db(self.path) as c:
            attempt = read(c, ATTEMPT, self.executor._session_identity(self.p))
        self.assertEqual(attempt["client_order_id"], cid)
        self.assertFalse(statistical_release.RELEASED_PROTOCOLS)
        self.assertEqual(self.executor.admit_activation_evidence("a" * 64), "blocked")

    def test_revocation_blocks_wire_after_reservation(self):
        self.revoke_at_wire = True
        self.assertEqual(self.executor.sync_positions(), "entry_refused_or_unresolved")
        self.assertEqual(self.mutations(), [])
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT state FROM intents").fetchone()[0], "rejected_locally")

    def test_redirected_post_is_unresolved_and_never_follows_to_live(self):
        sent = []

        class RedirectingVenue(HTTPSHandler):
            def https_open(self, request):
                sent.append((request.method, request.full_url))
                headers = Message()
                headers["Location"] = "https://api.alpaca.markets/v2/orders"
                response = addinfourl(BytesIO(), headers, request.full_url, 307)
                response.msg = "fixture temporary redirect"
                return response

        def opener(proxy, redirect):
            self.assertIsInstance(proxy, ProxyHandler)
            self.assertEqual(proxy.proxies, {})
            return build_opener(proxy, redirect, RedirectingVenue())

        with patch("experimental_paper_gateway.build_opener", side_effect=opener):
            self.assertEqual(self.executor.sync_positions(), "entry_refused_or_unresolved")
        self.assertEqual(sent, [("POST", PAPER_ORIGIN + "/v2/orders")])
        self.assertEqual(self.executor.sync_positions(), "unresolved_reconciliation")
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT state FROM intents").fetchone()[0], "submission_unknown")

    def test_changed_fence_refuses_wire_and_stale_writer_cannot_post_ack(self):
        self.revoke_fence_at_wire = True
        self.assertEqual(self.executor.sync_positions(), "unresolved_writer_authority")
        self.assertEqual(self.mutations(), [])
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT state FROM intents").fetchone()[0], "dispatching")

    def test_durable_revocation_prevents_reactivation_after_catalog_removal(self):
        identity = digest(self.p)
        self.authority.revocations = lambda: ([identity], "e" * 64)
        self.assertEqual(self.executor.sync_positions(), "entries_suspended")
        self.authority.revocations = lambda: ((), None)
        self.assertEqual(self.executor.sync_positions(), "entries_suspended")
        self.assertEqual(self.mutations(), [])
        with db(self.path) as c:
            self.assertEqual(read(c, REVOKED, identity)["pin"], "e" * 64)

    def test_wire_rechecks_inventory_and_a_restart_preserves_the_latch(self):
        self.foreign_inventory_at_wire = True
        self.assertEqual(self.executor.sync_positions(), "entry_refused_or_unresolved")
        self.assertEqual(self.mutations(), [])
        self.publish_foreign = self.foreign_inventory_at_wire = False
        self.executor.close()
        self.executor = self.make()
        with self.executor._writer_operation(), db(self.path, True) as c:
            self.p["writer_generation"] = int(get(c, "writer_generation"))
            put(c, "allocated_drawdown_halt", "YES")
        self.assertEqual(self.executor.sync_positions(), "entries_suspended")
        with db(self.path) as c:
            self.assertEqual(get(c, "allocated_drawdown_halt"), "YES")

    def test_partial_cancel_race_reduces_all_confirmed_quantity_after_revocation(self):
        self.assertEqual(self.executor.sync_positions(), "entry_acknowledged")
        cid, = self.orders
        self.at += timedelta(seconds=1)
        self.fill(cid, ".003", "100")
        self.revoked = True
        self.assertEqual(self.executor.sync_positions(), "reduction_acknowledged")
        self.assertEqual(self.mutations(), ["POST", "DELETE", "POST"])
        sell = next(order for order in self.orders.values() if order["side"] == "sell")
        self.assertEqual(D(sell["qty"]), D(".005"))
        self.assertEqual(sell["type"], "market")
        self.at += timedelta(seconds=1)
        self.fill(sell["client_order_id"], ".005", "99")
        self.executor.sync_positions()
        self.executor.sync_positions()
        self.assertEqual(self.mutations(), ["POST", "DELETE", "POST"])
        with db(self.path) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM fills").fetchone()[0], 3)
            self.assertIn('"broker_protection_confirmed": false', get(c, "experimental_paper_status"))

    def test_invalid_sizing_and_stale_data_and_foreign_account_never_write(self):
        self.ask, self.bid = D("100.01"), D("100")
        self.assertIn("no_quantity_on_qualified_grid", self.executor.sync_positions())
        self.ask, self.bid, self.stale = D("100"), D("99.99"), True
        self.assertEqual(self.executor.sync_positions(), "no_fresh_eligible_signal")
        self.stale = False
        self.foreign = True
        self.assertEqual(self.executor.sync_positions(), "unresolved_reconciliation")
        self.assertEqual(self.mutations(), [])

    def test_strict_transport_and_permit_binding(self):
        with self.assertRaises(PaperObservationOnly):
            AlpacaPaper(self.settings).submit("order", "AAPL", "buy", D(".01"))
        self.assertFalse(statistical_release.released({"profile": PROFILE}))
        gate = {"attempt": self.q["attempt"], "generation": 4, "terminal_pin": self.q["terminal_pin"]}
        validate_qualification(self.q, self.settings.alpaca, self.executor.policy, self.q["revision"], gate)
        validate_permit(self.p, self.q, digest(self.q))
        for field, value in (("account", "f" * 64), ("revision", "f" * 40),
                             ("expires_at", "2025-11-28T18:00:01Z"), ("strategy", "e" * 64),
                             ("symbols", ["SPY"]), ("recovery_generation", 3)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_permit(self.p | {field: value}, self.q, digest(self.q))
        with self.assertRaises(ValueError):
            self.executor.b._get("https://data.alpaca.markets", "/v2/account")
        config = replace(self.settings.alpaca, base_url="https://api.alpaca.markets")
        with self.assertRaisesRegex(ValueError, "dedicated paper"):
            ExperimentalPaperGateway(replace(self.settings, alpaca=config), lambda *_: None, lambda _: None)
        with self.assertRaisesRegex(ValueError, "exact installed supervisor"):
            InstalledAuthority(self.path, self.settings, self.executor.policy)
        self.assertEqual(self.mutations(), [])

    def test_signature_binds_exact_release_and_separate_reviewer(self):
        review = {"profile": PROFILE, "revision": "a" * 40, "reviewer": "Agent 4", "decision": "pass"}
        key_path, doc = self.root / "fixture-signing-key", self.root / "review.json"
        raw = json.dumps(review).encode()
        doc.write_bytes(raw)
        subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key_path)], check=True)
        subprocess.run(["/usr/bin/ssh-keygen", "-Y", "sign", "-f", str(key_path),
                        "-n", "phoenix-experimental-paper", str(doc)], check=True, capture_output=True)
        signature = doc.with_suffix(".json.sig").read_bytes()
        signers = b"phoenix-agent-4 " + key_path.with_suffix(".pub").read_bytes()
        verify_review(raw, signature, signers, review["revision"])
        with self.assertRaisesRegex(ValueError, "cover this release"):
            verify_review(raw, signature, signers, "b" * 40)
        with self.assertRaisesRegex(ValueError, "signature is unverified"):
            verify_review(raw+b" ", signature, signers, review["revision"])
