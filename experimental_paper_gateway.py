"""Explicit paper write transport. The normal AlpacaPaper adapter stays GET-only."""
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
import json
import re
from subprocess import SubprocessError
from types import SimpleNamespace
from urllib.request import ProxyHandler, Request, build_opener

from config import PAPER_EQUITIES, PAPER_ORIGIN
from experimental_paper_authority import regular_window
from market_data_collector import NEW_YORK
from paper_gateway import AlpacaPaper, NoRedirect
from paper_order_policy import DispatchRefused
from paper_store import amt, stamp


class ExperimentalPaperGateway(AlpacaPaper):
    def __init__(self, settings, authorize, quote_provider, *, clock=None):
        config = settings.alpaca
        if (config.base_url != PAPER_ORIGIN or not config.expected_account_id
                or not config.api_key or not config.api_secret or not callable(authorize)):
            raise ValueError("experimental writer requires a dedicated paper account")
        super().__init__(settings)
        self._authorize = authorize
        self._quote_provider = quote_provider
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _get(self, origin, path, params=None):
        if self.s.alpaca.base_url != PAPER_ORIGIN or origin != PAPER_ORIGIN:
            raise ValueError("experimental supervisor credentials stay at the paper origin")
        data = super()._get(origin, path, params)
        if path == "/v2/positions":
            pins = dict(self.s.alpaca.expected_asset_ids)
            if not isinstance(data, list) or any(not pins.get(p["symbol"])
                    or p["asset_id"] != pins[p["symbol"]] for p in data):
                raise ValueError("unidentified paper position")
        return data

    def quote(self, symbol):
        return self._quote_provider(symbol)

    def lookup(self, cid):
        order = super().lookup(cid)
        self.verify_supported_order(order)
        return order

    @staticmethod
    def verify_supported_order(order):
        if (getattr(order, "order_class", None) not in ("", "simple")
                or order.type != ("limit" if order.side == "buy" else "market")
                or order.time_in_force != "day" or order.extended_hours is not False
                or getattr(order, "replaced_by", None) is not None
                or getattr(order, "replaces", None) is not None):
            raise ValueError("unexpected paper order profile")

    def _account_and_clock(self, *, cancel):
        config = self.s.alpaca
        account = self._get(PAPER_ORIGIN, "/v2/account")
        if account["id"] != config.expected_account_id:
            raise ValueError("experimental paper account mismatch")
        if cancel:
            # Cancellation removes entry authority even during suspension.
            return
        if (account["status"] != "ACTIVE" or account["currency"] != "USD"
                or any(account.get(k) is not False for k in (
                    "account_blocked", "trading_blocked", "trade_suspended_by_user"))):
            raise ValueError("paper account restricted")
        broker_clock = self._get(PAPER_ORIGIN, "/v2/clock")
        now = self._clock()
        broker_at = datetime.fromisoformat(stamp(broker_clock["timestamp"]))
        opened, close = regular_window(now.astimezone(NEW_YORK).date().isoformat())
        if (broker_clock["is_open"] is not True or abs((now - broker_at).total_seconds()) > 2
                or not opened <= min(now, broker_at) <= max(now, broker_at) < close):
            raise ValueError("regular paper market clock unavailable")
        return account

    def _write(self, method, suffix, payload, identity):
        config = self.s.alpaca
        try:
            if (config.base_url != PAPER_ORIGIN
                    or not ((method == "POST" and suffix == "" and payload is not None)
                            or (method == "DELETE" and re.fullmatch(r"[a-zA-Z0-9-]{1,64}", identity)
                                and suffix == "/" + identity and payload is None))):
                raise ValueError("invalid paper write route")
            account = self._account_and_clock(cancel=method == "DELETE")
            holdings = self.holdings()
            orders = self.get_active_orders()
            # Recheck after all network reads, immediately before constructing a write.
            self._authorize(method, identity, payload, holdings, orders, account)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, DecimalException, SubprocessError) as exc:
            raise DispatchRefused("experimental paper write refused before transport") from exc
        request = Request(PAPER_ORIGIN + "/v2/orders" + suffix, method=method,
                          data=None if payload is None else json.dumps(payload, allow_nan=False).encode(),
                          headers={"APCA-API-KEY-ID": config.api_key, "APCA-API-SECRET-KEY": config.api_secret,
                                   "Content-Type": "application/json", "Accept": "application/json"})
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=4) as response:
            if method == "DELETE":
                if response.status != 204:
                    raise ValueError("unexpected paper cancel acknowledgement")
                return
            raw = response.read(65537)
            if not 0 < len(raw) <= 65536:
                raise ValueError("paper acknowledgement outside size bound")
            order = SimpleNamespace(**json.loads(raw))
            self.verify_supported_order(order)
            return order

    def submit_order(self, cid, symbol, side, quantity, limit_price=None):
        if (not re.fullmatch(r"ev-[0-9a-f]{40}", cid) or symbol not in PAPER_EQUITIES
                or side not in ("buy", "sell") or amt(quantity, True) % Decimal(".000000001")):
            raise ValueError("invalid experimental order")
        body = {"client_order_id": cid, "symbol": symbol, "side": side, "qty": format(quantity, "f"),
                "time_in_force": "day", "order_class": "simple", "extended_hours": False,
                "type": "limit" if side == "buy" else "market"}
        if side == "buy":
            limit = amt(limit_price, True)
            if amt(quantity, True) * limit > 1:
                raise ValueError("order exceeds dollar cap")
            body["limit_price"] = format(limit, "f")
        elif limit_price is not None:
            raise ValueError("unexpected limit for regular-session reduction")
        return self._write("POST", "", body, cid)

    def cancel(self, broker_id):
        if not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", broker_id):
            raise ValueError("invalid confirmed order identity")
        self._write("DELETE", "/" + broker_id, None, broker_id)
