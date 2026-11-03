"""Bounded owner conversation snapshots; restore never restores execution authority.

This covers StateStore only, not credentials, sessions, worker/publication journals
or usage reservations. Store returned bytes in protected owner storage.
"""
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import zlib

from .store import StateError, _SCHEMA, _now, _stamp

MAX_IMAGE = 8 * 1024 * 1024
MAX_ARCHIVE = 12 * 1024 * 1024


def _schema(db):
    return db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master "
                      "WHERE name NOT GLOB 'sqlite_*' ORDER BY type,name").fetchall()


def _validate(raw, owner):
    if not isinstance(owner, str) or not 1 <= len(owner) <= 128 or len(raw) > MAX_IMAGE:
        raise StateError("Invalid recovery image")
    db = sqlite3.connect(":memory:")
    reference = sqlite3.connect(":memory:")
    try:
        for statement in _SCHEMA:
            reference.execute(statement)
        reference.execute("CREATE TABLE approval_events(id INTEGER PRIMARY KEY, approval_id TEXT NOT NULL "
                          "REFERENCES approvals(id) ON DELETE CASCADE, decision TEXT NOT NULL, created_at TEXT NOT NULL)")
        db.deserialize(raw)
        db.execute("PRAGMA trusted_schema=OFF")
        if (db.execute("PRAGMA user_version").fetchone()[0] != 2
                or _schema(db) != _schema(reference)
                or db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or db.execute("PRAGMA foreign_key_check").fetchall()):
            raise StateError("Invalid recovery schema or integrity")
        for table in ("request_ids", "conversations", "jobs"):
            if db.execute(f"SELECT 1 FROM {table} WHERE owner_id != ? LIMIT 1", (owner,)).fetchone():
                raise StateError("Recovery owner mismatch")
        return db
    except BaseException:
        db.close()
        raise
    finally:
        reference.close()


def export_state(store):
    """One consistent read transaction; rejects mixed-owner databases."""
    with store._connection(write=False) as source:
        raw = source.serialize()
    db = _validate(raw, store.owner_id)
    db.close()
    archive = json.dumps({"format": "agent-conversations-v1", "owner": store.owner_id,
        "created_at": _stamp(_now()), "sha256": hashlib.sha256(raw).hexdigest(),
        "image": base64.b64encode(raw).decode("ascii")}, separators=(",", ":")).encode()
    if len(archive) > MAX_ARCHIVE:
        raise StateError("Recovery archive exceeds capacity")
    return archive


def restored_image(archive, *, owner_id):
    """Validate first, then interrupt active jobs and revoke unused approvals."""
    db = None
    try:
        if len(archive) > MAX_ARCHIVE:
            raise StateError("Recovery archive exceeds capacity")
        value = json.loads(archive)
        if value["format"] != "agent-conversations-v1" or value["owner"] != owner_id:
            raise StateError("Recovery owner or format mismatch")
        raw = base64.b64decode(value["image"], validate=True)
        if hashlib.sha256(raw).hexdigest() != value["sha256"]:
            raise StateError("Recovery digest mismatch")
        db = _validate(raw, owner_id)
        stamp = _stamp(_now())
        db.execute("UPDATE jobs SET status='interrupted',run_id=NULL,lease_until=NULL,updated_at=? "
                   "WHERE status IN ('queued','running')", (stamp,))
        db.execute("UPDATE tool_attempts SET state='uncertain',updated_at=? WHERE state='in_progress'", (stamp,))
        db.execute("INSERT INTO approval_events(approval_id,decision,created_at) "
                   "SELECT id,'revoked',? FROM approvals WHERE status IN ('pending','approved')", (stamp,))
        db.execute("UPDATE approvals SET status='revoked' WHERE status IN ('pending','approved')")
        db.commit()
        return db.serialize()
    except (sqlite3.Error, ValueError, KeyError, TypeError) as error:
        raise StateError("Invalid recovery archive") from error
    finally:
        if db is not None:
            db.close()


def restore_local(archive, path, *, owner_id):
    raw = restored_image(archive, owner_id=owner_id)
    target = Path(path)
    # Exclusive create refuses existing databases, links and recovery sidecars.
    if any(Path(str(target) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise StateError("Recovery destination has SQLite sidecars")
    with target.open("xb") as stream:
        stream.write(raw)


def restore_cloud(archive, table, *, owner_id):
    """Only a previously absent owner record; one conditional write, no retries.

    Use an owner-controlled table with producers stopped. Admission, leases,
    sessions, credentials and usage ledgers are deliberately outside this image.
    """
    from boto3.dynamodb.conditions import Attr
    raw = restored_image(archive, owner_id=owner_id)
    packed = zlib.compress(raw)
    if len(packed) > 300 * 1024:
        raise StateError("Cloud recovery exceeds capacity")
    table.put_item(Item={"pk": "owner#" + owner_id, "sk": "state#v1", "version": 1,
        "image": packed, "digest": hashlib.sha256(raw).hexdigest()},
        ConditionExpression=Attr("pk").not_exists())
