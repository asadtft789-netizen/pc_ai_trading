"""Paper capability assessment. Public status and optional supervisor GET checks."""
import argparse
import json
from decimal import DecimalException

from config import PAPER_EQUITIES, PAPER_ORIGIN, Settings


def dispatch_status():
    return {
        "transport": "observation_only",
        "dispatch": "blocked",
        "blockers": [
            "native_protection_absent_on_partial_entry",
            "native_sibling_cancellation_not_atomic",
            "account_specific_capped_fractional_profile_unverified",
        ],
    }


def observe_account(settings, symbols):
    """Inspect a dedicated account without returning broker IDs or financial data."""
    from paper_gateway import AlpacaPaper
    from paper_store import now

    config = settings.alpaca
    pins = dict(config.expected_asset_ids)
    if (config.base_url != PAPER_ORIGIN or not config.api_key or not config.api_secret
            or not config.expected_account_id.strip() or not symbols
            or len(set(symbols)) != len(symbols) or not set(symbols) <= PAPER_EQUITIES
            or any(not pins.get(symbol, "").strip() for symbol in symbols)
            or len({pins[symbol] for symbol in symbols}) != len(symbols)):
        raise ValueError("dedicated paper account, credential pair and instrument pins required")

    broker = AlpacaPaper(settings)
    _, _, _, positions, orders, blocked = broker.snapshot()
    instruments = {}
    for symbol in symbols:
        asset = broker.asset(symbol)
        if (not isinstance(asset, dict) or asset.get("id") != pins[symbol]
                or asset.get("symbol") != symbol or asset.get("class") != "us_equity"
                or not isinstance(asset.get("status"), str)
                or type(asset.get("tradable")) is not bool
                or type(asset.get("fractionable")) is not bool):
            raise ValueError("paper instrument identity or capability not established")
        instruments[symbol] = {
            "active": asset["status"] == "active",
            "tradable": asset["tradable"],
            "fractionable": asset["fractionable"],
        }
    return {
        "state": "observed",
        "observed_at": now(),
        "account_identity": "matched",
        "account_blocked": blocked,
        "open_positions": len(positions),
        "open_orders": len(orders),
        "instruments": instruments,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--observe-account", action="store_true",
                   help="GET only, using existing dedicated supervisor credentials and identity pins")
    p.add_argument("--symbols", nargs="+", choices=sorted(PAPER_EQUITIES), default=sorted(PAPER_EQUITIES))
    args = p.parse_args(argv)
    result = dispatch_status()
    result["account_observation"] = {"state": "not_requested"}
    if args.observe_account:
        from paper_order_policy import WriterBusy, writer_lock
        from role_state import private_state_path

        try:
            with writer_lock(private_state_path("preflight"), suffix=".supervise.lock"):
                result["account_observation"] = observe_account(Settings.load(), args.symbols)
        except (WriterBusy, OSError, ValueError, KeyError, TypeError, DecimalException):
            # Remote data and URLs can be sensitive. Report only a fixed category.
            result["account_observation"] = {"state": "refused_or_unavailable"}
            print(json.dumps(result, sort_keys=True))
            return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
