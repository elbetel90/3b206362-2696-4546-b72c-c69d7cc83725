"""Minimal HTTP service exposing authenticated delivery and health endpoints."""

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from returns.decide import decide
from returns.extract import extract
from returns.render import render

from .env import load
from .kinds import route
from .pipeline import App
from .store import Store
from .world import WorldClient


def build_app(environ=None):
    config = load(environ)
    state_path = os.path.join(config.state_dir, "state.sqlite")
    store = Store(state_path)
    world = WorldClient(config.world_mcp_url, config.app_token)
    app = App(world, store=store, policy_version=config.policy_version)
    app.app_token = config.app_token
    return app


def fixture_result(fixture):
    """Deterministic local smoke fixture; never invokes payment operations."""
    fixture = fixture if isinstance(fixture, dict) else {}
    reason = str(fixture.get("reason") or fixture.get("text") or "")
    facts = extract(reason)
    facts.update({
        "identified": True,
        "price_paid": fixture.get("price_paid", "20.00"),
        "delivered_on": fixture.get("delivered_on", "2026-12-01"),
        "virtual_now": fixture.get("virtual_now", "2026-12-14"),
        "final_sale": bool(fixture.get("final_sale", False)),
        "unused": facts.get("unused", False),
        "original_condition": True,
        "shipping": fixture.get("shipping", "0.00"),
    })
    decision = decide(facts, fixture.get("policy_version", "1"))
    return {"pass": decision.kind == fixture.get("expected", decision.kind),
            "action": decision.kind, "mutating": [], "reply": render(decision)}


class Handler(BaseHTTPRequestHandler):
    server_version = "HaldenReturns/1"

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"error": "invalid JSON"})
            return
        if self.path == "/health":
            self._send(200, fixture_result(body))
            return
        if self.path != "/deliver":
            self._send(404, {"error": "not found"})
            return
        token = getattr(self.server.app, "app_token", "")
        if not token or self.headers.get("Authorization") != "Bearer " + token:
            self._send(401, {"error": "unauthorized"})
            return
        payload = body.get("payload") if isinstance(body, dict) else None
        if isinstance(payload, dict) and payload.get("fixture"):
            result = fixture_result(payload)
            result.update({"status": "handled", "summary": result.get("action", "fixture")})
            self._send(200, result)
            return
        try:
            self._send(200, route(self.server.app, body))
        except Exception:
            self._send(500, {"status": "rejected", "summary": "delivery failed"})

    def _send(self, status, body):
        raw = json.dumps(body, separators=(",", ":"), default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt, *args):
        return


def serve(app, bind="127.0.0.1", port=8080):
    server = HTTPServer((bind, int(port)), Handler)
    server.app = app
    return server
