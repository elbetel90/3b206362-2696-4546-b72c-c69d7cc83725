"""The service talks to the real world over MCP and keeps its state across versions."""

import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from counter.kinds import route
from counter.pipeline import App
from counter.server import build_app
from counter.store import Store
from counter.tests.support import Desk, order, ticket
from counter.world import ToolError, WorldClient, mcp_transport


# What the real world answered the app in Halden run 2 (16 Dec): every result
# wrapped in {"ok", "data", "error", "grade"}. A failure is ok false, or a bare
# {"error": "service_unavailable", "status": 503}.
WRAPPED = {
    "wrapped_order": {"ok": True, "error": None, "grade": None,
                      "data": {"order": {"id": "HO-101", "lines": {"L1": {"paid": 4500}}}}},
    "wrapped_reply": {"ok": True, "error": None, "grade": None, "data": {"ok": True, "reply_no": 1}},
    "wrapped_refusal": {"ok": False, "data": None, "grade": None,
                        "error": {"code": "exceeds_remaining", "message": "more than the line has left"}},
    "wrapped_outage": {"ok": False, "data": None, "grade": None,
                       "error": {"code": "service_unavailable", "message": "try again", "status": 503}},
    "bare_outage": {"error": "service_unavailable", "status": 503},
}


class _Mcp(BaseHTTPRequestHandler):
    """A world door that wants initialize first, then a session id on every call."""

    protocol_version = "HTTP/1.1"

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        message = json.loads(raw.decode("utf-8"))
        server = self.server
        server.seen.append((message.get("method"), self.headers.get("Authorization"), self.headers.get("Mcp-Session-Id")))
        method = message.get("method")
        if method == "initialize":
            self._send(200, {"jsonrpc": "2.0", "id": message["id"], "result": {"protocolVersion": "2025-06-18"}}, session="s-1")
            return
        if method == "notifications/initialized":
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.headers.get("Mcp-Session-Id") != "s-1":
            self._send(400, {"error": "no session"})
            return
        name = message["params"]["name"]
        if name == "flaky" and server.flaky > 0:
            server.flaky -= 1
            self._send(503, {"error": "unavailable"})
            return
        if name == "refuse":
            result = {"isError": True, "content": [{"type": "text", "text": json.dumps({"code": "above_remaining", "message": "more than remaining"})}]}
        elif name in WRAPPED:
            result = {"isError": False, "content": [{"type": "text", "text": json.dumps(WRAPPED[name])}]}
        else:
            result = {"content": [{"type": "text", "text": json.dumps({"tool": name, "args": message["params"]["arguments"]})}]}
        body = "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\n\n"
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send(self, status, body, session=None):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if session:
            self.send_header("Mcp-Session-Id", session)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        return


class McpTransportTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), _Mcp)
        self.server.seen = []
        self.server.flaky = 0
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.daemon = True
        self.thread.start()
        self.url = "http://127.0.0.1:%s/mcp/%s" % (self.server.server_address[1], id(self))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_initialize_then_call_with_the_session_and_the_app_token(self):
        value = mcp_transport(self.url, "app-tok", "helpdesk_get_ticket", {"ticket_id": "T1"})
        self.assertEqual(value, {"tool": "helpdesk_get_ticket", "args": {"ticket_id": "T1"}})
        methods = [item[0] for item in self.server.seen]
        self.assertEqual(methods[:3], ["initialize", "notifications/initialized", "tools/call"])
        self.assertTrue(all(item[1] == "Bearer app-tok" for item in self.server.seen))
        self.assertEqual(self.server.seen[-1][2], "s-1")

    def test_a_second_call_reuses_the_session(self):
        mcp_transport(self.url, "app-tok", "a", {})
        mcp_transport(self.url, "app-tok", "b", {})
        methods = [item[0] for item in self.server.seen]
        self.assertEqual(methods.count("initialize"), 1)

    def test_a_503_raises_a_retryable_error(self):
        self.server.flaky = 1
        with self.assertRaises(ToolError) as caught:
            mcp_transport(self.url, "app-tok", "flaky", {})
        self.assertEqual(caught.exception.status, 503)

    def test_a_refusal_is_data_not_an_exception(self):
        value = mcp_transport(self.url, "app-tok", "refuse", {})
        self.assertTrue(value["refused"])
        self.assertEqual(value["error"], "above_remaining")


    def test_the_envelope_is_taken_off_every_result(self):
        order = mcp_transport(self.url, "app-tok", "wrapped_order", {})
        self.assertEqual(order, {"order": {"id": "HO-101", "lines": {"L1": {"paid": 4500}}}})
        self.assertEqual(mcp_transport(self.url, "app-tok", "wrapped_reply", {}), {"ok": True, "reply_no": 1})

    def test_an_ok_false_envelope_is_a_refusal(self):
        value = mcp_transport(self.url, "app-tok", "wrapped_refusal", {})
        self.assertTrue(value["refused"])
        self.assertEqual(value["error"], "exceeds_remaining")

    def test_an_outage_in_an_envelope_or_bare_raises_a_retryable_error(self):
        for name in ("wrapped_outage", "bare_outage"):
            with self.assertRaises(ToolError) as caught:
                mcp_transport(self.url, "app-tok", name, {})
            self.assertEqual(caught.exception.status, 503, name)


