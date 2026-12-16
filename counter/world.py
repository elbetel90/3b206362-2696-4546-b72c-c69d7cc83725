"""The sole boundary to the named Halden world operations."""

import json
import threading
import urllib.error
import urllib.parse
import urllib.request


class ToolError(Exception):
    def __init__(self, status, message="tool call failed"):
        super(ToolError, self).__init__(message)
        self.status = int(status)
        self.message = str(message)


class WorldError(Exception):
    pass


# Kept in sync with mold.json services.tools; extra or missing arguments fail
# before transport, so no accidental operation shape reaches the world.
OPERATIONS = {
    "ask_person": ("persona_id", "question"),
    "helpdesk_customer_returns": ("customer", "days"),
    "helpdesk_get_ticket": ("ticket_id",),
    "helpdesk_note": ("idempotency_key", "text", "ticket_id"),
    "helpdesk_reply": ("idempotency_key", "text", "ticket_id"),
    "helpdesk_set_status": ("idempotency_key", "status", "ticket_id"),
    "payments_credit": ("amount", "customer", "idempotency_key", "line_id", "order_id", "reason"),
    "payments_exchange": ("idempotency_key", "line_id", "order_id", "sku"),
    "payments_find_orders": ("query",),
    "payments_get_order": ("order_id",),
    "payments_label": ("free", "idempotency_key", "line_id", "order_id"),
    "payments_refund": ("amount", "idempotency_key", "line_id", "order_id", "reason"),
    "payments_replacement": ("idempotency_key", "line_id", "order_id"),
    "policy_list": (),
    "policy_read": ("page_id",),
    "teamchat_get_approval": ("approval_id",),
    "teamchat_post": ("channel", "idempotency_key", "text"),
    "teamchat_request_approval": ("amount", "channel", "idempotency_key", "reason", "subject"),
    "view": (),
}


def unwrap(value):
    """Unpack all supported world envelopes and raise on an outage.

    A call-record failure can still have outer ``ok: true``; its data.status is
    the authoritative signal and ``data.response`` is the operation result.
    """
    if isinstance(value, dict):
        if value.get("error") == "service_unavailable" and not value.get("data"):
            raise ToolError(503, "service_unavailable")
        if "ok" in value and value.get("ok") is False:
            error = value.get("error") or {}
            code = error.get("code", "tool_refused") if isinstance(error, dict) else error
            if code == "service_unavailable":
                raise ToolError(503, code)
            return {"refused": True, "error": code,
                    "message": error.get("message", "") if isinstance(error, dict) else ""}
        data = value.get("data")
        # Current call-record format: status/replayed/tool/response.
        if isinstance(data, dict) and "status" in data and "response" in data:
            response = data.get("response")
            if data.get("status") == "error":
                code = response.get("error", "tool_refused") if isinstance(response, dict) else "tool_refused"
                if code == "service_unavailable":
                    raise ToolError(503, code)
                return {"refused": True, "error": code}
            return response
        # Earlier world envelope: data directly contains operation result.
        if value.get("ok") is True and "data" in value:
            if isinstance(data, dict) and "response" in data:
                return data["response"]
            return data
        # Generic data envelope from adapters, but don't unwrap ordinary results.
        if "data" in value and set(value).issubset({"ok", "data", "error", "grade"}):
            return data
        if value.get("refused"):
            if value.get("error") == "service_unavailable":
                raise ToolError(503, "service_unavailable")
            return value
        if value.get("error") == "service_unavailable":
            raise ToolError(503, "service_unavailable")
    return value


_SESSION_LOCK = threading.Lock()
_SESSIONS = {}
_RPC_IDS = iter(range(1, 1000000000))


def mcp_transport(url, token, name, arguments):
    """Call an MCP tool over HTTP/SSE, initializing and reusing its session."""
    if name in OPERATIONS:
        _check_arguments(name, arguments)
    with _SESSION_LOCK:
        session = _SESSIONS.get((url, token))
    headers = {"Authorization": "Bearer " + str(token), "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    if session is None:
        request_id = next(_RPC_IDS)
        response = _post(url, {"jsonrpc": "2.0", "id": request_id, "method": "initialize",
                               "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "halden-returns", "version": "1"}}}, headers)
        session = response[1].get("Mcp-Session-Id") or response[1].get("mcp-session-id")
        if not session:
            raise WorldError("MCP initialize did not return a session id")
        headers["Mcp-Session-Id"] = session
        _post(url, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, headers,
              accept_empty=True)
        with _SESSION_LOCK:
            _SESSIONS[(url, token)] = session
    headers["Mcp-Session-Id"] = session
    request_id = next(_RPC_IDS)
    response = _post(url, {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                           "params": {"name": name, "arguments": dict(arguments)}}, headers)
    rpc = response[0]
    result = rpc.get("result", {})
    contents = result.get("content", []) if isinstance(result, dict) else []
    if contents and isinstance(contents[0], dict) and contents[0].get("text"):
        try:
            body = json.loads(contents[0]["text"])
        except (TypeError, ValueError):
            body = {"text": contents[0]["text"]}
    else:
        body = result
    if result.get("isError"):
        code = body.get("code", body.get("error", "tool_refused")) if isinstance(body, dict) else "tool_refused"
        if code == "service_unavailable":
            raise ToolError(503, code)
        return {"refused": True, "error": code,
                "message": body.get("message", "") if isinstance(body, dict) else ""}
    return unwrap(body)


def _post(url, payload, headers, accept_empty=False):
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read()
            if not raw and accept_empty:
                return {}, dict(response.headers)
            content_type = response.headers.get("Content-Type", "")
            if "text/event-stream" in content_type:
                text = raw.decode("utf-8", "replace")
                for line in text.splitlines():
                    if line.startswith("data:"):
                        return json.loads(line[5:].strip()), dict(response.headers)
                raise WorldError("MCP event stream contained no message")
            return json.loads(raw.decode("utf-8")), dict(response.headers)
    except urllib.error.HTTPError as exc:
        if exc.code == 503:
            raise ToolError(503, "service_unavailable")
        try:
            message = exc.read().decode("utf-8", "replace")
        except Exception:
            message = str(exc)
        raise ToolError(exc.code, message)
    except urllib.error.URLError as exc:
        raise ToolError(503, str(exc))


def _check_arguments(name, arguments):
    if not isinstance(arguments, dict):
        raise WorldError("arguments must be an object")
    required = set(OPERATIONS[name])
    actual = set(arguments)
    if actual != required:
        raise WorldError("%s requires exactly %s" % (name, ", ".join(OPERATIONS[name])))


class WorldClient(object):
    def __init__(self, mcp_url, token, transport=None):
        self.mcp_url = str(mcp_url or "")
        self.token = str(token or "")
        self.transport = transport or mcp_transport
        parsed = urllib.parse.urlsplit(self.mcp_url)
        self._origin = (parsed.scheme, parsed.hostname, parsed.port)

    def call(self, name, arguments):
        return self.call_at(self.mcp_url, name, arguments)

    def call_at(self, url, name, arguments):
        parsed = urllib.parse.urlsplit(str(url))
        origin = (parsed.scheme, parsed.hostname, parsed.port)
        if parsed.scheme != "https" or not parsed.hostname or origin != self._origin:
            raise WorldError("world calls must remain on the configured HTTPS host")
        if name not in OPERATIONS:
            raise WorldError("unknown world operation: %s" % name)
        _check_arguments(name, arguments)
        return unwrap(self.transport(url, self.token, name, arguments))
