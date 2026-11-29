"""Paper feasibility and GET-only origin boundary, with fake HTTP."""
from contextlib import redirect_stdout
from dataclasses import replace
from decimal import Decimal
from email.message import Message
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, ProxyHandler, build_opener
from urllib.response import addinfourl

from config import PAPER_ORIGIN, Settings
from dashboard.paper_view import read_view
from paper_gateway import AlpacaPaper, NoRedirect
from paper_pilot import main, observe_account
from paper_store import init
from portfolio_events import ExecutionPolicy, entry_quantity


class PaperPilot(unittest.TestCase):
    def setUp(self):
        defaults = Settings.load()
        self.settings = replace(defaults, alpaca=replace(
            defaults.alpaca, api_key="fixture-key", api_secret="fixture-secret",
            expected_account_id="pinned-paper", expected_asset_ids=(("AAPL", "pinned-instrument"),)))
        self.account = {"id": "pinned-paper", "status": "ACTIVE", "currency": "USD",
                        "trade_suspended_by_user": False, "trading_blocked": False,
                        "account_blocked": False, "cash": "9", "equity": "10", "buying_power": "9"}
        self.asset = {"id": "pinned-instrument", "symbol": "AAPL", "class": "us_equity",
                      "status": "active", "tradable": True, "fractionable": True}

    def test_offline_status_cannot_enable_dispatch(self):
        with redirect_stdout(StringIO()) as output, patch("paper_gateway.build_opener") as opener:
            self.assertEqual(main([]), 0)
        opener.assert_not_called()
        result = json.loads(output.getvalue())
        self.assertEqual(result["account_observation"], {"state": "not_requested"})
        self.assertEqual(result["dispatch"], "blocked")
        self.assertIn("native_protection_absent_on_partial_entry", result["blockers"])

    def test_dashboard_exposes_the_hold_without_broker_access(self):
        with tempfile.TemporaryDirectory() as directory, patch("paper_gateway.build_opener") as opener:
            path = init(Path(directory) / "operational.sqlite")
            health = read_view("health", path=path)
        self.assertEqual(health["paper_pilot"]["dispatch"], "blocked")
        self.assertEqual(health["risk"]["position_protection"], "unverified")
        opener.assert_not_called()

    def test_canonical_limit_sizing_has_no_round_up_at_the_one_dollar_minimum(self):
        policy = ExecutionPolicy()
        capital = policy.capital
        gap = Decimal(2)
        self.assertEqual(entry_quantity(policy, capital, capital, Decimal("99.99"), Decimal("100"), gap),
                         Decimal(".01"))
        self.assertEqual(entry_quantity(policy, capital, capital, Decimal("100"), Decimal("100.01"), gap),
                         Decimal(0))
        self.assertEqual(Decimal(".009999000") * Decimal("100.01"), Decimal(".99999999000"))
        self.assertGreater(Decimal(".009999001") * Decimal("100.01"), policy.order_cap)

    def test_probe_has_fixed_get_routes_and_redacts_account_data(self):
        rows = [self.account, [], [], self.asset]
        sent = []

        def send(request, timeout):
            sent.append((request.method, request.full_url))
            return BytesIO(json.dumps(rows.pop(0)).encode())

        with patch("paper_gateway.build_opener", return_value=SimpleNamespace(open=send)):
            observed = observe_account(self.settings, ["AAPL"])
        self.assertEqual(sent, [("GET", PAPER_ORIGIN + path) for path in (
            "/v2/account", "/v2/positions", "/v2/orders?status=open&limit=500", "/v2/assets/AAPL")])
        self.assertEqual(observed["account_identity"], "matched")
        self.assertEqual(observed["open_positions"], 0)
        self.assertTrue(observed["instruments"]["AAPL"]["fractionable"])
        result = json.dumps(observed)
        for value in ("pinned-paper", "pinned-instrument", "fixture-secret", "buying_power"):
            self.assertNotIn(value, result)

    def test_account_mismatch_stops_before_inventory_and_asset_requests(self):
        wrong = self.account | {"id": "unexpected-paper"}
        with patch.object(AlpacaPaper, "_get", return_value=wrong) as get:
            with self.assertRaisesRegex(ValueError, "unexpected paper account"):
                observe_account(self.settings, ["AAPL"])
        get.assert_called_once_with(PAPER_ORIGIN, "/v2/account")

    def test_probe_rejects_unpinned_or_changed_asset_and_noncanonical_origin(self):
        with patch.object(AlpacaPaper, "_get") as get:
            for overrides in ({"expected_account_id": ""}, {"expected_asset_ids": ()},
                              {"api_secret": ""}, {"base_url": "https://api.alpaca.markets"},
                              {"base_url": PAPER_ORIGIN + "/"}):
                settings = replace(self.settings, alpaca=replace(self.settings.alpaca, **overrides))
                with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                    observe_account(settings, ["AAPL"])
            for universe in (["AAPL", "AAPL"], ["SPY"], ["../account"]):
                with self.subTest(universe=universe), self.assertRaises(ValueError):
                    observe_account(self.settings, universe)
            get.assert_not_called()
        for changed in ({"id": "foreign"}, {"class": "crypto"}, {"fractionable": "true"},
                        {"symbol": "MSFT"}, {"tradable": 1}):
            with self.subTest(changed=changed), patch.object(AlpacaPaper, "_get", side_effect=[
                    self.account, [], [], self.asset | changed]):
                with self.assertRaisesRegex(ValueError, "instrument identity"):
                    observe_account(self.settings, ["AAPL"])

    def test_probe_requires_private_supervisor_state_before_any_network(self):
        with patch("role_state.private_state_path", side_effect=ValueError("private")), \
                patch("paper_gateway.build_opener") as opener, redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["--observe-account"]), 1)
        opener.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["account_observation"]["state"], "refused_or_unavailable")

    def test_reconciliation_gateway_never_follows_redirects_or_uses_ambient_proxies(self):
        sent = []

        class RedirectingTLS(HTTPSHandler):
            def https_open(self, request):
                sent.append(request.full_url)
                headers = Message()
                headers['Location'] = location
                response = addinfourl(BytesIO(b'{}'), headers, request.full_url, code)
                response.msg = "fixture redirect"
                return response

        def factory(proxy, redirect):
            self.assertIsInstance(proxy, ProxyHandler)
            self.assertEqual(proxy.proxies, {})
            self.assertIsInstance(redirect, NoRedirect)
            return build_opener(proxy, redirect, RedirectingTLS())

        broker = AlpacaPaper(self.settings)
        for code in (301, 302, 303, 307, 308):
            for location in ("https://off-origin.invalid/steal", "/v2/positions"):
                with self.subTest(code=code, location=location), \
                        patch("paper_gateway.build_opener", side_effect=factory):
                    with self.assertRaises(HTTPError) as error:
                        broker.snapshot()
                    self.assertEqual(error.exception.code, code)
        self.assertEqual(sent, [PAPER_ORIGIN + "/v2/account"] * 10)
