"""Role-owned display snapshots for readers without private ledger access."""
import json
import os
from pathlib import Path

from dashboard.strategy_status import identity, read_projection, strategy_status
from operational import freshness, read_status, write_status
from paper_store import db, get, now
from research_status import report as research_report

SUPERVISOR = ("health", "metrics", "equity-curve", "mode", "hourly", "trades")
RESEARCH = ("strategy", "strategies", "regime", "rules", "symbols", "lessons")
RESEARCH_HEALTH = ("research_liveness", "research", "learning_sequence", "learning_progress",
                   "research_scopes", "development_batches", "data_watermarks", "failures",
                   "research_health", "research_at", "research_format", "consumer_status",
                   "outcome_receipts", "tick_status", "learning_alerts")
MAX_BYTES = 4 * 1024 * 1024


def post(output, revision, attempt, **fields):
    packet = {"format": 1, "revision": revision, "attempt": attempt, "as_of": now(), **fields}
    if len(json.dumps(packet, allow_nan=False).encode()) >= MAX_BYTES:
        raise ValueError("display projection exceeds limit")
    write_status(output, packet)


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
    limits = {"trades": 200, "equity-curve": 1000}
    views = {route: read_view(route, limits.get(route), path=database) for route in SUPERVISOR}
    for key in RESEARCH_HEALTH:
        views["health"].pop(key, None)
    post(output, revision, attempt, views=views)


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
    from dashboard.paper_view import read_view

    limits = {"lessons": 200, "rules": 200, "symbols": 25}
    views = {route: read_view(route, limits.get(route), path=database) for route in RESEARCH}
    views["price"] = {symbol: read_view("price", symbol, path=database) for symbol in views["symbols"]}
    with db(database) as connection:
        views["lesson_hours"] = dict(connection.execute("""SELECT substr(created_at,1,13),count(*)
            FROM lessons GROUP BY 1 ORDER BY 1 DESC LIMIT 48"""))
    health = read_view("health", path=database)
    report = {key: health[key] for key in RESEARCH_HEALTH if key in health}
    with db(database) as connection:
        report.update(research_report(connection, live))
        report["research_heartbeat"] = get(connection, "research_heartbeat")
    post(output, revision, attempt, report=report, views=views)


def read(path, route, arg=None):
    research_file = os.getenv("PHOENIX_RESEARCH_PROJECTION")
    if route in RESEARCH or route == "price":
        if not research_file:
            raise ValueError("research display projection unavailable")
        value = checked(research_file, 3900)["views"][route]
        if route == "price":
            return value.get(arg, [])
        return value[:arg] if route == "lessons" else value

    packet = checked(path, 45)
    value = packet["views"][route]
    if route == "trades":
        return value[:arg]
    if route == "hourly":
        lessons = None
        if research_file:
            try:
                lessons = checked(research_file, 3900)["views"]["lesson_hours"]
            except (OSError, ValueError, TypeError, KeyError):
                pass
        by_hour = {row["h"]: row for row in value}
        hours = sorted(set(by_hour) | set(lessons or {}), reverse=True)[:48]
        return [{**by_hour.get(hour, {"h": hour}), "lessons": lessons.get(hour, 0) if lessons is not None else None}
                for hour in hours]
    if route == "health":
        telemetry_path = os.getenv("PHOENIX_STATUS_FILE")
        telemetry = read_status(telemetry_path) if telemetry_path else {}
        research = {"research_liveness": "unknown", "research_health": "unknown",
                    "research_at": None, "learning_sequence": None, "learning_progress": {},
                    "research_scopes": {}, "consumer_status": {}, "outcome_receipts": None,
                    "tick_status": {"state": "unknown"}, "learning_alerts": []}
        if research_file:
            try:
                report = checked(research_file, 3900)["report"]
                research.update({key: report[key] for key in RESEARCH_HEALTH if key in report})
                research["research_liveness"] = freshness(report.get("research_heartbeat"), 3900)
            except (OSError, ValueError, TypeError, KeyError):
                pass
        return {**value, **research, **strategy_status(os.environ.get("PHOENIX_ROUTING_STATUS_FILE",
                    "/var/lib/phoenix/telemetry/routing/status.json"), packet["revision"]),
                "telemetry": telemetry, "telemetry_freshness": freshness(telemetry.get("at"), 90)}
    return value
