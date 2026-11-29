"""Supervisor-owned display-only snapshots for readers without ledger access."""
import os
from pathlib import Path
import json

from dashboard.strategy_status import identity, read_projection, strategy_status
from operational import freshness, read_status, write_status
from paper_store import db, get, now

ROUTES = ("health", "metrics", "strategy", "strategies", "regime", "rules", "equity-curve",
          "mode", "hourly", "symbols", "trades", "lessons")
MAX_BYTES = 4 * 1024 * 1024


def publish(database, output, routing_output, revision, attempt):
    from dashboard.paper_view import read_view

    with db(database) as connection:
        routing = get(connection, "supervisor_routing")
    if routing:
        manifest = json.loads(routing)
        write_status(routing_output, {
            "format": 1, "revision": revision, "as_of": now(), "generation": manifest["generation"],
            "routes": {"global": manifest["global"], **manifest["scopes"]}, "validated": [],
        })
    else:
        Path(routing_output).unlink(missing_ok=True)
    views = {route: read_view(route, 200 if route in {"trades", "lessons"} else None, path=database)
             for route in ROUTES}
    views["equity-curve"] = views["equity-curve"][-1000:]
    chart = {symbol: read_view("price", symbol, path=database) for symbol in views["symbols"][:25]}
    write_status(output, {"format": 1, "revision": revision, "attempt": attempt,
                          "as_of": now(), "views": views, "price": chart})


def checked(path, age):
    from recovery_admission import CONTROL

    packet = read_projection(path, limit=MAX_BYTES)
    gate = read_status(CONTROL / "status.json")
    revision = os.getenv("PHOENIX_REVISION")
    if (not identity(revision, 40) or packet.get("revision") != revision
            or gate.get("state") != "ready" or not gate.get("attempt")
            or gate["attempt"] != packet.get("attempt") or packet.get("format") != 1
            or freshness(packet.get("as_of"), age) != "current"):
        raise ValueError("current display projection unavailable")
    return packet


def publish_research(database, output, revision, attempt, *, live=None):
    from research_status import report

    with db(database) as connection:
        view = report(connection, live)
    write_status(output, {"format": 1, "revision": revision, "attempt": attempt, "as_of": now(),
                          "report": view})


def read(path, route, arg=None):
    packet = checked(path, 45)
    if route == "price":
        return packet["price"].get(arg, [])
    value = packet["views"][route]
    if route in {"trades", "lessons"}:
        return value[:arg]
    if route == "health":
        telemetry = read_status(Path(os.environ["PHOENIX_STATUS_FILE"])) if "PHOENIX_STATUS_FILE" in os.environ else {}
        research_file = os.getenv("PHOENIX_RESEARCH_PROJECTION")
        # Research fields must all come from the same admitted research projection.
        research = {"research_liveness": "unknown", "research_health": "unknown",
                    "research_at": None, "learning_sequence": None, "learning_progress": {},
                    "research_scopes": {}, "consumer_status": {}, "outcome_receipts": None,
                    "tick_status": {"state": "unknown"}}
        if research_file:
            try:
                study = checked(research_file, 3900)
                research.update(study["report"], research_liveness="current")
            except (OSError, ValueError, TypeError, KeyError):
                pass
        return {**value, **research, **strategy_status(os.environ.get("PHOENIX_ROUTING_STATUS_FILE",
                    "/var/lib/phoenix/telemetry/routing/status.json"), packet["revision"]),
                "telemetry": telemetry, "telemetry_freshness": freshness(telemetry.get("at"), 90)}
    return value
