"""Owner-scoped exact review decisions and single-use infrastructure dispatch intents."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

from personal_dev_agent.worker.journal import DevelopmentJournal
from .plans import POLICY, PlanError, canonical, digest, safe


class PlanStore:
    _safe_path = DevelopmentJournal._safe_path
    run_lock = DevelopmentJournal.run_lock

    def __init__(self, settings, owner_id="local-owner"):
        if not isinstance(owner_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", owner_id):
            raise PlanError("infra_invalid_owner")
        self.owner_id, self.workspace = owner_id, settings.workspace
        self.path = settings.state_path.with_name(settings.state_path.stem + ".infrastructure.sqlite3")
        self._safe_path(self.path.parent, create=True)
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise PlanError("infra_unknown_schema")
                db.execute("CREATE TABLE metadata(id TEXT NOT NULL)")
                db.execute("INSERT INTO metadata VALUES(?)", (uuid.uuid4().hex,))
                db.execute("CREATE TABLE plans(id TEXT PRIMARY KEY,owner TEXT NOT NULL,request TEXT NOT NULL,"
                           "payload TEXT NOT NULL,digest TEXT NOT NULL,expires REAL NOT NULL,decision TEXT NOT NULL,"
                           "state TEXT NOT NULL,receipt TEXT,UNIQUE(owner,request))")
                db.execute("CREATE TABLE audit(id INTEGER PRIMARY KEY,plan_id TEXT NOT NULL,kind TEXT NOT NULL,stamp REAL NOT NULL)")
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise PlanError("infra_unknown_schema")
            store_id = db.execute("SELECT id FROM metadata").fetchone()[0]
            if not re.fullmatch(r"[a-f0-9]{32}", store_id):
                raise PlanError("infra_unknown_schema")
        self.root = self.path.parent / "infrastructure-locks" / store_id

    @contextmanager
    def _db(self):
        db = None
        try:
            for suffix in ("", "-wal", "-shm", "-journal"):
                path = Path(str(self.path) + suffix)
                self._safe_path(path)
                if path.exists() and path.stat().st_nlink != 1:
                    raise PlanError("infra_linked_storage")
            db = sqlite3.connect(self.path, timeout=5)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except sqlite3.Error:
            raise PlanError("infra_storage_unavailable") from None
        finally:
            if db is not None:
                db.close()

    def _event(self, db, plan_id, kind):
        db.execute("INSERT INTO audit(plan_id,kind,stamp) VALUES(?,?,?)", (plan_id, kind, time.time()))

    def _row(self, db, plan_id):
        if not isinstance(plan_id, str) or not re.fullmatch(r"[a-f0-9]{32}", plan_id):
            raise PlanError("infra_invalid_id")
        row = db.execute("SELECT * FROM plans WHERE id=? AND owner=?", (plan_id, self.owner_id)).fetchone()
        if row is None:
            raise PlanError("infra_not_found")
        try:
            payload = json.loads(row["payload"])
        except (ValueError, TypeError):
            raise PlanError("infra_plan_binding_invalid") from None
        if (digest(payload) != row["digest"] or payload.get("policy") != POLICY
                or payload.get("id") != plan_id or payload.get("owner") != self.owner_id
                or payload.get("request_id") != row["request"] or type(payload.get("version")) is not int
                or payload["version"] != 1):
            raise PlanError("infra_plan_binding_invalid")
        return dict(row), payload

    def put(self, request_id, plan):
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_id):
            raise PlanError("infra_invalid_request")
        safe(plan)
        with self._db() as db:
            old = db.execute("SELECT id FROM plans WHERE owner=? AND request=?", (self.owner_id, request_id)).fetchone()
            if old:
                _, existing = self._row(db, old["id"])
                comparable = {k: v for k, v in existing.items() if k not in {"id", "owner", "request_id", "version"}}
                if digest(comparable) != digest(plan):
                    raise PlanError("infra_request_changed")
                plan_id = old["id"]
            else:
                plan_id = uuid.uuid4().hex
                plan = {**plan, "id": plan_id, "owner": self.owner_id, "request_id": request_id, "version": 1}
                db.execute("INSERT INTO plans VALUES(?,?,?,?,?,?,'pending','prepared',NULL)",
                           (plan_id, self.owner_id, request_id, canonical(plan), digest(plan), time.time() + 900))
                self._event(db, plan_id, "prepared")
        return self.get(plan_id)

    def get(self, plan_id):
        with self._db() as db:
            row, plan = self._row(db, plan_id)
            try:
                receipt = None if row["receipt"] is None else json.loads(row["receipt"])
            except (ValueError, TypeError):
                raise PlanError("infra_invalid_receipt") from None
            return {"id": plan_id, "plan": plan, "digest": row["digest"], "decision": row["decision"],
                    "expires_at": row["expires"], "expired": time.time() >= row["expires"], "state": row["state"],
                    "receipt": receipt,
                    "events": [dict(item) for item in db.execute("SELECT kind,stamp FROM audit WHERE plan_id=? ORDER BY id", (plan_id,))]}

    def decide(self, plan_id, expected_digest, decision):
        if decision not in {"approved", "rejected", "revoked"}:
            raise PlanError("infra_invalid_decision")
        with self._db() as db:
            row, _ = self._row(db, plan_id)
            allowed = {"pending", "approved"} if decision == "revoked" else {"pending"}
            if (row["digest"] != expected_digest or row["decision"] not in allowed
                    or row["state"] == "completed" or (decision != "revoked" and time.time() >= row["expires"])):
                raise PlanError("infra_current_exact_approval_required")
            db.execute("UPDATE plans SET decision=? WHERE id=?", (decision, plan_id))
            self._event(db, plan_id, decision)
        return self.get(plan_id)

    def guard(self, plan_id, expected_digest, state="prepared"):
        row = self.get(plan_id)
        if (row["digest"] != expected_digest or row["decision"] != "approved" or row["expired"] or row["state"] != state):
            raise PlanError("infra_current_exact_approval_required")
        return row["plan"]

    def claim(self, plan_id, expected_digest):
        with self._db() as db:
            row, _ = self._row(db, plan_id)
            if (row["digest"] != expected_digest or row["decision"] != "approved"
                    or time.time() >= row["expires"] or row["state"] != "prepared"):
                raise PlanError("infra_current_exact_approval_required")
            db.execute("UPDATE plans SET state='uncertain' WHERE id=?", (plan_id,))
            self._event(db, plan_id, "dispatch_intent")

    def invalidate(self, plan_id, expected_digest):
        with self._db() as db:
            row, _ = self._row(db, plan_id)
            if row["digest"] != expected_digest or row["state"] != "prepared":
                raise PlanError("infra_current_exact_approval_required")
            db.execute("UPDATE plans SET decision='invalidated' WHERE id=?", (plan_id,))
            self._event(db, plan_id, "external_state_invalidated")

    def receipt(self, plan_id, value, *, complete=False):
        safe(value)
        with self._db() as db:
            row, _ = self._row(db, plan_id)
            if row["state"] != "uncertain":
                raise PlanError("infra_dispatch_intent_required")
            db.execute("UPDATE plans SET receipt=?,state=? WHERE id=?", (canonical(value), "completed" if complete else "uncertain", plan_id))
            self._event(db, plan_id, "completed" if complete else "acknowledged")
