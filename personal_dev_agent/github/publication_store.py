"""Owner-scoped immutable plans and committed publication dispatch intents."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

from personal_dev_agent.worker.journal import DevelopmentJournal
from .publication_plan import PublicationError, canonical, digest


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise PublicationError("publication_invalid_id")
    return value


class PublicationStore:
    # Share the already tested local path/link and process-independent OS lock
    # primitives, with a separate database and lock namespace.
    _safe_path = DevelopmentJournal._safe_path
    run_lock = DevelopmentJournal.run_lock

    def __init__(self, settings, *, owner_id="local-owner"):
        if not isinstance(owner_id, str) or not 1 <= len(owner_id) <= 128:
            raise PublicationError("publication_invalid_owner")
        self.workspace = settings.workspace
        self.path = settings.state_path.with_name(settings.state_path.stem + ".publication.sqlite3")
        self.owner_id = owner_id
        self._safe_path(self.path.parent, create=True)
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise PublicationError("publication_unknown_schema")
                db.execute("CREATE TABLE metadata(store_id TEXT NOT NULL)")
                db.execute("INSERT INTO metadata VALUES(?)", (uuid.uuid4().hex,))
                db.execute("CREATE TABLE plans(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,request_id TEXT NOT NULL,"
                           "fingerprint TEXT NOT NULL,payload TEXT NOT NULL,digest TEXT NOT NULL,decision TEXT NOT NULL,"
                           "expires_at REAL NOT NULL,status TEXT NOT NULL,UNIQUE(owner_id,request_id))")
                db.execute("CREATE TABLE steps(plan_id TEXT NOT NULL REFERENCES plans(id),name TEXT NOT NULL,"
                           "state TEXT NOT NULL,intent TEXT NOT NULL,result TEXT,PRIMARY KEY(plan_id,name))")
                db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY,plan_id TEXT NOT NULL REFERENCES plans(id),"
                           "kind TEXT NOT NULL,created_at TEXT NOT NULL)")
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise PublicationError("publication_unknown_schema")
            store_id = identifier(db.execute("SELECT store_id FROM metadata").fetchone()[0])
        self.root = self.path.parent / "publication-locks" / store_id

    @contextmanager
    def _db(self):
        db = None
        try:
            for suffix in ("", "-journal", "-wal", "-shm"):
                path = Path(str(self.path) + suffix)
                self._safe_path(path)
                if path.exists() and path.stat().st_nlink != 1:
                    raise PublicationError("publication_linked_storage")
            db = sqlite3.connect(self.path, timeout=5)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except sqlite3.Error:
            if db is not None:
                db.rollback()
            raise PublicationError("publication_storage_unavailable") from None
        finally:
            if db is not None:
                db.close()

    def _row(self, db, plan_id):
        row = db.execute("SELECT * FROM plans WHERE id=? AND owner_id=?", (identifier(plan_id), self.owner_id)).fetchone()
        if row is None:
            raise PublicationError("publication_not_found")
        try:
            plan = json.loads(row["payload"])
        except (ValueError, TypeError):
            raise PublicationError("publication_plan_binding_invalid") from None
        if (digest(plan) != row["digest"] or plan.get("id") != plan_id
                or plan.get("owner_id") != self.owner_id or plan.get("version") != 1 or plan.get("policy_version") != 1):
            raise PublicationError("publication_plan_binding_invalid")
        return row, plan

    def _event(self, db, plan_id, kind):
        db.execute("INSERT INTO events(plan_id,kind,created_at) VALUES(?,?,?)",
                   (plan_id, kind, datetime.now(timezone.utc).isoformat()))

    def find(self, request_id, fingerprint):
        with self._db() as db:
            row = db.execute("SELECT id,fingerprint FROM plans WHERE owner_id=? AND request_id=?",
                             (self.owner_id, request_id)).fetchone()
            if row is None:
                return None
            if row["fingerprint"] != fingerprint:
                raise PublicationError("publication_request_changed")
            plan_id = row["id"]
        return self.get(plan_id)

    def put(self, request_id, fingerprint, plan):
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise PublicationError("publication_request_id_required")
        with self._db() as db:
            old = db.execute("SELECT id,fingerprint FROM plans WHERE owner_id=? AND request_id=?",
                             (self.owner_id, request_id)).fetchone()
            if old:
                if old["fingerprint"] != fingerprint:
                    raise PublicationError("publication_request_changed")
                plan_id = old["id"]
            else:
                plan_id = identifier(plan["id"])
                if plan["owner_id"] != self.owner_id:
                    raise PublicationError("publication_plan_binding_invalid")
                # The approval window starts when the fully prepared plan is stored.
                db.execute("INSERT INTO plans VALUES(?,?,?,?,?,?,?,?,?)",
                           (plan_id, self.owner_id, request_id, fingerprint, canonical(plan), digest(plan),
                            "pending", time.time() + 900, "prepared"))
                self._event(db, plan_id, "prepared")
        return self.get(plan_id)

    def get(self, plan_id):
        with self._db() as db:
            row, plan = self._row(db, plan_id)
            return {"plan": plan, "digest": row["digest"], "decision": row["decision"],
                    "expires_at": datetime.fromtimestamp(row["expires_at"], timezone.utc).isoformat(),
                    "status": row["status"], "mode": "offline_publication",
                    "live_publication_enabled": False,
                    "steps": [{**dict(v), "intent": json.loads(v["intent"]),
                               "result": None if v["result"] is None else json.loads(v["result"])}
                              for v in db.execute("SELECT name,state,intent,result FROM steps WHERE plan_id=? ORDER BY rowid", (plan_id,))],
                    "events": [dict(v) for v in db.execute("SELECT kind,created_at FROM events WHERE plan_id=? ORDER BY id", (plan_id,))]}

    def decide(self, plan_id, *, decision, plan_digest, version=1):
        if decision not in {"approved", "rejected", "revoked"}:
            raise PublicationError("publication_invalid_decision")
        with self._db() as db:
            row, _ = self._row(db, plan_id)
            allowed = {"pending", "approved"} if decision == "revoked" else {"pending"}
            if (version != 1 or type(version) is not int or plan_digest != row["digest"]
                    or row["decision"] not in allowed or row["expires_at"] <= time.time()
                    or row["status"] == "completed"):
                raise PublicationError("publication_current_exact_approval_required")
            db.execute("UPDATE plans SET decision=? WHERE id=?", (decision, plan_id))
            self._event(db, plan_id, decision)
        return self.get(plan_id)

    def _approved(self, row):
        if row["decision"] != "approved" or row["expires_at"] <= time.time():
            raise PublicationError("publication_current_exact_approval_required")

    def intent(self, plan_id, name, intent):
        with self._db() as db:
            row, _ = self._row(db, plan_id)
            self._approved(row)
            existing = db.execute("SELECT state,intent,result FROM steps WHERE plan_id=? AND name=?", (plan_id, name)).fetchone()
            encoded = canonical(intent)
            if existing:
                if existing["intent"] != encoded:
                    raise PublicationError("publication_step_payload_changed")
                return dict(existing), False
            db.execute("INSERT INTO steps VALUES(?,?,?, ?,NULL)", (plan_id, name, "uncertain", encoded))
            db.execute("UPDATE plans SET status='in_progress' WHERE id=?", (plan_id,))
            self._event(db, plan_id, "dispatch_intent:" + name)
            return {"state": "uncertain", "intent": encoded, "result": None}, True

    def finish_step(self, plan_id, name, result):
        with self._db() as db:
            self._row(db, plan_id)
            changed = db.execute("UPDATE steps SET state='completed',result=? WHERE plan_id=? AND name=?",
                                 (canonical(result), plan_id, name)).rowcount
            if changed != 1:
                raise PublicationError("publication_dispatch_intent_required")
            self._event(db, plan_id, "confirmed:" + name)

    def complete(self, plan_id):
        with self._db() as db:
            self._row(db, plan_id)
            pr = db.execute("SELECT state FROM steps WHERE plan_id=? AND name='pr'", (plan_id,)).fetchone()
            if pr is None or pr["state"] != "completed":
                raise PublicationError("publication_pr_not_confirmed")
            if db.execute("SELECT 1 FROM steps WHERE plan_id=? AND state!='completed'", (plan_id,)).fetchone():
                raise PublicationError("publication_uncertain_steps_remain")
            db.execute("UPDATE plans SET status='completed' WHERE id=?", (plan_id,))
            self._event(db, plan_id, "completed_offline")
