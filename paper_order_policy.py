"""Input contracts and fencing for the one-account paper supervisor."""
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from pathlib import Path

from config import PAPER_EQUITIES, PAPER_ORIGIN
from paper_store import stamp
from portfolio_events import Decision, MarketFrame, Quote, decision_ok, quote_ok


class OfflinePaperTransport:
    """Marker for in-process test brokers. Production transports never implement this type."""


class WriterBusy(RuntimeError):
    pass


class DispatchRefused(ValueError):
    """The transport refused locally before issuing any broker mutation."""


@contextmanager
def writer_lock(database_path, *, suffix=".writer.lock"):
    """Reconciliation and dispatch must agree on one serialized view of this ledger."""
    path = Path(database_path).resolve().with_suffix(suffix)
    with exclusive_file(path) as stream:
        yield stream


@contextmanager
def exclusive_file(path):
    """Hold the open OS handle for the entire critical section."""
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            if path.stat().st_size == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise WriterBusy("another supervisor owns the ledger") from exc
        else:
            import fcntl
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise WriterBusy("another supervisor owns the ledger") from exc
        yield stream
        # Closing this handle releases the OS lock, including after a process exit.


def instant(ts):
    return datetime.fromisoformat(stamp(ts))


def age(ts, at=None):
    return ((at or datetime.now(timezone.utc)) - instant(ts)).total_seconds()


def fresh(q, *, entry=True, at=None):
    """Validate a raw broker quote against the revision 3 market rules."""
    try:
        bid, ask, timestamp = q
        quote = Quote("equity", instant(timestamp), bid, ask)
        return quote_ok(quote, at or datetime.now(timezone.utc), entry)
    except (TypeError, AttributeError, ValueError, DecimalException, OverflowError):
        return False


@dataclass(frozen=True)
class EntryEvidence:
    """Facts required from a capability-verified gateway and completed minute aggregation."""
    account: str
    symbol: str
    interval_start: str
    interval_end: str
    session_open: str
    session_close: str
    published_at: str
    decided_at: str
    clock_offset_seconds: Decimal
    minimum_notional: Decimal
    regular_session: bool
    fractionable: bool
    protection_verified: bool
    feature_ready: bool

    def permits(self, account, symbol, row, raw_quote, at, *, entry):
        if self.account != account or not account or symbol != self.symbol:
            return False
        if self.feature_ready is not True or self.regular_session is not True:
            return False
        if entry and (self.fractionable is not True or self.protection_verified is not True):
            return False
        try:
            if (not self.clock_offset_seconds.is_finite() or abs(self.clock_offset_seconds) > 2
                    or (entry and (not self.minimum_notional.is_finite() or self.minimum_notional <= 0))):
                return False
            end = instant(self.interval_end)
            if end != instant(row['t']):
                return False
            frame = MarketFrame(at, instant(self.session_open), instant(self.session_close))
            if (frame.session_close - frame.session_open).total_seconds() > 23400:
                return False
            bid, ask, timestamp = raw_quote
            quote = Quote(symbol, instant(timestamp), bid, ask)
            decision = Decision(symbol, row['strategy'], instant(self.interval_start), end,
                                instant(self.published_at), instant(self.decided_at), row['target'],
                                Decimal(str(row['atr'])) if row['atr'] is not None else Decimal(0))
            return decision_ok(decision, frame, quote, entry)
        except (ValueError, TypeError, DecimalException, AttributeError, OverflowError):
            return False

@dataclass(frozen=True)
class OrderCapabilities:
    """Fresh broker observations for the exact account, asset and supported order profile."""

    origin: str
    account: str
    symbol: str
    asset_id: str
    asset_class: str
    asset_status: str
    observed_at: str
    tradable: bool
    fractionable: bool
    supports_day_fractional_limit_buy: bool
    supports_fractional_reduction: bool
    qty_increment: Decimal
    price_increment: Decimal

    def permits_cancel(self, config, account, symbol, *, at=None):
        """An identified owned order can be canceled even after trading is suspended."""
        try:
            return (config.is_paper and self.origin == PAPER_ORIGIN
                    and isinstance(account, str) and bool(account.strip())
                    and self.account == config.expected_account_id == account
                    and symbol in PAPER_EQUITIES and self.symbol == symbol
                    and isinstance(self.asset_id, str) and bool(self.asset_id.strip())
                    and (symbol, self.asset_id) in config.expected_asset_ids
                    and self.asset_class == "us_equity" and -2 <= age(self.observed_at, at) <= 10)
        except (ValueError, TypeError, OverflowError):
            return False

    def permits(self, config, account, symbol, side, qty, limit_price=None, *, at=None):
        if (not self.permits_cancel(config, account, symbol, at=at) or self.asset_status != "active"
                or self.tradable is not True or self.fractionable is not True):
            return False
        try:
            if not self._aligned(qty, self.qty_increment):
                return False
            if side == "sell":
                return self.supports_fractional_reduction is True
            return (side == "buy" and self.supports_day_fractional_limit_buy is True
                    and self._aligned(limit_price, self.price_increment))
        except (DecimalException, ValueError, TypeError, AttributeError, OverflowError):
            return False

    @staticmethod
    def _aligned(amount, increment):
        return (isinstance(amount, Decimal) and amount.is_finite() and amount > 0
                and isinstance(increment, Decimal) and increment.is_finite()
                and increment > 0 and amount % increment == 0)
