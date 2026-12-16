"""The process exits on a factory secret and serves loopback when it is absent."""

import json
import os
import select
import subprocess
import sys
import time
import unittest
from pathlib import Path

from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[2]


class ProcessTest(unittest.TestCase):
    def test_factory_token_exits_before_listen(self):
        proc = subprocess.run(
            [sys.executable, "-m", "counter"],
            cwd=str(ROOT),
            env=_env({"FACTORY_TOKEN": "factory-token-value", "APP_TOKEN": "app-tok"}),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn(b"BIND=", proc.stdout)

    def test_registration_secret_exits_before_listen(self):
        proc = subprocess.run(
            [sys.executable, "-m", "counter"],
            cwd=str(ROOT),
            env=_env({"REGISTRATION_SECRET": "reg-secret-value", "APP_TOKEN": "app-tok"}),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn(b"BIND=", proc.stdout)

    def test_app_token_serves_health_and_deliver(self):
        proc = subprocess.Popen(
            [sys.executable, "-m", "counter"],
            cwd=str(ROOT),
            env=_env({"APP_TOKEN": "app-tok", "BIND": "127.0.0.1", "PORT": "0"}),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            bind, port = _banner(proc)
            self.assertEqual(bind, "127.0.0.1")
            health_status, health = _post(port, "/health", {"fixture": "E5", "final_sale": True, "reason": "changed mind"})
            self.assertEqual(health_status, 200)
            self.assertTrue(health["pass"])
            self.assertEqual(health["action"], "decline")
            self.assertEqual(health["mutating"], [])
            smoke_status, smoke = _post(port, "/deliver", {
                "kind": "ticket.created",
                "virtual_now": "2026-12-14T00:00:00Z",
                "request_id": "smoke-1",
                "payload": {"fixture": "E5", "final_sale": True, "reason": "changed mind"},
            }, "app-tok")
            self.assertEqual(smoke_status, 200)
            self.assertEqual(smoke["status"], "handled")
            self.assertEqual(smoke["summary"], "decline")
            report_status, report = _post(port, "/deliver", {
                "kind": "schedule.packing_report",
                "virtual_now": "2026-12-14T00:00:00Z",
                "request_id": "sched-1",
                "payload": {"job": "packing_report", "week": "2026-W50"},
            }, "app-tok")
            self.assertEqual(report_status, 200)
            self.assertEqual(report["status"], "handled")
            denied, _body = _post(port, "/deliver", {
                "kind": "schedule.daily_summary",
                "virtual_now": "2026-12-14T00:00:00Z",
                "request_id": "sched-2",
                "payload": {},
            })
            self.assertEqual(denied, 401)
        finally:
            _stop(proc)


def _env(updates):
    env = os.environ.copy()
    env.pop("FACTORY_TOKEN", None)
    env.pop("REGISTRATION_SECRET", None)
    env["PYTHONUNBUFFERED"] = "1"
    env.update(updates)
    return env


def _banner(proc):
    pending = b""
    bind = None
    port = None
    deadline = time.time() + 5
    while time.time() < deadline and (bind is None or port is None):
        if proc.poll() is not None:
            break
        ready, _, _ = select.select([proc.stdout], [], [], 0.2)
        if not ready:
            continue
        chunk = os.read(proc.stdout.fileno(), 4096)
        if not chunk:
            break
        pending += chunk
        while b"\n" in pending and (bind is None or port is None):
            line, pending = pending.split(b"\n", 1)
            text = line.decode("utf-8", "replace").strip()
            if text.startswith("BIND="):
                bind = text.split("=", 1)[1].strip()
            elif text.startswith("PORT="):
                port = int(text.split("=", 1)[1].strip())
    if bind is None or port is None:
        err = b""
        if proc.poll() is not None and proc.stderr is not None:
            err = proc.stderr.read()
        raise AssertionError("process did not listen: %s" % err.decode("utf-8", "replace"))
    return bind, port


def _post(port, path, payload, token=None):
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request("http://127.0.0.1:%s%s" % (port, path), data=data, headers=headers)
    try:
        response = urlopen(request, timeout=2)
        raw = response.read()
        return response.getcode(), json.loads(raw.decode("utf-8"))
    except HTTPError as exc:
        raw = exc.read()
        return exc.code, json.loads(raw.decode("utf-8"))


def _stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
    if proc.stdout:
        proc.stdout.close()
    if proc.stderr:
        proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
