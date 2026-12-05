"""V2.2.3 bars-only capture in a new collector generation."""
import argparse
from datetime import date
import json
import math
import os
from pathlib import Path
import time

from collector_alpaca import AlpacaData, AlpacaHTTPS, credentials
from distributed_transfer import exclusive, require
from future_authority import Authority, ZERO
from market_data_collector import (BAR_CHUNK, BAR_DELAY, BAR_OVERLAP, CATCHUP_DAYS, Collector, FINAL_DELAY,
                                   NEW_YORK, _get, _put, _regular, _utc)
from research_admission import available_mib

ROOT = Path("/srv/phoenix-future-source")
JOURNAL = ROOT / "private/collector.sqlite"
IDENTITY = ROOT / "identity"
HEAD = "future_authority_head/v1"


def next_bar_slot(at):
    """Strict next absolute minute plus provider grace, independent of request latency."""
    return (math.floor((at - BAR_DELAY) / 60) + 1) * 60 + BAR_DELAY


class FutureCollector(Collector):
    def _next_poll(self, lane, acquired):
        return next_bar_slot(acquired) if lane == "bars" else super()._next_poll(lane, acquired)

    def approved_window(self, cursor, at, dates):
        today = at.astimezone(NEW_YORK).date()
        gap = None
        for value in dates:
            day = date.fromisoformat(value)
            if day > today:
                break
            if cursor and value < cursor["session"]:
                continue
            if (today - day).days > CATCHUP_DAYS:
                if not cursor or value != cursor["session"] or cursor["stage"] != "final" or cursor["next"] != _regular(day).cuts[-1]:
                    gap = {"state": "approved_catchup_window_exceeded", "skipped_through": value,
                           "recorded_at": at.isoformat()}
                continue
            session = _regular(day)
            require(session is not None, "signed date is outside XNYS")
            start, close = session.opened, session.cuts[-1]
            stage, next_minute = (cursor["stage"], cursor["next"]) if cursor and value == cursor["session"] else ("initial", start)
            if stage == "initial" and next_minute == close and at.timestamp() >= close + FINAL_DELAY:
                stage, next_minute = "final", start
            if stage == "final" and next_minute == close:
                continue
            upper = min(close, math.floor((at.timestamp() - BAR_DELAY) / 60) * 60)
            if upper <= next_minute:
                break
            first = max(start, next_minute - BAR_OVERLAP) if stage == "initial" else next_minute
            stop = min(upper, next_minute + BAR_CHUNK)
            return day, first, stop, dict(session=value, stage=stage, next=stop, gap=gap)
        return None

    def tick_future(self, c, fd, authority):
        view = authority.load()
        prior = _get(c, HEAD, [0, ZERO])
        view.require_prefix(prior)
        if view.generation:
            require(view.generation == self.generation, "collector generation differs from the signed boundary")
        if view.head != tuple(prior):
            view.calendar()
            with c:
                _put(c, HEAD, view.head)
        if not view.eligible():
            return self._status(c, fd, "awaiting_independent_development_approval")
        available = available_mib()
        if available is None or available < 256:
            return self._status(c, fd, "resource_admission_paused")
        self._space(c, fd)
        at = self.provider.clock()
        if at.timestamp() % 60 < BAR_DELAY:
            return self._status(c, fd, "awaiting_completed_minute")
        window = self.approved_window(_get(c, "bar_cursor"), at, view.eligible())
        if window is None:
            return self._status(c, fd, "awaiting_completed_approved_minute")
        day, first, stop, advance = window
        status = self._fetch(c, "bars", at, lambda rows, _: self._bars(c, day, rows, first, stop, advance),
                             first=_utc(first), stop=_utc(stop))
        return self._status(c, fd, "collecting_bars_only", bars=status, catchup_gap=_get(c, "catchup_gap"))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("init", "run"))
    p.add_argument("--pin")
    args = p.parse_args()
    config = Path("/etc/phoenix-future")
    with exclusive(ROOT / "private/.bootstrap.lock"):
        if args.command == "init":
            require(not JOURNAL.exists() and not JOURNAL.is_symlink() and not (IDENTITY / "collector-identity.json").exists(),
                    "fresh collector initialization requires vacant paths")
            pending = FutureCollector(JOURNAL, IDENTITY, AlpacaData(None, "iex"))
            with pending.open():
                print(json.dumps({"generation": pending.generation, "state": "vacant_capture"}))
            return
        require(JOURNAL.is_file() and (IDENTITY / "collector-identity.json").is_file(), "initialize the new dedicated generation first")
        authority = Authority(config / "authority", config / "review-signers", args.pin,
                              owner_signers=config / "owner-signers", owner_pin=os.getenv("AUTHORITY_OWNER_PIN"))
        boundary = authority.load()
        require(boundary.eligible(), "no signed future development session")
        boundary.calendar()
        transport = AlpacaHTTPS(credentials(ROOT / "private/alpaca-data.json"))
        worker = FutureCollector(JOURNAL, IDENTITY, AlpacaData(transport, "iex"))
        with worker.open() as (database, descriptor):
            while True:
                worker.tick_future(database, descriptor, authority)
                time.sleep(1)


if __name__ == "__main__":
    main()