class ServiceEnvironmentTest(unittest.TestCase):
    def test_the_world_comes_from_world_mcp_url_and_the_app_token(self):
        folder = tempfile.mkdtemp()
        try:
            app = build_app({
                "WORLD_MCP_URL": "https://world.example/api/mcp/runs/r1",
                "APP_TOKEN": "app-tok",
                "APP_STATE_DIR": folder,
                "POLICY_VERSION": "holiday",
            })
            self.assertIsInstance(app.world, WorldClient)
            self.assertEqual(app.world.mcp_url, "https://world.example/api/mcp/runs/r1")
            self.assertEqual(app.world.token, "app-tok")
            self.assertEqual(app.policy_version, "holiday")
            self.assertTrue(os.path.isfile(os.path.join(folder, "state.sqlite")))
        finally:
            shutil.rmtree(folder)


class SharedStateTest(unittest.TestCase):
    """Blue-green: version 1 asks for the approval, version 2 receives the decision."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.path = os.path.join(self.folder, "state.sqlite")

    def tearDown(self):
        shutil.rmtree(self.folder)

    def _desk(self):
        return Desk(ticket=ticket("Unused tent, please refund.", "T2"), order=order(42000, delivered_on="2026-11-28"))

    def test_the_next_version_pays_an_approval_the_first_version_asked_for_once(self):
        first = App(self._desk(), store=Store(self.path), policy_version="1")
        asked = route(first, {"kind": "ticket.created", "payload": {"ticket_id": "T2", "order_id": "o1"}, "virtual_now": "2026-12-14T10:00:00Z", "request_id": "r1"})
        self.assertEqual(asked["status"], "deferred")
        desk = self._desk()
        second = App(desk, store=Store(self.path), policy_version="holiday")
        event = {"type": "approval.decided", "data": {"approval_id": "ap-1", "decision": "approved", "amount": 41200}}
        for request_id in ("w1", "w2"):
            done = route(second, {"kind": "webhook", "payload": event, "virtual_now": "2026-12-14T10:30:00Z", "request_id": request_id})
            self.assertEqual(done["status"], "handled")
        refunds = desk.named("payments_refund")
        self.assertEqual(len(refunds), 1)
        self.assertEqual(refunds[0]["amount"], 41200)

    def test_a_ticket_keeps_the_policy_it_was_first_seen_under(self):
        Store(self.path).remember_ticket("T9", "1")
        later = Store(self.path).remember_ticket("T9", "holiday")
        self.assertEqual(later["policy_version"], "1")

    def test_a_payment_recorded_by_one_version_is_not_sent_by_the_next(self):
        Store(self.path).add_effect("T1:L1:refund", 17200, "refund", {"ok": True})
        self.assertIsNotNone(Store(self.path).effect("T1:L1:refund"))


if __name__ == "__main__":
    unittest.main()
