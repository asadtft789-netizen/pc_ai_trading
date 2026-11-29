"""Serve one local, read-only research projection without opening SQLite."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime, timezone
import os
from pathlib import Path
import re

from portable_session import checked_json, encoded, private_dir

HTML = Path(__file__).with_name("portable_dashboard.html")


def serve(root, port):
    private_dir(root)
    names = {"localhost", "127.0.0.1"}
    codespace = os.getenv("CODESPACE_NAME", "")
    domain = os.getenv("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "")

    class View(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *args):
            pass

        def send_bytes(self, status, mime, body):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                             "style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") not in names:
                self.send_error(400)
            elif self.path == "/":
                self.send_bytes(200, "text/html; charset=utf-8", HTML.read_bytes())
            elif self.path == "/dashboard.js":
                self.send_bytes(200, "text/javascript; charset=utf-8", HTML.with_suffix(".js").read_bytes())
            elif self.path == "/status.json":
                try:
                    status = checked_json(root / "status.json")
                    if status.get("format") != "phoenix-portable-research-view/v1" or status.get("origin") != "synthetic":
                        raise ValueError("not a synthetic research view")
                    try:
                        admission = checked_json(root / "admission.json")
                        if admission.get("format") == 1 and admission.get("session") == status.get("session"):
                            age = (datetime.now(timezone.utc) - datetime.fromisoformat(admission["at"])).total_seconds()
                            state = admission["state"]
                            if state == "running" and not -2 <= age < 600:
                                state = "observation_stale"
                            status["admission"] = {"state": state, "reason": admission.get("reason"), "at": admission["at"]}
                    except (OSError, KeyError, AttributeError, ValueError, TypeError):
                        pass
                except (OSError, AttributeError, ValueError):
                    self.send_bytes(503, "application/json", b'{"state":"waiting_for_projection"}')
                else:
                    self.send_bytes(200, "application/json", encoded(status))
            else:
                self.send_error(404)

    with HTTPServer(("127.0.0.1", port), View) as server:
        port = server.server_port
        names.update((f"localhost:{port}", f"127.0.0.1:{port}"))
        if re.fullmatch(r"[a-z0-9-]+", codespace) and re.fullmatch(r"[a-z0-9.-]+", domain):
            names.add(f"{codespace}-{port}.{domain}")
        print(f"Portable research dashboard: http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
