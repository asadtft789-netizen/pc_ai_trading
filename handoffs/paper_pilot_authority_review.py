"""Independent checks against the read-only paper pilot and its actual authority helpers."""
from contextlib import redirect_stdout
from dataclasses import replace
from decimal import Decimal as D, ROUND_FLOOR
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from config import PAPER_ORIGIN, Settings
from paper_gateway import AlpacaPaper, PaperObservationOnly
from paper_pilot import dispatch_status, main, observe_account
from portfolio_events import ExecutionPolicy, entry_quantity
from statistical_release import RELEASED_PROTOCOLS, released


class ObservationAuthority(unittest.TestCase):
    def test_valid_observation_and_order_refusal_share_no_write_transport(self):
        defaults = Settings.load()
        settings = replace(defaults, alpaca=replace(defaults.alpaca, expected_account_id="fixture-account",
                           expected_asset_ids=(("AAPL", "fixture-asset"),), api_key="test", api_secret="test"))
        observed_at_venue = {
            "/v2/account": dict(id="fixture-account", status="ACTIVE", currency="USD", equity="10",
                                buying_power="9", cash="9", trading_blocked=False,
                                account_blocked=False, trade_suspended_by_user=False),
            "/v2/positions": [{"symbol": "AAPL", "side": "long", "qty": "0.010"}],
            "/v2/orders?status=open&limit=500": [],
            "/v2/assets/AAPL": dict(id="fixture-asset", symbol="AAPL", status="active", tradable=True,
                                   fractionable=True, **{"class": "us_equity"}),
        }
        requests = []

        def wire(request, timeout):
            self.assertEqual(request.get_method(), "GET")
            self.assertTrue(request.full_url.startswith(PAPER_ORIGIN + "/"))
            route = request.full_url[len(PAPER_ORIGIN):]
            requests.append(route)
            return BytesIO(json.dumps(observed_at_venue[route]).encode())

        with patch("paper_gateway.build_opener", return_value=SimpleNamespace(open=wire)):
            observed = observe_account(settings, ["AAPL"])
            self.assertEqual(observed["open_positions"], 1)
            self.assertTrue(observed["instruments"]["AAPL"]["fractionable"])
            self.assertFalse(AlpacaPaper(settings).orders_enabled)
            with self.assertRaises(PaperObservationOnly):
                AlpacaPaper(settings).submit("fixture-order", "AAPL", "buy", D("0.010"))
        self.assertEqual(requests, list(observed_at_venue))
        self.assertEqual(dispatch_status()["dispatch"], "blocked")
        self.assertEqual(RELEASED_PROTOCOLS, frozenset())
        self.assertFalse(released({"protocol": "development-paper-fixture"}))

    def test_foreign_broker_account_is_refused_before_instrument_or_order_reads(self):
        defaults = Settings.load()
        settings = replace(defaults, alpaca=replace(defaults.alpaca, expected_account_id="expected-fixture",
                           expected_asset_ids=(("AAPL", "fixture-asset"),), api_key="test", api_secret="test"))
        requests = []

        def wire(request, timeout):
            self.assertEqual(request.get_method(), "GET")
            requests.append(request.full_url)
            return BytesIO(json.dumps({"id": "foreign-fixture"}).encode())

        with patch("paper_gateway.build_opener", return_value=SimpleNamespace(open=wire)):
            with self.assertRaises(ValueError):
                observe_account(settings, ["AAPL"])
        self.assertEqual(requests, [PAPER_ORIGIN + "/v2/account"])

    def test_actual_cli_rejects_shared_research_and_supervisor_state(self):
        with TemporaryDirectory() as tmp:
            state = str(Path(tmp) / "operational.sqlite")
            with patch.dict("os.environ", {"PHOENIX_RESEARCH_DB": state, "PHOENIX_SUPERVISOR_DB": state}), \
                    patch("paper_gateway.build_opener") as opener, redirect_stdout(StringIO()) as output:
                self.assertEqual(main(["--observe-account"]), 1)
        opener.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["account_observation"]["state"], "refused_or_unavailable")

    def test_no_fractional_tick_can_reach_minimum_without_exceeding_cap(self):
        policy = ExecutionPolicy()
        ask = D("123.45")
        max_grid_qty = (D(1) / ask / policy.quantity_step).to_integral_value(rounding=ROUND_FLOOR)
        max_grid_qty *= policy.quantity_step
        self.assertLess(ask * max_grid_qty, D(1))
        self.assertGreater(ask * (max_grid_qty + policy.quantity_step), D(1))
        self.assertEqual(entry_quantity(policy, D(10), D(10), D("123.44"), ask, D(2)), D(0))


if __name__ == "__main__":
    unittest.main()
