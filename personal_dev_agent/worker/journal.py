"""Owner-scoped durable development runs, dispatch intents and exact cleanup."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import time
import uuid

from personal_dev_agent.state.redaction import SecretRedactor


class JournalError(ValueError):
    pass


class JournalConflict(JournalError):
    pass


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise JournalError("invalid_development_id")
    return value


def _json(value):
    try:
        text = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        if len(text.encode()) > 2_097_152:
            raise ValueError
        return text
    except (ValueError, TypeError, RecursionError):
        raise JournalError("invalid_or_oversized_development_record") from None


def _now():
    return datetime.now(timezone.utc).isoformat()


def process_identity(pid):
    """PID plus OS creation identity; permission failures are never death proof."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000 | 0x100000, False, pid)
        if not handle:
            if ctypes.get_last_error() == 87:
                return None
            raise JournalError("controller_liveness_unconfirmed")
        try:
            code = wintypes.DWORD()
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                raise JournalError("controller_liveness_unconfirmed")
            if kernel.WaitForSingleObject(handle, 0) == 0:
                return None
            return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        finally:
            kernel.CloseHandle(handle)
    try:
        record = Path(f"/proc/{pid}/stat").read_text()
        fields = record.rsplit(")", 1)[1].split()
        if fields[0] == "Z":
            return None
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip() + ":" + fields[19]
    except FileNotFoundError:
        return None
    except (OSError, IndexError):
        raise JournalError("controller_liveness_unconfirmed") from None


