"""Bounded Alpaca market-data GET transport and response decoding."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import cached_property
from hashlib import sha256
import http.client
import json
import os
import re
import signal
import ssl
import stat
import threading
import time
from urllib.parse import urlencode

import pandas as pd

HOST = "data.alpaca.markets"
ROUTES = {"bars": "/v2/stocks/bars", "quotes": "/v2/stocks/quotes/latest"}
FEEDS = frozenset(("iex", "sip"))
MAX_RESPONSE = 256 * 1024
MAX_PAGES = 3
PAGE_LIMIT = 200
REQUEST_SECONDS = 4
TOKEN = re.compile(r"[A-Za-z0-9_+=/-]{1,512}")
IDENTITY = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})")


class FeedError(Exception):
    def __init__(self, reason, wait=0):
        self.reason, self.wait = reason, wait
        super().__init__(reason)


@dataclass(frozen=True)
class DataKeys:
    key_id: str = field(repr=False)
    secret_key: str = field(repr=False)


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes = field(repr=False)
    request_id: str | None = None
    retry_after: str | None = None


@dataclass(frozen=True)
class Receipt:
    lane: str
    parameters: dict
    started_at: datetime
    acquired_at: datetime
    response: Response

    @cached_property
    def envelope(self):
        return {"origin": "https://" + HOST, "path": ROUTES[self.lane], "query": self.parameters,
                "requested_at": self.started_at.isoformat(), "acquired_at": self.acquired_at.isoformat(),
                "request_id": self.response.request_id, "status": self.response.status,
                "body_sha256": sha256(self.response.body).hexdigest()}

    @cached_property
    def identity(self):
        return sha256(encode(self.envelope)).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def strict(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate response field")
    return obj


def credentials(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077
                or not 0 < info.st_size <= 2048):
            raise ValueError("collector credential file must be private and owned by the collector")
        try:
            obj = json.loads(stream.read(2049), object_pairs_hook=strict)
            if (type(obj) is not dict or obj.keys() != {"key_id", "secret_key"}
                    or any(not isinstance(v, str) or not TOKEN.fullmatch(v) for v in obj.values())):
                raise ValueError
            return DataKeys(**obj)
        except (ValueError, UnicodeError):
            raise ValueError("invalid collector credential file") from None


class AlpacaHTTPS:
    """Only fixed HTTPS data requests. No redirects, proxy, broker host, or SDK."""
    def __init__(self, keys):
        self.keys = keys
        self.tls = ssl.create_default_context()

    def get(self, lane, parameters):
        path = ROUTES[lane]
        with _deadline():
            return self._get(path, parameters)

    def _get(self, path, parameters):
        deadline = time.monotonic() + REQUEST_SECONDS
        connection = http.client.HTTPSConnection(HOST, timeout=REQUEST_SECONDS, context=self.tls)
        try:
            connection.request("GET", path + "?" + urlencode(parameters), headers={
                "APCA-API-KEY-ID": self.keys.key_id, "APCA-API-SECRET-KEY": self.keys.secret_key,
                "Accept": "application/json", "Accept-Encoding": "identity",
            })
            with connection.getresponse() as reply:
                request_id = reply.getheader("X-Request-ID")
                request_id = request_id if request_id and IDENTITY.fullmatch(request_id) else None
                retry_after = reply.getheader("Retry-After")
                if reply.status != 200:
                    return Response(reply.status, b"", request_id, retry_after)
                if reply.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise FeedError("unsupported_content_encoding")
                if reply.length is not None and reply.length > MAX_RESPONSE:
                    raise FeedError("response_size_limit")
                body = bytearray()
                while True:
                    if time.monotonic() >= deadline:
                        raise FeedError("transport_deadline")
                    chunk = reply.read1(min(32768, MAX_RESPONSE + 1 - len(body)))
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE:
                        raise FeedError("response_size_limit")
                    if not chunk:
                        break
                if reply.length not in (0, None):
                    raise FeedError("truncated_response")
                return Response(reply.status, bytes(body), request_id)
        except (OSError, http.client.HTTPException):
            raise FeedError("transport_unavailable") from None
        finally:
            connection.close()


@contextmanager
def _deadline():
    # The dedicated Linux collector is single-threaded. Bound DNS, TLS and headers too.
    if threading.current_thread() is not threading.main_thread() or any(signal.getitimer(signal.ITIMER_REAL)):
        raise FeedError("transport_timer_unavailable")

    def expired(*_):
        raise FeedError("transport_deadline")

    old = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, REQUEST_SECONDS)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def utc_now():
    return datetime.now(timezone.utc)


def instant(value):
    if not isinstance(value, str) or not TIMESTAMP.fullmatch(value):
        raise ValueError("invalid provider event timestamp")
    return pd.Timestamp(value).tz_convert("UTC").as_unit("ns")


def number(value, *, positive=False, integral=False):
    if (type(value) not in (Decimal, int) or not 0 <= value <= 10**15 or positive and value == 0
            or isinstance(value, Decimal) and value.as_tuple().exponent < -12
            or integral and value != int(value)):
        raise ValueError("invalid provider number")
    return int(value) if integral else Decimal(value)


def price(value):
    result = format(number(value), "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def _bar(row, first, stop, acquired):
    event = instant(row["t"])
    if (not first <= event < stop or event != event.floor("min")
            or event + timedelta(minutes=1) > acquired):
        raise ValueError("bar outside completed request window")
    o, h, low, c = (number(row[k], positive=True) for k in ("o", "h", "l", "c"))
    if not low <= min(o, c) <= max(o, c) <= h:
        raise ValueError("invalid provider OHLCV")
    return event, dict(open=float(o), high=float(h), low=float(low), close=float(c), volume=number(row["v"], integral=True))


def _quote(row, acquired):
    event = instant(row["t"])
    if event > acquired:
        raise ValueError("provider event is later than its receipt")
    bid, ask = price(row["bp"]), price(row["ap"])
    bid_size, ask_size = (number(row[k], integral=True) for k in ("bs", "as"))
    codes = [row[k] for k in ("bx", "ax", "z")]
    conditions = row["c"]
    if (type(conditions) is not list or len(conditions) > 16
            or any(not isinstance(value, str) or len(value) > 8 for value in [*codes, *conditions])):
        raise ValueError("invalid quote conditions")
    return event, dict(bid=bid, ask=ask, bid_size=bid_size, ask_size=ask_size,
                       bid_exchange=codes[0], ask_exchange=codes[1], tape=codes[2], conditions=conditions)


def _constant(_):
    raise ValueError("nonfinite provider number")


def decode(receipt, symbols, *, first=None, stop=None):
    """Yield response-local row addresses for exact independent byte reproduction."""
    lane = receipt.lane
    try:
        packet = json.loads(receipt.response.body, object_pairs_hook=strict,
                            parse_float=Decimal, parse_constant=_constant)
        payload = packet[lane]
        # Alpaca reports a genuinely empty cohort with an empty map or null.
        if payload is None:
            payload = {}
        if type(payload) is not dict or not payload.keys() <= set(symbols):
            raise ValueError("unexpected provider symbols")
        facts = []
        for symbol, value in payload.items():
            if lane == "bars":
                if type(value) is not list or len(value) > PAGE_LIMIT:
                    raise ValueError("invalid provider page")
                for index, item in enumerate(value):
                    event, fields = _bar(item, first, stop, receipt.acquired_at)
                    facts.append((symbol, event, fields, [symbol, index]))
            else:
                event, fields = _quote(value, receipt.acquired_at)
                facts.append((symbol, event, fields, [symbol]))
        token = packet.get("next_page_token")
        if len(facts) > PAGE_LIMIT or (token is not None and (
                lane != "bars" or not isinstance(token, str) or not TOKEN.fullmatch(token))):
            raise ValueError("invalid provider pagination")
        return facts, token
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, OverflowError, RecursionError):
        raise FeedError("invalid_provider_payload") from None


class AlpacaData:
    def __init__(self, transport, feed, *, clock=utc_now):
        if feed not in FEEDS:
            raise ValueError("an explicitly approved iex or sip feed is required")
        self.transport, self.feed, self.clock = transport, feed, clock

    def fetch(self, lane, symbols, retain, *, first=None, stop=None):
        parameters = {"feed": self.feed, "symbols": ",".join(symbols)}
        if lane == "bars":
            parameters.update(timeframe="1Min", adjustment="raw", sort="asc", limit=PAGE_LIMIT,
                              start=first.isoformat(), end=(stop - timedelta(microseconds=1)).isoformat())
        pages, seen = [], set()
        for _ in range(MAX_PAGES):
            started = self.clock()
            response = self.transport.get(lane, parameters.copy())
            acquired = self.clock()
            if started.utcoffset() is None or acquired.utcoffset() is None or acquired < started:
                raise FeedError("acquisition_clock_invalid")
            if len(response.body) > MAX_RESPONSE:
                raise FeedError("response_size_limit")
            receipt = Receipt(lane, parameters.copy(), started.astimezone(timezone.utc),
                              acquired.astimezone(timezone.utc), response)
            retain(receipt)
            if response.status in (401, 403):
                raise FeedError("entitlement_denied")
            if response.status == 429:
                value = response.retry_after
                seconds = int(value) if value and re.fullmatch(r"[0-9]{1,6}", value) else 300
                raise FeedError("rate_limited", max(60, seconds))
            if response.status != 200:
                raise FeedError("upstream_unavailable" if response.status >= 500 else "unexpected_http_status")
            rows, token = decode(receipt, symbols, first=first, stop=stop)
            pages.extend((receipt, *row) for row in rows)
            if token is None:
                return pages, receipt
            if token in seen:
                raise FeedError("pagination_cycle")
            seen.add(token)
            parameters["page_token"] = token
        raise FeedError("pagination_limit")
