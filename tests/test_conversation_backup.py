import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from personal_dev_agent.state.backup import export_state, restored_image, restore_local, MAX_ARCHIVE
from personal_dev_agent.state.store import StateStore, StateError


class ConversationRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = StateStore(self.root / "source.db", owner_id="owner")
        self.job, _ = self.store.create_job("Retain this conversation", scope={}, request_id="stable-request")

    def test_restore_preserves_history_and_retry_identity_without_replay(self):
        self.store.claim(self.job["id"], lease_seconds=60)
        archive = export_state(self.store)
        destination = self.root / "restore.db"
        restore_local(archive, destination, owner_id="owner")
        reopened = StateStore(destination, owner_id="owner")
        self.assertEqual(reopened.find_request("stable-request")["id"], self.job["id"])
        self.assertEqual(reopened.get_job(self.job["id"])["status"], "interrupted")
        self.assertEqual(reopened.history()[0]["title"], "Retain this conversation")
        self.assertEqual(reopened.recover_interrupted(), 0)
        self.assertEqual(self.store.get_job(self.job["id"])["status"], "running")

    def test_restore_revokes_approvals_and_preserves_uncertain_dispatch(self):
        with self.store._connection() as db:
            db.execute("INSERT INTO tool_attempts VALUES(?,?,?,?,?,?,?)",
                (self.job["id"], "call", "tool", "{}", "in_progress", None, "now"))
            db.execute("INSERT INTO plans VALUES(?,?,?,?,?,?)",
                ("plan", self.job["id"], 1, "digest", "{}", "now",))
            db.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?)",
                ("approval", self.job["id"], "plan", 1, "digest", "approved", "now", "future"))
        restored = sqlite3.connect(":memory:")
        self.addCleanup(restored.close)
        restored.deserialize(restored_image(export_state(self.store), owner_id="owner"))
        self.assertEqual(restored.execute("SELECT state FROM tool_attempts").fetchone(), ("uncertain",))
        self.assertEqual(restored.execute("SELECT status FROM approvals").fetchone(), ("revoked",))
        self.assertEqual(restored.execute("SELECT decision FROM approval_events").fetchone(), ("revoked",))

    def test_wrong_owner_corruption_and_size_fail_before_creating_destination(self):
        archive = export_state(self.store)
        destination = self.root / "restore.db"
        value = json.loads(archive)
        value["sha256"] = "0" * 64
        for content, owner in ((archive, "foreign"), (json.dumps(value).encode(), "owner"),
                               (b"x" * (MAX_ARCHIVE + 1), "owner"), (b"{}", "owner")):
            with self.assertRaises(StateError):
                restore_local(content, destination, owner_id=owner)
            self.assertFalse(destination.exists())

    def test_existing_destination_and_sidecars_are_preserved(self):
        archive = export_state(self.store)
        with self.assertRaises(FileExistsError):
            restore_local(archive, self.store.path, owner_id="owner")
        destination = self.root / "restore.db"
        Path(str(destination) + "-wal").write_bytes(b"preserve")
        with self.assertRaises(StateError):
            restore_local(archive, destination, owner_id="owner")
        self.assertFalse(destination.exists())

    def test_mixed_owner_export_is_rejected(self):
        foreign = StateStore(self.store.path, owner_id="foreign")
        foreign.create_job("other owner", scope={})
        with self.assertRaises(StateError):
            export_state(self.store)

    def test_deleted_request_tombstone_survives_restore(self):
        self.store.request_cancel(self.job["id"])
        self.store.delete_conversation(self.job["conversation_id"])
        destination = self.root / "restored.db"
        restore_local(export_state(self.store), destination, owner_id="owner")
        restored = StateStore(destination, owner_id="owner")
        with self.assertRaisesRegex(StateError, "cannot be reused"):
            restored.create_job("Retain this conversation", scope={}, request_id="stable-request")

    def test_rehashed_schema_tampering_is_rejected(self):
        archive = json.loads(export_state(self.store))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.deserialize(base64.b64decode(archive["image"]))
        db.execute("CREATE TRIGGER sqliteXunexpected AFTER UPDATE ON jobs BEGIN DELETE FROM conversations; END")
        db.commit()
        raw = db.serialize()
        archive.update(image=base64.b64encode(raw).decode(), sha256=hashlib.sha256(raw).hexdigest())
        with self.assertRaises(StateError):
            restored_image(json.dumps(archive).encode(), owner_id="owner")
