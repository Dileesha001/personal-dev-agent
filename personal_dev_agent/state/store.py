"""Owner-scoped local SQLite records. No tools are dispatched by this module."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid

from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.state.approvals import ApprovalWorkflow
from personal_dev_agent.agent.reports import build_report, render_report


class StateError(ValueError):
    pass


class StateConflict(StateError):
    pass


_TERMINAL = {"completed", "cancelled", "timeout", "token_limit", "iteration_limit", "tool_limit",
             "tool_failures", "provider_error", "invalid_response", "incomplete", "approval_required",
             "interrupted"}
_SCHEMA = (
    "CREATE TABLE request_ids(owner_id TEXT NOT NULL, digest TEXT NOT NULL, created_at TEXT NOT NULL, "
    "PRIMARY KEY(owner_id,digest))",
    "CREATE TABLE conversations(id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, title TEXT NOT NULL, "
    "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE TABLE jobs(id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) "
    "ON DELETE CASCADE, owner_id TEXT NOT NULL, request_id TEXT, fingerprint TEXT NOT NULL, status TEXT NOT NULL, "
    "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, run_id TEXT, lease_until TEXT, snapshot_json TEXT, scope_json TEXT NOT NULL, "
    "UNIQUE(owner_id, request_id))",
    "CREATE UNIQUE INDEX one_active_job ON jobs(conversation_id) WHERE status IN ('queued','running')",
    "CREATE TABLE messages(job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, position INTEGER NOT NULL, "
    "payload_json TEXT NOT NULL, PRIMARY KEY(job_id, position))",
    "CREATE TABLE tool_attempts(job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, call_id TEXT NOT NULL, "
    "name TEXT NOT NULL, arguments_json TEXT NOT NULL, state TEXT NOT NULL, result_json TEXT, "
    "updated_at TEXT NOT NULL, PRIMARY KEY(job_id, call_id))",
    "CREATE TABLE plans(id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, "
    "version INTEGER NOT NULL, digest TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL, "
    "UNIQUE(job_id, version))",
    "CREATE TABLE approvals(id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, "
    "plan_id TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE, plan_version INTEGER NOT NULL, "
    "plan_digest TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL)",
)


def _now():
    return datetime.now(timezone.utc)


def _stamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise StateError("Invalid record identifier")
    return value


def _json(value):
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        if len(encoded) > 1_048_576:
            raise ValueError
        return encoded
    except (ValueError, TypeError, RecursionError):
        raise StateError("Invalid or oversized state record") from None


class StateStore(ApprovalWorkflow):
    def __init__(self, path, *, owner_id="local-owner", redactor=None):
        if not isinstance(owner_id, str) or not owner_id or len(owner_id) > 128:
            raise StateError("Invalid state owner")
        self.owner_id = owner_id
        self.path = Path(path)
        self.redactor = SecretRedactor() if redactor is None else redactor
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connection() as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                        raise StateError("State database has an unsupported schema")
                    for statement in _SCHEMA:
                        db.execute(statement)
                    db.execute("PRAGMA user_version=1")
                    version = 1
                if version == 1:
                    db.execute("CREATE TABLE approval_events(id INTEGER PRIMARY KEY, approval_id TEXT NOT NULL "
                               "REFERENCES approvals(id) ON DELETE CASCADE, decision TEXT NOT NULL, created_at TEXT NOT NULL)")
                    db.execute("PRAGMA user_version=2")
                elif version != 2:
                    raise StateError("State database has an unsupported schema")
        except OSError:
            raise StateError("Local state storage is unavailable") from None

    @contextmanager
    def _connection(self, *, write=True):
        db = None
        try:
            db = sqlite3.connect(self.path, timeout=5)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except sqlite3.Error:
            if db is not None:
                db.rollback()
            raise StateError("Local state operation failed") from None
        finally:
            if db is not None:
                db.close()

    def _job(self, db, job_id):
        row = db.execute("SELECT * FROM jobs WHERE id=? AND owner_id=?", (_id(job_id), self.owner_id)).fetchone()
        if row is None:
            raise StateError("Job not found")
        return row

    def create_job(self, message, *, scope, conversation_id=None, request_id=None):
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise StateError("Invalid job message")
        if request_id is not None and (not isinstance(request_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", request_id)):
            raise StateError("Invalid request identifier")
        fingerprint = hashlib.sha256(_json({"message": message, "scope": scope,
                                           "conversation_id": conversation_id}).encode()).hexdigest()
        cleaned = self.redactor.clean(message)
        now = _stamp(_now())
        with self._connection() as db:
            if request_id is not None:
                prior = db.execute("SELECT * FROM jobs WHERE owner_id=? AND request_id=?",
                                   (self.owner_id, request_id)).fetchone()
                if prior is not None:
                    if prior["fingerprint"] != fingerprint:
                        raise StateConflict("Request identifier was already used for different input")
                    return dict(prior), False
                digest = hashlib.sha256(request_id.encode()).hexdigest()
                if db.execute("SELECT digest FROM request_ids WHERE owner_id=? AND digest=?",
                              (self.owner_id, digest)).fetchone():
                    raise StateConflict("Request identifier cannot be reused after history deletion")
                db.execute("INSERT INTO request_ids VALUES(?,?,?)", (self.owner_id, digest, now))
            if conversation_id is None:
                conversation_id = uuid.uuid4().hex
                db.execute("INSERT INTO conversations VALUES(?,?,?,?,?)",
                           (conversation_id, self.owner_id, cleaned[:80], now, now))
            elif db.execute("SELECT id FROM conversations WHERE id=? AND owner_id=?",
                            (_id(conversation_id), self.owner_id)).fetchone() is None:
                raise StateError("Conversation not found")
            if db.execute("SELECT id FROM jobs WHERE conversation_id=? AND status IN ('queued','running')",
                          (conversation_id,)).fetchone():
                raise StateConflict("Conversation already has an active job")
            job_id = uuid.uuid4().hex
            initial = {"status": "queued", "messages": [{"role": "user", "content": cleaned,
                        "tool_calls": [], "call_id": None}], "scope": self.redactor.clean(scope)}
            db.execute("INSERT INTO jobs(id,conversation_id,owner_id,request_id,fingerprint,status,created_at,"
                       "updated_at,snapshot_json,scope_json) VALUES(?,?,?,?,?,'queued',?,?,?,?)",
                       (job_id, conversation_id, self.owner_id, request_id, fingerprint, now, now, _json(initial),
                        _json(self.redactor.clean(scope))))
            db.execute("INSERT INTO messages VALUES(?,?,?)", (job_id, 0, _json(initial["messages"][0])))
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conversation_id))
            return dict(self._job(db, job_id)), True

    def claim(self, job_id, *, lease_seconds):
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 1000:
            raise StateError("Invalid job lease")
        now = _now()
        run_id = uuid.uuid4().hex
        with self._connection() as db:
            row = self._job(db, job_id)
            if row["status"] != "queued":
                raise StateConflict("Job cannot be claimed or replayed")
            if row["created_at"] <= _stamp(now - timedelta(seconds=30)):
                raise StateConflict("Job claim window expired")
            db.execute("UPDATE jobs SET status='running',run_id=?,lease_until=?,updated_at=? WHERE id=?",
                       (run_id, _stamp(now + timedelta(seconds=lease_seconds)), _stamp(now), job_id))
        return run_id

    def find_request(self, request_id):
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", request_id):
            raise StateError("Invalid request identifier")
        with self._connection(write=False) as db:
            row = db.execute("SELECT id FROM jobs WHERE owner_id=? AND request_id=?",
                             (self.owner_id, request_id)).fetchone()
        return None if row is None else self.get_job(row["id"])

    def request_cancel(self, job_id):
        """Record cancellation intent; completion already committed wins the race."""
        now = _stamp(_now())
        with self._connection() as db:
            row = self._job(db, job_id)
            if row["status"] not in {"queued", "running"}:
                return False
            snapshot = json.loads(row["snapshot_json"])
            snapshot["cancellation_requested"] = True
            status = row["status"]
            if status == "queued":
                status = "cancelled"
                snapshot.update(status=status, error_code="cancelled")
            db.execute("UPDATE jobs SET status=?,snapshot_json=?,updated_at=? WHERE id=?",
                       (status, _json(snapshot), now, job_id))
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, row["conversation_id"]))
            return True

    def interrupt_queued(self, job_id):
        with self._connection() as db:
            row = self._job(db, job_id)
            if row["status"] == "queued":
                db.execute("UPDATE jobs SET status='interrupted',updated_at=? WHERE id=?", (_stamp(_now()), job_id))

    def checkpoint(self, job_id, run_id, snapshot, *, intent=None):
        cleaned = self.redactor.clean(snapshot)
        status = cleaned.get("status")
        if status not in _TERMINAL | {"running"}:
            raise StateError("Invalid job status")
        now = _stamp(_now())
        with self._connection() as db:
            row = self._job(db, job_id)
            if (row["status"] != "running" or row["run_id"] != run_id
                    or not isinstance(row["lease_until"], str) or row["lease_until"] <= now):
                raise StateConflict("Job lease is inactive or expired")
            if json.loads(row["snapshot_json"]).get("cancellation_requested"):
                cleaned["cancellation_requested"] = True
            encoded = _json(cleaned)
            db.execute("UPDATE jobs SET status=?,snapshot_json=?,updated_at=? WHERE id=?",
                       (status, encoded, now, job_id))
            db.execute("DELETE FROM messages WHERE job_id=?", (job_id,))
            for position, message in enumerate(cleaned.get("messages", [])):
                db.execute("INSERT INTO messages VALUES(?,?,?)", (job_id, position, _json(message)))
                for call in message.get("tool_calls", []):
                    db.execute("INSERT OR IGNORE INTO tool_attempts VALUES(?,?,?,?, 'proposed',NULL,?)",
                               (job_id, call["call_id"], call["name"], call["arguments_json"], now))
            if intent is not None:
                call = self.redactor.clean(intent)
                cursor = db.execute("UPDATE tool_attempts SET state='in_progress',updated_at=? "
                                    "WHERE job_id=? AND call_id=? AND state='proposed'",
                                    (now, job_id, call["call_id"]))
                if cursor.rowcount != 1:
                    raise StateConflict("Tool attempt cannot be dispatched or replayed")
            for event in cleaned.get("executions", []):
                call, result = event["call"], json.loads(event["result_json"])
                state = "succeeded" if event["executed"] and result["ok"] else "failed" if event["executed"] else "denied"
                db.execute("INSERT INTO tool_attempts VALUES(?,?,?,?,?,?,?) ON CONFLICT(job_id,call_id) "
                           "DO UPDATE SET state=excluded.state,result_json=excluded.result_json,updated_at=excluded.updated_at",
                           (job_id, call["call_id"], call["name"], call["arguments_json"], state, event["result_json"], now))
            if status != "running":
                db.execute("UPDATE tool_attempts SET state='uncertain',updated_at=? WHERE job_id=? AND state='in_progress'",
                           (now, job_id))
            if status == "approval_required":
                steps = [event["call"] for event in cleaned["executions"]
                         if json.loads(event["result_json"]).get("error") == "approval_required"]
                raw_steps = [event["call"] for event in snapshot["executions"]
                             if json.loads(event["result_json"]).get("error") == "approval_required"]
                reviewable = all(self.redactor.clean(call["name"]) == call["name"]
                                 and self.redactor.clean(call["call_id"]) == call["call_id"]
                                 and self.redactor.clean(json.loads(call["arguments_json"]))
                                 == json.loads(call["arguments_json"]) for call in raw_steps)
                self._pending_plan(db, row, steps, now, reviewable=reviewable)
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, row["conversation_id"]))

    def _pending_plan(self, db, job, steps, now, *, reviewable):
        plan_id, approval_id = uuid.uuid4().hex, uuid.uuid4().hex
        scope = json.loads(job["scope_json"])
        payload = {"job_id": job["id"], "owner_id": self.owner_id, "mode": scope.get("mode", "simulation"),
                   "policy_version": 1, "version": 1, "reviewable": reviewable,
                   "remaining_execution_seconds": max(0, scope["limits"]["job_timeout_seconds"]
                       - (datetime.fromisoformat(now) - datetime.fromisoformat(job["created_at"])).total_seconds()),
                   "scope": scope, "steps": steps}
        encoded = _json(payload)
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        db.execute("INSERT INTO plans VALUES(?,?,1,?,?,?)", (plan_id, job["id"], digest, encoded, now))
        expires = _stamp(datetime.fromisoformat(now) + timedelta(minutes=15))
        db.execute("INSERT INTO approvals VALUES(?,?,?,1,?,'pending',?,?)",
                   (approval_id, job["id"], plan_id, digest, now, expires))

    def interrupt(self, job_id, run_id):
        now = _stamp(_now())
        with self._connection() as db:
            row = self._job(db, job_id)
            if row["status"] == "running" and row["run_id"] == run_id:
                db.execute("UPDATE jobs SET status='interrupted',updated_at=? WHERE id=?", (now, job_id))
                db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, row["conversation_id"]))
                db.execute("UPDATE tool_attempts SET state='uncertain',updated_at=? WHERE job_id=? AND state='in_progress'",
                           (now, job_id))

    def recover_interrupted(self, *, now=None):
        current = _now() if now is None else now
        stamp = _stamp(current)
        queued_cutoff = _stamp(current - timedelta(seconds=30))
        with self._connection() as db:
            rows = db.execute("SELECT id FROM jobs WHERE owner_id=? AND ((status='running' AND lease_until<=?) "
                              "OR (status='queued' AND created_at<=?))",
                              (self.owner_id, stamp, queued_cutoff)).fetchall()
            for row in rows:
                db.execute("UPDATE jobs SET status='interrupted',updated_at=? WHERE id=?", (stamp, row["id"]))
                db.execute("UPDATE conversations SET updated_at=? WHERE id=(SELECT conversation_id FROM jobs WHERE id=?)",
                           (stamp, row["id"]))
                db.execute("UPDATE tool_attempts SET state='uncertain',updated_at=? WHERE job_id=? AND state='in_progress'",
                           (stamp, row["id"]))
            db.execute("UPDATE approvals SET status='expired' WHERE status IN ('pending','approved') AND expires_at<=? "
                       "AND job_id IN (SELECT id FROM jobs WHERE owner_id=?)", (stamp, self.owner_id))
            return len(rows)

    def get_job(self, job_id):
        with self._connection(write=False) as db:
            row = dict(self._job(db, job_id))
            row.pop("run_id")
            row.pop("fingerprint")
            row["scope"] = json.loads(row.pop("scope_json"))
            row["snapshot"] = json.loads(row.pop("snapshot_json"))
            row["snapshot"]["status"] = row["status"]
            for name, table in (("tools", "tool_attempts"), ("plans", "plans"), ("approvals", "approvals")):
                row[name] = [dict(item) for item in db.execute(f"SELECT * FROM {table} WHERE job_id=?", (job_id,))]
            self._attach_report(row)
            return row

    def _attach_report(self, row):
        """Derive from current journal/approval state, including recovered jobs."""
        report = build_report(row["snapshot"], tools=row["tools"], approvals=row["approvals"], job_id=row["id"])
        row["report"] = report
        snapshot = row["snapshot"]
        snapshot["report_json"] = _json(report)
        preserve_memory = (
            row["scope"].get("memory_enabled") is True
            and not row["tools"]
            and row["status"] == "completed"
        )
        if snapshot.get("answer") and not preserve_memory and (
                (row["scope"].get("tool_registry") != "local" and (row["tools"] or row["scope"].get("operations")))
                or row["scope"].get("adapter", "MockModel") not in {"MockModel", "OllamaModel"}
                or (row["scope"].get("tool_registry") == "local" and row["status"] != "completed")):
            original = snapshot["answer"]["text"]
            snapshot["answer"].update(text=render_report(report), completed=[])
            for message in reversed(snapshot.get("messages", [])):
                if message["role"] == "assistant" and message["content"] == original:
                    message["content"] = snapshot["answer"]["text"]
                    break

    def get_evidence(self, job_id, evidence_id):
        if not isinstance(evidence_id, str) or not re.fullmatch(r"[a-f0-9]{64}", evidence_id):
            raise StateError("Invalid evidence identifier")
        job = self.get_job(job_id)
        for item in job["report"]["evidence"]:
            if item["id"] == evidence_id:
                return item
        raise StateError("Evidence not found")

    def history(self, *, conversation_id=None):
        with self._connection(write=False) as db:
            if conversation_id is None:
                return [dict(row) for row in db.execute("SELECT * FROM conversations WHERE owner_id=? "
                                                       "ORDER BY updated_at DESC,id", (self.owner_id,))]
            row = db.execute("SELECT * FROM conversations WHERE id=? AND owner_id=?",
                             (_id(conversation_id), self.owner_id)).fetchone()
            if row is None:
                raise StateError("Conversation not found")
            result = dict(row)
            result["jobs"] = []
            for job in db.execute("SELECT id,status,created_at,snapshot_json,scope_json FROM jobs WHERE conversation_id=? "
                                  "ORDER BY created_at,id", (conversation_id,)):
                item = dict(job)
                item["snapshot"] = json.loads(item.pop("snapshot_json"))
                item["snapshot"]["status"] = item["status"]
                projection = {**item, "scope": json.loads(item.pop("scope_json"))}
                projection["tools"] = [dict(tool) for tool in db.execute("SELECT * FROM tool_attempts WHERE job_id=?", (item["id"],))]
                projection["approvals"] = [dict(a) for a in db.execute("SELECT * FROM approvals WHERE job_id=?", (item["id"],))]
                self._attach_report(projection)
                item["report"] = projection["report"]
                item["approvals"] = [{"id": a["id"], "status": a["status"]} for a in projection["approvals"]]
                result["jobs"].append(item)
            return result

    def delete_conversation(self, conversation_id):
        with self._connection() as db:
            row = db.execute("SELECT id FROM conversations WHERE id=? AND owner_id=?",
                             (_id(conversation_id), self.owner_id)).fetchone()
            if row is None:
                raise StateError("Conversation not found")
            if db.execute("SELECT id FROM jobs WHERE conversation_id=? AND status IN ('queued','running')",
                          (conversation_id,)).fetchone():
                raise StateConflict("Active jobs must finish or be interrupted before deletion")
            db.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))

    def purge_expired(self, *, days=30, now=None):
        if type(days) is not int or not 1 <= days <= 365:
            raise StateError("Invalid retention period")
        cutoff = _stamp((_now() if now is None else now) - timedelta(days=days))
        with self._connection() as db:
            cursor = db.execute("DELETE FROM conversations WHERE owner_id=? AND updated_at<? AND NOT EXISTS "
                                "(SELECT 1 FROM jobs WHERE conversation_id=conversations.id AND status IN ('queued','running'))",
                                (self.owner_id, cutoff))
            return cursor.rowcount
