"""Single-owner DynamoDB snapshots preserving the existing SQL transaction contract.

Every write commits with a version condition. Conflicts and uncertain transport
outcomes propagate; callers must never retry a dispatch automatically.
"""
from contextlib import contextmanager
import hashlib
import sqlite3
import zlib

from .store import StateStore, StateError, StateConflict
from .redaction import SecretRedactor

MAX_IMAGE = 8 * 1024 * 1024
MAX_COMPRESSED = 300 * 1024


def runtime_table(session, table_name):
    """Bind temporary runtime credentials to the selected account and table."""
    import re
    from botocore.config import Config
    if not isinstance(table_name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{3,255}", table_name):
        raise StateError("Invalid cloud state table")
    config = Config(connect_timeout=3, read_timeout=5,
                    retries={"total_max_attempts": 1, "mode": "standard"})
    identity = session.client("sts", region_name="ap-southeast-2", config=config).get_caller_identity()
    if identity.get("Account") != "145305170734":
        raise StateError("Cloud state account mismatch")
    table = session.resource("dynamodb", region_name="ap-southeast-2", config=config).Table(table_name)
    if table.name != table_name or table.meta.client.meta.region_name != "ap-southeast-2":
        raise StateError("Cloud state table mismatch")
    return table


class CloudStateStore(StateStore):
    def __init__(self, table, *, owner_id, redactor=None):
        self.table = table
        self.owner_id = owner_id
        self.redactor = SecretRedactor() if redactor is None else redactor
        if not isinstance(owner_id, str) or not 1 <= len(owner_id) <= 128:
            raise StateError("Invalid state owner")
        self.key = {"pk": "owner#" + owner_id, "sk": "state#v1"}
        # Reuse the canonical schema and migrations without creating local files.
        from .store import _SCHEMA
        with self._connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise StateError("State database has an unsupported schema")
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute("CREATE TABLE approval_events(id INTEGER PRIMARY KEY, approval_id TEXT NOT NULL "
                           "REFERENCES approvals(id) ON DELETE CASCADE, decision TEXT NOT NULL, created_at TEXT NOT NULL)")
                db.execute("PRAGMA user_version=2")
            elif version != 2:
                raise StateError("State database has an unsupported schema")

    @contextmanager
    def _connection(self, *, write=True):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        try:
            item = self.table.get_item(Key=self.key, ConsistentRead=True).get("Item")
            version = None if item is None else item["version"]
            if item is not None:
                packed = bytes(item["image"])
                if len(packed) > MAX_COMPRESSED:
                    raise StateError("Cloud state exceeds capacity")
                decoder = zlib.decompressobj()
                raw = decoder.decompress(packed, MAX_IMAGE + 1)
                if (len(raw) > MAX_IMAGE or not decoder.eof or decoder.unused_data
                        or hashlib.sha256(raw).hexdigest() != item["digest"]):
                    raise StateError("Cloud state integrity check failed")
                db.deserialize(raw)
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            before = db.total_changes
            yield db
            db.commit()
            if write and (item is None or db.total_changes != before):
                raw = db.serialize()
                packed = zlib.compress(raw)
                if len(raw) > MAX_IMAGE or len(packed) > MAX_COMPRESSED:
                    raise StateError("Cloud state exceeds capacity")
                arguments = dict(Item={**self.key, "version": 1 if version is None else version + 1,
                    "image": packed, "digest": hashlib.sha256(raw).hexdigest()})
                if version is None:
                    arguments["ConditionExpression"] = "attribute_not_exists(pk)"
                else:
                    arguments.update(ConditionExpression="#v = :expected",
                        ExpressionAttributeNames={"#v": "version"},
                        ExpressionAttributeValues={":expected": version})
                try:
                    self.table.put_item(**arguments)
                except self.table.meta.client.exceptions.ConditionalCheckFailedException:
                    raise StateConflict("Cloud state changed; refresh without replay") from None
        except (sqlite3.Error, zlib.error, KeyError, TypeError):
            raise StateError("Cloud state operation failed") from None
        finally:
            db.close()
