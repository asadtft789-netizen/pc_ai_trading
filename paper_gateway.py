"""Authenticated read access for reconciliation during engineering acceptance."""
import json
from types import SimpleNamespace
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from config import PAPER_EQUITIES, PAPER_ORIGIN
from paper_store import amt, stamp


class PaperObservationOnly(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


READ_ROUTES = {
    PAPER_ORIGIN: frozenset(("/v2/account", "/v2/positions", "/v2/orders",
                            "/v2/account/activities/FILL", "/v2/orders:by_client_order_id", "/v2/clock"))
    | frozenset(f"/v2/assets/{symbol}" for symbol in PAPER_EQUITIES),
    "https://data.alpaca.markets": frozenset(("/v2/stocks/quotes/latest",)),
}


class AlpacaPaper:
    # The account-specific fractional protection protocol has no acceptance evidence yet.
    # An environment variable or database entry must never enable this transport to trade.
    orders_enabled = False

    def __init__(self, settings):
        if not settings.alpaca.is_paper:
            raise ValueError("paper broker origin required")
        self.s = settings
        self.order_observations = []

    def _get(self, origin, path, params=None):
        if not self.s.alpaca.is_paper or path not in READ_ROUTES.get(origin, ()):
            raise ValueError("unrecognized paper gateway route")
        url = origin + path
        if params:
            url += "?" + urlencode(params)
        req = Request(url, method="GET", headers={
            "APCA-API-KEY-ID": self.s.alpaca.api_key,
            "APCA-API-SECRET-KEY": self.s.alpaca.api_secret,
        })
        # Ignore inherited proxy configuration. Never forward brokerage headers
        # to a redirected location.
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=10) as response:
            return json.load(response)

    def snapshot(self):
        a = self._get(PAPER_ORIGIN, "/v2/account")
        if (not isinstance(a, dict) or not isinstance(a.get("id"), str) or not a["id"].strip()
                or not isinstance(a.get("trading_blocked"), bool)
                or not isinstance(a.get("account_blocked"), bool)
                or not isinstance(a.get("status"), str) or not isinstance(a.get("currency"), str)):
            raise ValueError("incomplete account snapshot")
        if self.s.alpaca.expected_account_id and a["id"] != self.s.alpaca.expected_account_id:
            raise ValueError("unexpected paper account")
        holdings = self.holdings()
        orders = self.get_active_orders()
        self.order_observations = []
        for order in orders:
            symbol = str(getattr(order, "symbol", ""))
            side = getattr(order, "side", None)
            state = getattr(order, "status", None)
            self.order_observations.append({
                "symbol": symbol if symbol.isascii() and symbol.replace("/", "").replace(".", "").isalnum() else None,
                "side": side if side in ("buy", "sell") else None,
                "state": state if state in ("new", "accepted", "pending_new", "partially_filled",
                                           "pending_cancel", "pending_replace", "held", "accepted_for_bidding",
                                           "stopped", "suspended", "done_for_day", "calculated") else "unknown",
            })
        blocked = (a["status"] != "ACTIVE" or a["currency"] != "USD" or a.get("trade_suspended_by_user") is not False
                   or a["trading_blocked"] or a["account_blocked"])
        return (a["id"], amt(a["equity"], True), min(amt(a["buying_power"]), amt(a["cash"])),
                holdings, [o.client_order_id for o in orders], blocked)

    def holdings(self):
        positions = self._get(PAPER_ORIGIN, "/v2/positions")
        if (not isinstance(positions, list) or any(not isinstance(p, dict) or p.get("side") != "long"
                                                   for p in positions)):
            raise ValueError("unsupported or incomplete position")
        holdings = {p["symbol"]: amt(p["qty"], True) for p in positions}
        if len(holdings) != len(positions):
            raise ValueError("duplicate position in snapshot")
        return holdings

    def get_active_orders(self):
        orders = self._get(PAPER_ORIGIN, "/v2/orders", {"status": "open", "limit": 500})
        if not isinstance(orders, list) or len(orders) >= 500:
            raise ValueError("open order snapshot incomplete")
        ids = [o["client_order_id"] for o in orders]
        if any(not isinstance(cid, str) or not cid.strip() for cid in ids) or len(set(ids)) != len(ids):
            raise ValueError("invalid open order identities")
        return [SimpleNamespace(**o) for o in orders]

    def fills(self, since):
        options = {"after": since, "direction": "asc", "page_size": 100}
        seen = set()
        rows = []
        for _ in range(1000):
            page = self._get(PAPER_ORIGIN, "/v2/account/activities/FILL", options)
            if not isinstance(page, list) or len(page) > 100:
                raise ValueError("invalid activity page")
            rows.extend(page)
            if len(page) < 100:
                return rows
            token = page[-1]["id"]
            if not token or token in seen:
                raise ValueError("invalid activity cursor")
            seen.add(token)
            options["page_token"] = token
        raise ValueError("activity limit reached")

    def lookup(self, cid):
        order = self._get(PAPER_ORIGIN, "/v2/orders:by_client_order_id", {"client_order_id": cid})
        return SimpleNamespace(**order)

    def asset(self, symbol):
        if symbol not in PAPER_EQUITIES:
            raise ValueError("unrecognized paper instrument")
        return self._get(PAPER_ORIGIN, f"/v2/assets/{symbol}")

    def quote(self, symbol):
        if not (symbol.isascii() and symbol.isalpha() and symbol.isupper()):
            return None
        if self._get(PAPER_ORIGIN, "/v2/clock").get("is_open") is not True:
            return None
        data = self._get("https://data.alpaca.markets", "/v2/stocks/quotes/latest",
                         {"symbols": symbol, "feed": "iex"})
        q = data["quotes"][symbol]
        return amt(q["bp"], True), amt(q["ap"], True), stamp(q["t"])

    def submit(self, cid, symbol, side, qty):
        raise PaperObservationOnly("broker order transport awaits controlled acceptance")