class DevelopmentJournal:
    def __init__(self, settings, *, owner_id="local-owner", redactor=None):
        if not isinstance(owner_id, str) or not 1 <= len(owner_id) <= 128:
            raise JournalError("invalid_development_owner")
        self.workspace = settings.workspace
        self.path = settings.state_path.with_name(settings.state_path.stem + ".development.sqlite3")
        self.owner_id = owner_id
        self.redactor = SecretRedactor() if redactor is None else redactor
        self.max_concurrent = settings.max_concurrent_jobs
        self.lease_seconds = settings.job_timeout_seconds + 120
        self._safe_path(self.path.parent, create=True)
        self._safe_path(self.path)
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise JournalError("unsupported_development_schema")
                db.execute("CREATE TABLE metadata(store_id TEXT NOT NULL)")
                db.execute("INSERT INTO metadata VALUES(?)", (uuid.uuid4().hex,))
                db.execute("CREATE TABLE runs(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,request_id TEXT NOT NULL,"
                           "fingerprint TEXT NOT NULL,status TEXT NOT NULL,generation TEXT NOT NULL,controller_pid INTEGER NOT NULL,"
                           "controller_start TEXT NOT NULL,lease_until REAL NOT NULL,cancel_requested INTEGER NOT NULL DEFAULT 0,active_phase TEXT,"
                           "report_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(owner_id,request_id))")
                db.execute("CREATE TABLE resources(run_id TEXT NOT NULL REFERENCES runs(id),kind TEXT NOT NULL,"
                           "name TEXT NOT NULL,ownership TEXT NOT NULL,metadata_json TEXT NOT NULL,state TEXT NOT NULL,"
                           "PRIMARY KEY(run_id,kind,name))")
                db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY,run_id TEXT NOT NULL REFERENCES runs(id),"
                           "kind TEXT NOT NULL,created_at TEXT NOT NULL)")
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise JournalError("unsupported_development_schema")
            self.store_id = _id(db.execute("SELECT store_id FROM metadata").fetchone()[0])
        self.root = self.path.parent / "development-workspaces" / self.store_id
        self._safe_path(self.root, create=True)

    def _safe_path(self, path, *, create=False):
        if not path.is_relative_to(self.workspace):
            raise JournalError("development_path_outside_workspace")
        current = self.workspace
        try:
            for part in path.relative_to(self.workspace).parts:
                current /= part
                if current.exists() or current.is_symlink():
                    info = current.lstat()
                    if (stat.S_ISLNK(info.st_mode)
                            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        raise JournalError("linked_development_path")
                elif create:
                    current.mkdir()
            if path.resolve() != path:
                raise JournalError("linked_development_path")
        except OSError:
            raise JournalError("development_storage_unavailable") from None

    @contextmanager
    def _db(self):
        db = None
        try:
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
            raise JournalError("development_storage_unavailable") from None
        finally:
            if db is not None:
                db.close()

    def _run(self, db, job_id, generation=None):
        row = db.execute("SELECT * FROM runs WHERE id=? AND owner_id=?", (_id(job_id), self.owner_id)).fetchone()
        if row is None:
            raise JournalError("development_job_not_found")
        if generation is not None and (row["generation"] != generation or row["status"] != "running"):
            raise JournalConflict("development_dispatch_claim_inactive")
        return row

    def _event(self, db, job_id, kind):
        db.execute("INSERT INTO events(run_id,kind,created_at) VALUES(?,?,?)", (job_id, kind, _now()))

    def claim(self, request_id, fingerprint, initial):
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise JournalError("bounded_development_request_id_required")
        with self._db() as db:
            old = db.execute("SELECT * FROM runs WHERE owner_id=? AND request_id=?", (self.owner_id, request_id)).fetchone()
            if old is not None:
                if old["fingerprint"] != fingerprint:
                    raise JournalConflict("development_request_payload_changed")
                return dict(old), False
            if db.execute("SELECT COUNT(*) FROM runs r WHERE owner_id=? AND (status IN ('running','recovering') OR "
                          "EXISTS(SELECT 1 FROM resources x WHERE x.run_id=r.id AND x.state!='cleaned'))", (self.owner_id,)).fetchone()[0] >= self.max_concurrent:
                raise JournalConflict("development_concurrency_limit")
            job_id, generation = uuid.uuid4().hex, uuid.uuid4().hex
            initial = {**initial, "job_id": job_id, "request_id": request_id, "status": "running", "checks": [], "evidence": []}
            now = _now()
            db.execute("INSERT INTO runs(id,owner_id,request_id,fingerprint,status,generation,controller_pid,controller_start,"
                       "lease_until,report_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (job_id, self.owner_id, request_id, fingerprint, "running", generation, os.getpid(),
                        process_identity(os.getpid()), time.time() + self.lease_seconds, _json(self.redactor.clean(initial)), now, now))
            self._event(db, job_id, "dispatch_claimed")
            return dict(self._run(db, job_id)), True

    def get(self, job_id):
        with self._db() as db:
            row = self._run(db, job_id)
            report = json.loads(row["report_json"])
            report.update(job_id=job_id, request_id=row["request_id"], status=row["status"],
                          cancel_requested=bool(row["cancel_requested"]), active_phase=row["active_phase"])
            report["resources"] = [dict(item) for item in db.execute(
                "SELECT kind,name,state FROM resources WHERE run_id=? ORDER BY kind,name", (job_id,))]
            report["events"] = [dict(item) for item in db.execute(
                "SELECT kind,created_at FROM events WHERE run_id=? ORDER BY id", (job_id,))]
            return report

    def list(self):
        with self._db() as db:
            return [dict(row) for row in db.execute("SELECT id,request_id,status,cancel_requested,updated_at FROM runs "
                                                  "WHERE owner_id=? ORDER BY created_at,id", (self.owner_id,))]

    def find(self, request_id):
        with self._db() as db:
            row = db.execute("SELECT id FROM runs WHERE owner_id=? AND request_id=?", (self.owner_id, request_id)).fetchone()
            if row is None:
                raise JournalError("development_job_not_found")
        return self.get(row["id"])

    def command(self, job_id, generation, command, exit_code=None):
        with self._db() as db:
            row = self._run(db, job_id, generation)
            report = json.loads(row["report_json"])
            report["host_command"] = {"command": command, "state": "in_progress" if exit_code is None else "finished",
                                      "exit_code": exit_code}
            db.execute("UPDATE runs SET report_json=?,updated_at=? WHERE id=?", (_json(report), _now(), job_id))

    def cancel(self, job_id):
        with self._db() as db:
            row = self._run(db, job_id)
            if row["status"] == "running" and not row["cancel_requested"]:
                db.execute("UPDATE runs SET cancel_requested=1,updated_at=? WHERE id=?", (_now(), job_id))
                self._event(db, job_id, "cancel_requested")
        return self.get(job_id)

    def cancelled(self, job_id, generation):
        with self._db() as db:
            return bool(self._run(db, job_id, generation)["cancel_requested"])

    def checkpoint(self, job_id, generation, report, *, finished=False):
        with self._db() as db:
            row = self._run(db, job_id, generation)
            report = self.redactor.clean(report)
            previous = json.loads(row["report_json"])
            phase = row["active_phase"]
            confirmed = phase is not None and any(check.get("phase") == phase for check in report.get("checks", []))
            if phase and not confirmed and previous.get("in_flight"):
                report["in_flight"] = previous["in_flight"]
                if finished:
                    report["in_flight"].update(state="uncertain", outcome_verified=False)
            if previous.get("host_command"):
                report["host_command"] = previous["host_command"]
                if finished and report["host_command"].get("state") == "in_progress":
                    report["host_command"]["state"] = "uncertain"
            if finished and row["cancel_requested"] and report["status"] != "completed":
                report.update(status="cancelled", reason="cancelled")
            status = report["status"] if finished else "running"
            db.execute("UPDATE runs SET report_json=?,status=?,active_phase=?,updated_at=? WHERE id=?",
                       (_json(report), status, None if confirmed else phase, _now(), job_id))
            self._event(db, job_id, "job_finished" if finished else "checkpoint")

    def phase(self, job_id, generation, phase, digest):
        with self._db() as db:
            row = self._run(db, job_id, generation)
            if row["cancel_requested"]:
                raise JournalConflict("cancelled_before_phase")
            report = json.loads(row["report_json"])
            report["in_flight"] = {"phase": phase, "source_digest": digest, "state": "dispatch_intent", "stdout": "", "stderr": ""}
            db.execute("UPDATE runs SET active_phase=?,report_json=?,updated_at=? WHERE id=?",
                       (phase, _json(report), _now(), job_id))
            self._event(db, job_id, "phase_dispatch_intent")

    def output(self, job_id, generation, stdout, stderr):
        with self._db() as db:
            row = self._run(db, job_id, generation)
            report = json.loads(row["report_json"])
            if row["active_phase"]:
                report.setdefault("in_flight", {}).update(stdout=stdout, stderr=stderr, state="in_progress")
                db.execute("UPDATE runs SET report_json=?,updated_at=? WHERE id=?",
                           (_json(self.redactor.clean(report)), _now(), job_id))

    def resource(self, job_id, generation, kind, name, metadata):
        ownership = uuid.uuid4().hex
        with self._db() as db:
            self._run(db, job_id, generation)
            db.execute("INSERT INTO resources VALUES(?,?,?,?,?,'intent')", (job_id, kind, name, ownership, _json(metadata)))
            self._event(db, job_id, kind + "_intent")
        return ownership

    def resource_done(self, job_id, kind, name):
        with self._db() as db:
            self._run(db, job_id)
            db.execute("UPDATE resources SET state='cleaned' WHERE run_id=? AND kind=? AND name=?", (job_id, kind, name))

    def checkout_path(self, job_id):
        return self.root / _id(job_id)

    def cleanup_checkout(self, job_id, ownership):
        path = self.checkout_path(job_id)
        self._safe_path(path)
        if not path.exists():
            return
        marker = path / ".pda-owner"
        if not marker.exists():
            if list(path.iterdir()):
                raise JournalError("unmarked_checkout_cleanup_refused")
            path.rmdir()
            return
        self._safe_path(marker)
        if marker.stat().st_size > 32:
            raise JournalError("checkout_ownership_mismatch")
        actual = marker.read_text(encoding="ascii")
        if actual != ownership:
            # A crash during the first marker write precedes any checkout work.
            # Only an otherwise empty folder with our partial marker is removed.
            if ownership.startswith(actual) and list(path.iterdir()) == [marker]:
                marker.unlink()
                path.rmdir()
                return
            raise JournalError("checkout_ownership_mismatch")
        # Never recursively remove a path selected by a caller or a worker. The
        # target is the exact recorded job ID under this store's private root.
        for directory, directories, files in os.walk(path, followlinks=False):
            for name in [*directories, *files]:
                info = (Path(directory) / name).lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise JournalError("linked_checkout_cleanup_refused")
        def readonly(function, target, error):
            target = Path(target)
            if not target.resolve().is_relative_to(path) or target.is_symlink():
                raise JournalError("checkout_cleanup_boundary_changed")
            os.chmod(target, 0o700)
            function(target)
        shutil.rmtree(path, onexc=readonly)

    @contextmanager
    def run_lock(self, job_id):
        locks = self.root / "locks"
        self._safe_path(locks, create=True)
        path = locks / (_id(job_id) + ".lock")
        self._safe_path(path)
        fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
        acquired = False
        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"1")
                os.fsync(fd)
            os.lseek(fd, 0, 0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except OSError:
                pass
            yield acquired
        finally:
            if acquired:
                os.lseek(fd, 0, 0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def recover(self, *, cleanup_container):
        with self._db() as db:
            candidates = [dict(row) for row in db.execute("SELECT * FROM runs WHERE owner_id=?", (self.owner_id,))]
        recovered = []
        for old in candidates:
            active = old["status"] in {"running", "recovering"}
            if (active and process_identity(old["controller_pid"]) == old["controller_start"]
                    and time.time() < old["lease_until"]):
                continue
            with self.run_lock(old["id"]) as acquired:
                if acquired:
                    result = self._recover_one(old, cleanup_container)
                    if result is not None:
                        recovered.append(result)
        return recovered

    def _recover_one(self, old, cleanup_container):
        active = old["status"] in {"running", "recovering"}
        with self._db() as db:
            current = self._run(db, old["id"])
            if current["generation"] != old["generation"] or current["status"] != old["status"]:
                return None
            resources = [dict(item) for item in db.execute("SELECT * FROM resources WHERE run_id=? AND state!='cleaned'", (old["id"],))]
            if not active and not resources:
                return None
            generation = uuid.uuid4().hex
            db.execute("UPDATE runs SET generation=?,status='recovering',controller_pid=?,controller_start=?,updated_at=? WHERE id=?",
                       (generation, os.getpid(), process_identity(os.getpid()), _now(), old["id"]))
            self._event(db, old["id"], "recovery_claimed")
        errors = []
        # Stop containers before deleting any associated checkout.
        for item in sorted(resources, key=lambda value: value["kind"] != "container"):
            try:
                if item["kind"] == "container":
                    cleanup_container(old["id"], item)
                elif item["kind"] == "checkout":
                    self.cleanup_checkout(old["id"], item["ownership"])
                else:
                    raise JournalError("unknown_cleanup_resource")
                self.resource_done(old["id"], item["kind"], item["name"])
            except (JournalError, ValueError, OSError, KeyError, TypeError, IndexError, AttributeError):
                errors.append(item["kind"] + "_cleanup_unconfirmed")
        with self._db() as db:
            row = self._run(db, old["id"])
            if row["generation"] != generation:
                raise JournalConflict("recovery_claim_changed")
            report = json.loads(row["report_json"])
            if active:
                report.update(status="cancelled" if row["cancel_requested"] else "interrupted", reason="controller_interrupted")
                if row["active_phase"]:
                    report.setdefault("in_flight", {}).update(state="uncertain", outcome_verified=False)
                if report.get("host_command", {}).get("state") == "in_progress":
                    report["host_command"]["state"] = "uncertain"
            else:
                report["status"] = old["status"]
            report.update(recovery_errors=errors, cleanup_confirmed=not errors,
                          checkout_cleaned=not self.checkout_path(old["id"]).exists())
            db.execute("UPDATE runs SET status=?,report_json=?,updated_at=? WHERE id=?",
                       (report["status"], _json(report), _now(), old["id"]))
            self._event(db, old["id"], "recovered_without_replay")
        return self.get(old["id"])
