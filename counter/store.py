"""Small SQLite-backed idempotency and workflow store."""

import json
import os
import sqlite3
import threading


class Store(object):
    def __init__(self, path=None):
        self.path = path or ":memory:"
        if self.path != ":memory:":
            folder = os.path.dirname(os.path.abspath(self.path))
            if folder and not os.path.isdir(folder):
                os.makedirs(folder)
        self._lock = threading.RLock()
        self._approval_cache = {}
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self):
        with self._db:
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS tickets (
                    ticket_id TEXT PRIMARY KEY, policy_version TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS effects (
                    effect_key TEXT PRIMARY KEY, amount TEXT, action TEXT NOT NULL, result TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY, effect_key TEXT UNIQUE, ticket_id TEXT NOT NULL,
                    line_id TEXT NOT NULL, amount TEXT NOT NULL, kind TEXT NOT NULL,
                    policy_version TEXT NOT NULL, context TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                    event_id TEXT, decision_data TEXT
                );
                CREATE TABLE IF NOT EXISTS pending (
                    ticket_id TEXT NOT NULL, line_id TEXT NOT NULL, amount TEXT NOT NULL,
                    PRIMARY KEY(ticket_id, line_id)
                );
                CREATE TABLE IF NOT EXISTS seen_events (event_id TEXT PRIMARY KEY);
            """)

    @property
    def tickets(self):
        with self._lock:
            rows = self._db.execute("SELECT ticket_id, policy_version, data FROM tickets").fetchall()
            result = {}
            for row in rows:
                data = _loads(row["data"], {})
                data["policy_version"] = row["policy_version"]
                result[row["ticket_id"]] = data
            return result

    @property
    def effects(self):
        with self._lock:
            rows = self._db.execute("SELECT effect_key, amount, action, result FROM effects ORDER BY rowid").fetchall()
            return [{"key": row["effect_key"], "amount": row["amount"],
                     "action": row["action"], "result": _loads(row["result"], None)} for row in rows]

    def remember_ticket(self, ticket_id, policy_version="1", **data):
        with self._lock, self._db:
            row = self._db.execute("SELECT policy_version, data FROM tickets WHERE ticket_id=?", (ticket_id,)).fetchone()
            if row:
                value = _loads(row["data"], {})
                value["policy_version"] = row["policy_version"]
                return value
            value = dict(data)
            self._db.execute("INSERT INTO tickets(ticket_id, policy_version, data) VALUES(?,?,?)",
                             (ticket_id, str(policy_version), _dumps(value)))
            value["policy_version"] = str(policy_version)
            return value

    def ticket(self, ticket_id):
        return self.tickets.get(ticket_id)

    def update_ticket(self, ticket_id, **updates):
        with self._lock, self._db:
            row = self._db.execute("SELECT policy_version, data FROM tickets WHERE ticket_id=?", (ticket_id,)).fetchone()
            if row is None:
                current = {"policy_version": "1"}
                version = "1"
            else:
                current = _loads(row["data"], {})
                version = row["policy_version"]
            current.update(updates)
            current.pop("policy_version", None)
            self._db.execute("INSERT OR REPLACE INTO tickets(ticket_id, policy_version, data) VALUES(?,?,?)",
                             (ticket_id, version, _dumps(current)))
            current["policy_version"] = version
            return current

    def add_effect(self, key, amount, action, result):
        with self._lock, self._db:
            row = self._db.execute("SELECT effect_key, amount, action, result FROM effects WHERE effect_key=?", (key,)).fetchone()
            if row:
                return _effect_row(row)
            self._db.execute("INSERT INTO effects(effect_key, amount, action, result) VALUES(?,?,?,?)",
                             (str(key), None if amount is None else str(amount), str(action), _dumps(result)))
            return {"key": str(key), "amount": None if amount is None else str(amount),
                    "action": str(action), "result": result}

    def effect(self, key):
        with self._lock:
            row = self._db.execute("SELECT effect_key, amount, action, result FROM effects WHERE effect_key=?", (key,)).fetchone()
            return _effect_row(row) if row else None

    def set_pending_amount(self, ticket_id, line_id, amount):
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO pending(ticket_id,line_id,amount) VALUES(?,?,?)",
                             (str(ticket_id), str(line_id), str(amount)))

    def pending_amount(self, ticket_id, line_id):
        with self._lock:
            row = self._db.execute("SELECT amount FROM pending WHERE ticket_id=? AND line_id=?",
                                   (str(ticket_id), str(line_id))).fetchone()
            return row["amount"] if row else None

    def clear_pending(self, ticket_id, line_id):
        with self._lock, self._db:
            self._db.execute("DELETE FROM pending WHERE ticket_id=? AND line_id=?", (str(ticket_id), str(line_id)))

    def add_approval(self, approval_id, effect_key, ticket_id, line_id, amount, kind,
                     policy_version, context, state="pending"):
        if not approval_id:
            return None
        with self._lock, self._db:
            row = self._db.execute("SELECT * FROM approvals WHERE approval_id=?", (str(approval_id),)).fetchone()
            if row:
                return _approval_row(row)
            existing = self.approval_by_key(effect_key)
            if existing:
                return existing
            self._db.execute("INSERT INTO approvals(approval_id,effect_key,ticket_id,line_id,amount,kind,policy_version,context,state) VALUES(?,?,?,?,?,?,?,?,?)",
                             (str(approval_id), str(effect_key), str(ticket_id), str(line_id), str(amount),
                              str(kind), str(policy_version), _dumps(context), state))
            return self.approval_by_id(approval_id)

    def approval_by_id(self, approval_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM approvals WHERE approval_id=?", (str(approval_id),)).fetchone()
            if not row:
                return None
            fresh = _approval_row(row)
            cached = self._approval_cache.get(str(approval_id))
            if cached is not None:
                cached.clear()
                cached.update(fresh)
                return cached
            self._approval_cache[str(approval_id)] = fresh
            return fresh

    def approval_by_key(self, effect_key):
        with self._lock:
            row = self._db.execute("SELECT * FROM approvals WHERE effect_key=?", (str(effect_key),)).fetchone()
            return _approval_row(row) if row else None

    def approval_for_ticket(self, ticket_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM approvals WHERE ticket_id=? ORDER BY rowid DESC LIMIT 1", (str(ticket_id),)).fetchone()
            return _approval_row(row) if row else None

    def update_approval(self, approval_id, state, event_id=None, decision_data=None):
        with self._lock, self._db:
            row = self._db.execute("SELECT * FROM approvals WHERE approval_id=?", (str(approval_id),)).fetchone()
            if not row:
                return None
            current_state = row["state"]
            completing = state == "completed" and current_state in ("approved", "rejected")
            deciding = current_state == "pending" and state in ("approved", "rejected")
            if not (completing or deciding):
                return _approval_row(row)
            self._db.execute("UPDATE approvals SET state=?,event_id=COALESCE(event_id,?),decision_data=COALESCE(decision_data,?) WHERE approval_id=?",
                             (str(state), event_id, _dumps(decision_data) if decision_data is not None else None,
                              str(approval_id)))
            return self.approval_by_id(approval_id)

    def mark_event(self, event_id):
        if not event_id:
            return True
        with self._lock, self._db:
            cursor = self._db.execute("INSERT OR IGNORE INTO seen_events(event_id) VALUES(?)", (str(event_id),))
            return cursor.rowcount == 1


def _loads(value, default):
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dumps(value):
    return json.dumps(value, sort_keys=True, default=str)


def _effect_row(row):
    return {"key": row["effect_key"], "amount": row["amount"], "action": row["action"],
            "result": _loads(row["result"], None)}


def _approval_row(row):
    if not row:
        return None
    return {"approval_id": row["approval_id"], "idempotency_key": row["effect_key"],
            "ticket_id": row["ticket_id"], "line_id": row["line_id"], "amount": row["amount"],
            "kind": row["kind"], "policy_version": row["policy_version"],
            "context": _loads(row["context"], {}), "state": row["state"],
            "event_id": row["event_id"], "decision": _loads(row["decision_data"], None)}
