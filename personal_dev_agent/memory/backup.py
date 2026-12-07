"""Encrypted owner memory backup and restore using existing DPAPI vault."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

from personal_dev_agent.memory.store import MemoryError, MemoryStore

MAX_MEMORY_IMAGE = 8 * 1024 * 1024
MAX_MEMORY_ARCHIVE = 12 * 1024 * 1024


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _schema(db: sqlite3.Connection):
    return db.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT GLOB 'sqlite_*' ORDER BY type, name"
    ).fetchall()


def _validate_memory_image(raw: bytes, owner_id: str) -> sqlite3.Connection:
    if not isinstance(owner_id, str) or not 1 <= len(owner_id) <= 128 or len(raw) > MAX_MEMORY_IMAGE:
        raise MemoryError("Invalid memory recovery image")
    db = sqlite3.connect(":memory:")
    reference = sqlite3.connect(":memory:")
    try:
        MemoryStore._migrate_v0_to_v1(reference)
        MemoryStore._migrate_v1_to_v2(reference)
        db.deserialize(raw)
        db.execute("PRAGMA trusted_schema=OFF")
        if (db.execute("PRAGMA user_version").fetchone()[0] != 2
                or _schema(db) != _schema(reference)
                or db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or db.execute("PRAGMA foreign_key_check").fetchall()):
            raise MemoryError("Invalid memory schema or integrity")
        for table in ("facts", "preferences", "episodes", "memory_embeddings", "memory_fts"):
            if db.execute(f"SELECT 1 FROM {table} WHERE owner_id != ? LIMIT 1", (owner_id,)).fetchone():
                raise MemoryError("Memory recovery owner mismatch")
        return db
    except BaseException:
        db.close()
        raise
    finally:
        reference.close()


def export_memory(store: MemoryStore) -> bytes:
    """Export one consistent MemoryStore snapshot; rejects mixed-owner databases."""
    with store._connection(write=False) as source:
        raw = source.serialize()
    db = _validate_memory_image(raw, store.owner_id)
    db.close()
    archive = json.dumps({
        "format": "jarvis-memory-v1",
        "owner": store.owner_id,
        "created_at": _stamp(),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "image": base64.b64encode(raw).decode("ascii"),
    }, separators=(",", ":")).encode("utf-8")
    if len(archive) > MAX_MEMORY_ARCHIVE:
        raise MemoryError("Memory archive exceeds capacity")
    return archive


def restored_memory_image(archive: bytes, *, owner_id: str) -> bytes:
    """Validate and unpack a serialized JARVIS memory archive."""
    db = None
    try:
        if len(archive) > MAX_MEMORY_ARCHIVE:
            raise MemoryError("Memory archive exceeds capacity")
        value = json.loads(archive)
        if not isinstance(value, dict) or value.get("format") != "jarvis-memory-v1" or value.get("owner") != owner_id:
            raise MemoryError("Memory recovery owner or format mismatch")
        raw = base64.b64decode(value["image"], validate=True)
        if hashlib.sha256(raw).hexdigest() != value["sha256"]:
            raise MemoryError("Memory recovery digest mismatch")
        db = _validate_memory_image(raw, owner_id)
        return db.serialize()
    except MemoryError:
        raise
    except (sqlite3.Error, ValueError, KeyError, TypeError) as error:
        raise MemoryError("Invalid memory recovery archive") from error
    finally:
        if db is not None:
            db.close()


def restore_memory_local(archive: bytes, path: Path, *, owner_id: str) -> Path:
    """Restore validated memory archive to a new SQLite file without overwriting existing files."""
    raw = restored_memory_image(archive, owner_id=owner_id)
    target = Path(path)
    if any(Path(str(target) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise MemoryError("Memory destination has SQLite sidecars")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(raw)
    return target


def backup_memory_encrypted(store: MemoryStore, archive_path: Path, *, protect_fn=None) -> Path:
    """Export and encrypt MemoryStore using Windows DPAPI vault (requires .dpapi archive)."""
    target = Path(archive_path)
    if target.suffix.lower() != ".dpapi":
        raise MemoryError("Use a .dpapi archive filename in private owner storage")
    if protect_fn is None:
        from personal_dev_agent.github.vault import protect
        protect_fn = protect
    archive = export_memory(store)
    encrypted = protect_fn(archive, decrypt=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(encrypted)
    return target


def restore_memory_encrypted(archive_path: Path, db_path: Path, *, owner_id: str, protect_fn=None) -> Path:
    """Decrypt a .dpapi memory archive and restore it cleanly."""
    source = Path(archive_path)
    if source.suffix.lower() != ".dpapi" or not source.is_file():
        raise MemoryError("Existing .dpapi memory archive required")
    if source.stat().st_size > MAX_MEMORY_ARCHIVE + 65536:
        raise MemoryError("Encrypted memory archive exceeds capacity")
    if protect_fn is None:
        from personal_dev_agent.github.vault import protect
        protect_fn = protect
    decrypted = protect_fn(source.read_bytes(), decrypt=True)
    return restore_memory_local(decrypted, db_path, owner_id=owner_id)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Encrypted JARVIS memory backup and restore")
    parser.add_argument("action", choices=("backup", "restore"))
    parser.add_argument("--owner", default="local-owner")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    try:
        if args.action == "backup":
            if not args.database.is_file():
                raise MemoryError("Existing source memory database required")
            store = MemoryStore(args.database, workspace=args.workspace, owner_id=args.owner)
            backup_memory_encrypted(store, args.archive)
        else:
            restore_memory_encrypted(args.archive, args.database, owner_id=args.owner)
    except (MemoryError, OSError) as error:
        print(f"Memory backup error: {error}", file=sys.stderr)
        return 2
    print("Memory recovery operation completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
