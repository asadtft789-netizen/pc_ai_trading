"""Exercise two-phase identity and precision gates with disposable broker observations."""
import os
import unittest
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from unittest.mock import patch

import test_hourly
from config import PAPER_ORIGIN
from paper_gateway import AlpacaPaper
from paper_order_policy import instant
from paper_store import db, get, now


class OrderIdentity(unittest.TestCase):
    def setUp(self):
        fixture = test_hourly.Hourly()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.bar = fixture.seed_decision()
        self.e, self.b, self.path = fixture.e, fixture.b, fixture.p
        self.settings = fixture.s
        enabled = patch.dict(os.environ, {"PAPER_ENTRIES_ENABLED": "YES"})
        enabled.start()
        self.addCleanup(enabled.stop)

    def enter(self):
        return self.e._open_position("AAPL", ".01", "s", "2", self.bar)

    def test_instrument_profile_and_exact_increments(self):
        original = self.b.order_capabilities("AAPL")
        for mutation in (
            {"account": "other"}, {"asset_id": "unreleased"}, {"symbol": "MSFT"},
            {"origin": "https://api.alpaca.markets"}, {"asset_class": "crypto"},
            {"asset_status": "inactive"}, {"tradable": 1}, {"fractionable": False},
            {"supports_day_fractional_limit_buy": False}, {"qty_increment": D(".03")},
            {"price_increment": D(".03")}, {"qty_increment": D(0)}, {"price_increment": D("NaN")},
            {"observed_at": (instant(now()) - timedelta(seconds=11)).isoformat()},
            {"observed_at": (instant(now()) + timedelta(seconds=4)).isoformat()},
        ):
            with self.subTest(mutation=mutation), patch.object(
                    self.b, "order_capabilities", return_value=replace(original, **mutation)):
                self.assertIsNone(self.enter())
        self.assertFalse(self.b.submits)
        with db(self.path) as c:
            self.assertEqual(c.execute("select count(*) from intents").fetchone()[0], 0)
        self.assertIsNotNone(self.enter())

    def test_capability_revoke_between_reserve_and_dispatch(self):
        caps = self.b.order_capabilities("AAPL")
        with patch.object(self.b, "order_capabilities",
                          side_effect=[caps, replace(caps, asset_id="reassigned")]):
            self.assertIsNone(self.enter())
        with db(self.path) as c:
            self.assertEqual(c.execute("select state from intents").fetchone()[0], "rejected_locally")
        self.assertFalse(self.b.submits)

    def test_wrong_first_snapshot_cannot_bind_ledger(self):
        _, equity, bp, positions, orders, blocked = self.b.snapshot()
        with patch.object(self.b, "snapshot", return_value=("other", equity, bp, positions, orders, blocked)):
            self.assertFalse(self.e.reconcile_trades()[1])
        with db(self.path) as c:
            self.assertFalse(get(c, "account"))
        self.assertTrue(self.e.reconcile_trades()[1])

    def test_missing_pin_and_reduction_capability(self):
        caps = self.b.order_capabilities("AAPL")
        arguments = ("acct", "AAPL", "sell", D(".01"))
        self.assertTrue(caps.permits(self.settings.alpaca, *arguments))
        for settings in (replace(self.settings.alpaca, expected_account_id=""),
                         replace(self.settings.alpaca, expected_asset_ids=())):
            self.assertFalse(caps.permits(settings, *arguments))
        self.assertFalse(replace(caps, supports_fractional_reduction=False).permits(
            self.settings.alpaca, *arguments))
        halted = replace(caps, asset_status="inactive", tradable=False)
        self.assertTrue(halted.permits_cancel(self.settings.alpaca, "acct", "AAPL"))
        self.assertFalse(halted.permits_cancel(self.settings.alpaca, "other", "AAPL"))

    def test_real_gateway_authenticates_only_known_read_routes(self):
        gateway = AlpacaPaper(self.settings)
        with patch("paper_gateway.build_opener") as opener:
            for origin, path in (
                (PAPER_ORIGIN, ".invalid/v2/account"), (PAPER_ORIGIN, "@other.invalid/v2/account"),
                (PAPER_ORIGIN, "//other.invalid"), (PAPER_ORIGIN, "/v2/account#fragment"),
                (PAPER_ORIGIN, "/v2/other"), ("https://data.alpaca.markets", "/v2/account"),
            ):
                with self.subTest(origin=origin, path=path), self.assertRaises(ValueError):
                    gateway._get(origin, path)
            opener.assert_not_called()

    def test_observation_rejects_short_and_suspended_accounts(self):
        gateway = AlpacaPaper(self.settings)
        account = {"id": "acct", "status": "ACTIVE", "currency": "USD", "trading_blocked": False,
                   "account_blocked": False, "trade_suspended_by_user": False,
                   "equity": "100", "buying_power": "200", "cash": "100"}
        for delta in ({"status": "INACTIVE"}, {"currency": "EUR"}, {"trade_suspended_by_user": True}):
            with patch.object(gateway, "_get", side_effect=[{**account, **delta}, [], []]):
                self.assertTrue(gateway.snapshot()[-1])
        optional_missing = account.copy()
        del optional_missing["trade_suspended_by_user"]
        with patch.object(gateway, "_get", side_effect=[optional_missing, [], []]):
            self.assertTrue(gateway.snapshot()[-1])
        with patch.object(gateway, "_get", side_effect=[account, [{"side": "short", "qty": "1", "symbol": "AAPL"}], []]):
            with self.assertRaises(ValueError):
                gateway.snapshot()
