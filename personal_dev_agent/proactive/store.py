"""SQLite store for JARVIS proactive scheduled jobs, runs, notification settings, and history."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import uuid

from personal_dev_agent.state.redaction import SecretRedactor


VALID_JOB_KINDS = frozenset({"reminder", "timer", "briefing", "system_monitor", "github_digest", "custom"})
VALID_SCHEDULE_TYPES = frozenset({"once", "interval", "daily"})
VALID_CATEGORIES = frozenset({"general", "reminder", "timer", "briefing", "system_alert", "github_digest", "custom"})
_HHMM_RE = re.compile(r"^([0-9]{2}):([0-9]{2})$", re.ASCII)


class ProactivePolicyError(ValueError):
    """Raised on invalid proactive schedule, setting, or storage path."""


def parse_hhmm(value: str) -> tuple[int, int]:
    """Parse strict 24-hour HH:MM string."""
    if not isinstance(value, str):
        raise ProactivePolicyError("Time must be HH:MM")
    match = _HHMM_RE.fullmatch(value.strip())
    if match is None:
        raise ProactivePolicyError("Time must be HH:MM")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ProactivePolicyError("Time hour/minute out of range")
    return hour, minute


def normalize_utc_iso(value: datetime | str) -> str:
    """Convert an ISO string or datetime to canonical UTC ISO-8601 string."""
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.strip())
        except ValueError:
            raise ProactivePolicyError("Invalid ISO timestamp") from None
    elif isinstance(value, datetime):
        dt = value
    else:
        raise ProactivePolicyError("Expected datetime or ISO timestamp")
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _now_utc_iso(now: datetime | None = None) -> str:
    dt = datetime.now(timezone.utc) if now is None else now
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


class ProactiveStore:
    """Owner-isolated SQLite persistence for proactive jobs and notification policy."""

    def __init__(
        self,
        db_path: Path,
        *,
        workspace: Path,
        owner_id: str = "local-owner",
        redactor: SecretRedactor | None = None,
        data_dir: Path | None = None,
    ):
        try:
            root = Path(workspace).resolve(strict=True)
            if data_dir is not None:
                storage_root = Path(data_dir).resolve()
                if storage_root.is_file():
                    raise ValueError
            else:
                storage_root = root
            resolved = Path(db_path)
            if not resolved.is_absolute():
                resolved = (storage_root / resolved).resolve()
            else:
                resolved = resolved.resolve()
            if (not resolved.is_relative_to(storage_root) or resolved.is_dir()
                    or resolved.suffix not in {".sqlite3", ".sqlite", ".db"}):
                raise ValueError
        except (OSError, ValueError, RuntimeError):
            raise ProactivePolicyError("Proactive DB path must resolve inside workspace") from None
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ProactivePolicyError("owner_id must be non-empty")
        self.path = resolved
        self.owner_id = owner_id.strip()
        self.redactor = SecretRedactor() if redactor is None else redactor
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise ProactivePolicyError("Unsupported existing proactive database schema")
                db.execute(
                    "CREATE TABLE scheduled_jobs("
                    "id TEXT PRIMARY KEY,"
                    "owner_id TEXT NOT NULL,"
                    "name TEXT NOT NULL,"
                    "kind TEXT NOT NULL,"
                    "schedule_type TEXT NOT NULL,"
                    "interval_seconds INTEGER,"
                    "daily_time TEXT,"
                    "next_run_at TEXT NOT NULL,"
                    "last_run_at TEXT,"
                    "last_status TEXT,"
                    "last_message TEXT,"
                    "payload_json TEXT NOT NULL,"
                    "enabled INTEGER NOT NULL DEFAULT 1,"
                    "run_count INTEGER NOT NULL DEFAULT 0,"
                    "created_at TEXT NOT NULL,"
                    "updated_at TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE INDEX idx_scheduled_jobs_due ON scheduled_jobs(owner_id, enabled, next_run_at)"
                )
                db.execute(
                    "CREATE TABLE job_runs("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    "job_id TEXT NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,"
                    "owner_id TEXT NOT NULL,"
                    "ran_at TEXT NOT NULL,"
                    "status TEXT NOT NULL,"
                    "summary TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE TABLE notification_settings("
                    "owner_id TEXT PRIMARY KEY,"
                    "notifications_enabled INTEGER NOT NULL DEFAULT 1,"
                    "toast_enabled INTEGER NOT NULL DEFAULT 1,"
                    "quiet_hours_enabled INTEGER NOT NULL DEFAULT 0,"
                    "quiet_start TEXT NOT NULL DEFAULT '22:00',"
                    "quiet_end TEXT NOT NULL DEFAULT '07:00',"
                    "allow_critical_during_quiet INTEGER NOT NULL DEFAULT 1,"
                    "muted_categories_json TEXT NOT NULL DEFAULT '[]',"
                    "updated_at TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE TABLE notification_history("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    "owner_id TEXT NOT NULL,"
                    "category TEXT NOT NULL,"
                    "priority TEXT NOT NULL,"
                    "title TEXT NOT NULL,"
                    "body TEXT NOT NULL,"
                    "delivered INTEGER NOT NULL,"
                    "channel TEXT NOT NULL,"
                    "reason TEXT NOT NULL DEFAULT '',"
                    "created_at TEXT NOT NULL)"
                )
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise ProactivePolicyError("Unsupported proactive database version")

    @contextmanager
    def _connection(self, *, write: bool = True):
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
            raise ProactivePolicyError("Proactive database error") from None
        finally:
            if db is not None:
                db.close()

    def _row_to_job(self, row: sqlite3.Row) -> dict:
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        item["payload"] = json.loads(item.pop("payload_json"))
        return item

    def add_job(
        self,
        name: str,
        kind: str,
        schedule_type: str,
        next_run_at: datetime | str,
        *,
        interval_seconds: int | None = None,
        daily_time: str | None = None,
        payload: dict | None = None,
        enabled: bool = True,
        now: datetime | None = None,
    ) -> dict:
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise ProactivePolicyError("Job name must be 1-120 characters")
        if kind not in VALID_JOB_KINDS:
            raise ProactivePolicyError(f"Unsupported job kind: {kind}")
        if schedule_type not in VALID_SCHEDULE_TYPES:
            raise ProactivePolicyError(f"Unsupported schedule_type: {schedule_type}")
        if schedule_type == "interval":
            if type(interval_seconds) is not int or not 1 <= interval_seconds <= 86_400:
                raise ProactivePolicyError("interval_seconds must be an integer between 1 and 86400")
        else:
            interval_seconds = None
        if schedule_type == "daily":
            parse_hhmm(daily_time or "")
            daily_time = daily_time.strip()
        else:
            daily_time = None
        next_iso = normalize_utc_iso(next_run_at)
        cleaned_name = self.redactor.clean(name.strip())
        cleaned_payload = self.redactor.clean({} if payload is None else payload)
        if not isinstance(cleaned_payload, dict):
            raise ProactivePolicyError("Job payload must be a JSON object")
        payload_json = json.dumps(cleaned_payload, ensure_ascii=True, allow_nan=False)
        job_id = uuid.uuid4().hex
        now_iso = _now_utc_iso(now)
        with self._connection() as db:
            db.execute(
                "INSERT INTO scheduled_jobs("
                "id,owner_id,name,kind,schedule_type,interval_seconds,daily_time,next_run_at,"
                "last_run_at,last_status,last_message,payload_json,enabled,run_count,created_at,updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,NULL,NULL,NULL,?,?,0,?,?)",
                (
                    job_id, self.owner_id, cleaned_name, kind, schedule_type,
                    interval_seconds, daily_time, next_iso, payload_json,
                    1 if enabled else 0, now_iso, now_iso,
                ),
            )
            row = db.execute(
                "SELECT * FROM scheduled_jobs WHERE id=? AND owner_id=?",
                (job_id, self.owner_id),
            ).fetchone()
        return self._row_to_job(row)

    def get_job(self, job_id: str) -> dict | None:
        with self._connection(write=False) as db:
            row = db.execute(
                "SELECT * FROM scheduled_jobs WHERE id=? AND owner_id=?",
                (job_id, self.owner_id),
            ).fetchone()
        return None if row is None else self._row_to_job(row)

    def list_jobs(self, *, include_disabled: bool = False, kind: str | None = None, limit: int = 100) -> list[dict]:
        clauses = ["owner_id=?"]
        params: list = [self.owner_id]
        if not include_disabled:
            clauses.append("enabled=1")
        if kind is not None:
            clauses.append("kind=?")
            params.append(kind)
        params.append(max(1, min(500, int(limit))))
        sql = f"SELECT * FROM scheduled_jobs WHERE {' AND '.join(clauses)} ORDER BY next_run_at ASC, id ASC LIMIT ?"
        with self._connection(write=False) as db:
            rows = db.execute(sql, tuple(params)).fetchall()
        return [self._row_to_job(row) for row in rows]

    def set_job_enabled(self, job_id: str, enabled: bool, *, now: datetime | None = None) -> bool:
        now_iso = _now_utc_iso(now)
        with self._connection() as db:
            cur = db.execute(
                "UPDATE scheduled_jobs SET enabled=?, updated_at=? WHERE id=? AND owner_id=?",
                (1 if enabled else 0, now_iso, job_id, self.owner_id),
            )
            return cur.rowcount == 1

    def delete_job(self, job_id: str) -> bool:
        with self._connection() as db:
            cur = db.execute(
                "DELETE FROM scheduled_jobs WHERE id=? AND owner_id=?",
                (job_id, self.owner_id),
            )
            return cur.rowcount == 1

    def due_jobs(self, *, now: datetime | None = None) -> list[dict]:
        now_iso = _now_utc_iso(now)
        with self._connection(write=False) as db:
            rows = db.execute(
                "SELECT * FROM scheduled_jobs WHERE owner_id=? AND enabled=1 AND next_run_at<=? "
                "ORDER BY next_run_at ASC, id ASC",
                (self.owner_id, now_iso),
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def record_job_run(
        self,
        job_id: str,
        status: str,
        summary: str,
        *,
        now: datetime | None = None,
        next_run_at: datetime | str | None = None,
        disable: bool = False,
    ) -> dict:
        ran_at = _now_utc_iso(now)
        clean_summary = self.redactor.clean(str(summary))[:500]
        clean_status = str(status)[:40]
        next_iso = normalize_utc_iso(next_run_at) if next_run_at is not None else ran_at
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM scheduled_jobs WHERE id=? AND owner_id=?",
                (job_id, self.owner_id),
            ).fetchone()
            if row is None:
                raise ProactivePolicyError("Scheduled job not found")
            new_enabled = 0 if disable else row["enabled"]
            db.execute(
                "UPDATE scheduled_jobs SET last_run_at=?, last_status=?, last_message=?, "
                "next_run_at=?, enabled=?, run_count=run_count+1, updated_at=? "
                "WHERE id=? AND owner_id=?",
                (ran_at, clean_status, clean_summary, next_iso, new_enabled, ran_at, job_id, self.owner_id),
            )
            db.execute(
                "INSERT INTO job_runs(job_id, owner_id, ran_at, status, summary) VALUES(?,?,?,?,?)",
                (job_id, self.owner_id, ran_at, clean_status, clean_summary),
            )
            updated = db.execute(
                "SELECT * FROM scheduled_jobs WHERE id=? AND owner_id=?",
                (job_id, self.owner_id),
            ).fetchone()
        return self._row_to_job(updated)

    def list_runs(self, *, job_id: str | None = None, limit: int = 25) -> list[dict]:
        bounded = max(1, min(200, int(limit)))
        with self._connection(write=False) as db:
            if job_id is not None:
                rows = db.execute(
                    "SELECT * FROM job_runs WHERE owner_id=? AND job_id=? ORDER BY id DESC LIMIT ?",
                    (self.owner_id, job_id, bounded),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM job_runs WHERE owner_id=? ORDER BY id DESC LIMIT ?",
                    (self.owner_id, bounded),
                ).fetchall()
        return [dict(row) for row in rows]

    def get_notification_settings(self) -> dict:
        with self._connection(write=False) as db:
            row = db.execute(
                "SELECT * FROM notification_settings WHERE owner_id=?",
                (self.owner_id,),
            ).fetchone()
        if row is None:
            return {
                "owner_id": self.owner_id,
                "notifications_enabled": True,
                "toast_enabled": True,
                "quiet_hours_enabled": False,
                "quiet_start": "22:00",
                "quiet_end": "07:00",
                "allow_critical_during_quiet": True,
                "muted_categories": [],
                "updated_at": None,
            }
        return {
            "owner_id": row["owner_id"],
            "notifications_enabled": bool(row["notifications_enabled"]),
            "toast_enabled": bool(row["toast_enabled"]),
            "quiet_hours_enabled": bool(row["quiet_hours_enabled"]),
            "quiet_start": row["quiet_start"],
            "quiet_end": row["quiet_end"],
            "allow_critical_during_quiet": bool(row["allow_critical_during_quiet"]),
            "muted_categories": json.loads(row["muted_categories_json"]),
            "updated_at": row["updated_at"],
        }

    def update_notification_settings(
        self,
        *,
        notifications_enabled: bool | None = None,
        toast_enabled: bool | None = None,
        quiet_hours_enabled: bool | None = None,
        quiet_start: str | None = None,
        quiet_end: str | None = None,
        allow_critical_during_quiet: bool | None = None,
        muted_categories: list[str] | tuple[str, ...] | None = None,
        now: datetime | None = None,
    ) -> dict:
        current = self.get_notification_settings()
        if quiet_start is not None:
            parse_hhmm(quiet_start)
            current["quiet_start"] = quiet_start.strip()
        if quiet_end is not None:
            parse_hhmm(quiet_end)
            current["quiet_end"] = quiet_end.strip()
        if notifications_enabled is not None:
            current["notifications_enabled"] = bool(notifications_enabled)
        if toast_enabled is not None:
            current["toast_enabled"] = bool(toast_enabled)
        if quiet_hours_enabled is not None:
            current["quiet_hours_enabled"] = bool(quiet_hours_enabled)
        if allow_critical_during_quiet is not None:
            current["allow_critical_during_quiet"] = bool(allow_critical_during_quiet)
        if muted_categories is not None:
            cleaned_cats = sorted({str(c).strip() for c in muted_categories if str(c).strip()})
            for cat in cleaned_cats:
                if cat not in VALID_CATEGORIES:
                    raise ProactivePolicyError(f"Unsupported notification category: {cat}")
            current["muted_categories"] = cleaned_cats
        now_iso = _now_utc_iso(now)
        with self._connection() as db:
            db.execute(
                "INSERT INTO notification_settings("
                "owner_id,notifications_enabled,toast_enabled,quiet_hours_enabled,"
                "quiet_start,quiet_end,allow_critical_during_quiet,muted_categories_json,updated_at"
                ") VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(owner_id) DO UPDATE SET "
                "notifications_enabled=excluded.notifications_enabled,"
                "toast_enabled=excluded.toast_enabled,"
                "quiet_hours_enabled=excluded.quiet_hours_enabled,"
                "quiet_start=excluded.quiet_start,"
                "quiet_end=excluded.quiet_end,"
                "allow_critical_during_quiet=excluded.allow_critical_during_quiet,"
                "muted_categories_json=excluded.muted_categories_json,"
                "updated_at=excluded.updated_at",
                (
                    self.owner_id,
                    1 if current["notifications_enabled"] else 0,
                    1 if current["toast_enabled"] else 0,
                    1 if current["quiet_hours_enabled"] else 0,
                    current["quiet_start"],
                    current["quiet_end"],
                    1 if current["allow_critical_during_quiet"] else 0,
                    json.dumps(current["muted_categories"], ensure_ascii=True),
                    now_iso,
                ),
            )
        return self.get_notification_settings()

    def record_notification(
        self,
        *,
        category: str,
        priority: str,
        title: str,
        body: str,
        delivered: bool,
        channel: str,
        reason: str = "",
        now: datetime | None = None,
    ) -> dict:
        created_at = _now_utc_iso(now)
        clean_title = self.redactor.clean(str(title))[:200]
        clean_body = self.redactor.clean(str(body))[:1000]
        clean_reason = self.redactor.clean(str(reason))[:200]
        with self._connection() as db:
            cur = db.execute(
                "INSERT INTO notification_history("
                "owner_id,category,priority,title,body,delivered,channel,reason,created_at"
                ") VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    self.owner_id,
                    category,
                    priority,
                    clean_title,
                    clean_body,
                    1 if delivered else 0,
                    channel,
                    clean_reason,
                    created_at,
                ),
            )
            row_id = cur.lastrowid
        return {
            "id": row_id,
            "owner_id": self.owner_id,
            "category": category,
            "priority": priority,
            "title": clean_title,
            "body": clean_body,
            "delivered": bool(delivered),
            "channel": channel,
            "reason": clean_reason,
            "created_at": created_at,
        }

    def list_notifications(self, *, limit: int = 50) -> list[dict]:
        bounded = max(1, min(200, int(limit)))
        with self._connection(write=False) as db:
            rows = db.execute(
                "SELECT * FROM notification_history WHERE owner_id=? ORDER BY id DESC LIMIT ?",
                (self.owner_id, bounded),
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["delivered"] = bool(item["delivered"])
            out.append(item)
        return out
