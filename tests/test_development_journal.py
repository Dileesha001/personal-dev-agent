from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock

from personal_dev_agent.config import Settings
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.worker.journal import DevelopmentJournal, JournalError, JournalConflict
from personal_dev_agent.worker.recovery import RunObserver


class DevelopmentJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.settings = Settings(workspace=self.root, max_concurrent_jobs=2)
        self.journal = DevelopmentJournal(self.settings)

    def claim(self, request="request", owner=None):
        journal = self.journal if owner is None else owner
        row, created = journal.claim(request, "a" * 64, {"mode": "isolated_local", "publication": "not_published"})
        return row

    def abandon(self, job_id):
        with self.journal._db() as db:
            db.execute("UPDATE runs SET controller_start='different-creation-identity' WHERE id=?", (job_id,))

    def test_concurrent_retry_has_one_claim_and_changed_payload_is_rejected(self):
        def claim():
            return self.journal.claim("same", "a" * 64, {})
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(lambda _: claim(), range(2)))
        self.assertEqual(sum(created for row, created in values), 1)
        self.assertEqual(values[0][0]["id"], values[1][0]["id"])
        with self.assertRaisesRegex(JournalConflict, "payload_changed"):
            self.journal.claim("same", "b" * 64, {})

    def test_owner_boundaries_cover_report_cancel_lookup_and_recovery(self):
        row = self.claim()
        other = DevelopmentJournal(self.settings, owner_id="other-owner")
        for action in (lambda: other.get(row["id"]), lambda: other.cancel(row["id"]), lambda: other.find("request")):
            with self.assertRaises(JournalError):
                action()
        self.assertEqual(other.list(), [])
        cleanup = Mock()
        self.assertEqual(other.recover(cleanup_container=cleanup), [])
        cleanup.assert_not_called()

    def test_reopen_preserves_completed_receipts_and_cancel_is_idempotent(self):
        row = self.claim()
        self.journal.checkpoint(row["id"], row["generation"], {"status": "running", "checks": [{"exit_code": 0}]})
        self.journal.cancel(row["id"])
        self.journal.cancel(row["id"])
        reopened = DevelopmentJournal(self.settings)
        report = reopened.get(row["id"])
        self.assertEqual(report["checks"], [{"exit_code": 0}])
        self.assertEqual(sum(event["kind"] == "cancel_requested" for event in report["events"]), 1)
        self.assertTrue(reopened.cancelled(row["id"], row["generation"]))

    def test_intent_and_partial_output_survive_crash_as_uncertain_without_replay(self):
        row = self.claim()
        self.journal.checkpoint(row["id"], row["generation"], {"status": "running", "checks": [{"phase": "baseline", "exit_code": 0}]})
        self.journal.phase(row["id"], row["generation"], "final", "digest")
        self.journal.output(row["id"], row["generation"], "partial useful output", "")
        self.abandon(row["id"])
        cleanup = Mock()
        recovered = DevelopmentJournal(self.settings).recover(cleanup_container=cleanup)[0]
        self.assertEqual(recovered["status"], "interrupted")
        self.assertEqual(recovered["in_flight"]["state"], "uncertain")
        self.assertFalse(recovered["in_flight"]["outcome_verified"])
        self.assertIn("partial useful output", recovered["in_flight"]["stdout"])
        self.assertEqual(len(recovered["checks"]), 1)
        cached, created = self.journal.claim("request", "a" * 64, {})
        self.assertFalse(created)
        self.assertEqual(cached["status"], "interrupted")
        cleanup.assert_not_called()

    def test_active_run_and_locked_expired_run_are_never_reclaimed(self):
        row = self.claim()
        cleanup = Mock()
        self.assertEqual(self.journal.recover(cleanup_container=cleanup), [])
        with self.journal.run_lock(row["id"]) as acquired:
            self.assertTrue(acquired)
            with self.journal._db() as db:
                db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (row["id"],))
            self.assertEqual(DevelopmentJournal(self.settings).recover(cleanup_container=cleanup), [])
        cleanup.assert_not_called()

    def test_marked_checkout_cleanup_does_not_touch_unrelated_files(self):
        row = self.claim()
        observer = RunObserver(self.journal, row["id"], row["generation"])
        unrelated = self.root / "unrelated"
        unrelated.mkdir()
        (unrelated / "keep.txt").write_text("keep")
        path = self.journal.checkout_path(row["id"])
        ownership = self.journal.resource(row["id"], row["generation"], "checkout", row["id"], {})
        path.mkdir()
        (path / ".pda-owner").write_text(ownership, encoding="ascii")
        (path / "checkout").mkdir()
        (path / "checkout/file.py").write_text("owned")
        self.abandon(row["id"])
        result = self.journal.recover(cleanup_container=Mock())[0]
        self.assertTrue(result["cleanup_confirmed"])
        self.assertFalse(path.exists())
        self.assertEqual((unrelated / "keep.txt").read_text(), "keep")

    def test_missing_marker_or_wrong_ownership_refuses_recursive_cleanup(self):
        row = self.claim()
        ownership = self.journal.resource(row["id"], row["generation"], "checkout", row["id"], {})
        path = self.journal.checkout_path(row["id"])
        path.mkdir()
        (path / "keep.txt").write_text("unmarked")
        with self.assertRaises(JournalError):
            self.journal.cleanup_checkout(row["id"], ownership)
        (path / ".pda-owner").write_text("wrong", encoding="ascii")
        with self.assertRaises(JournalError):
            self.journal.cleanup_checkout(row["id"], ownership)
        self.assertEqual((path / "keep.txt").read_text(), "unmarked")

    def test_cleanup_failure_remains_pending_and_can_be_retried_safely(self):
        row = self.claim()
        self.journal.resource(row["id"], row["generation"], "container", "pda-worker-" + "b" * 32,
                              {"image_id": "sha256:" + "a" * 64, "context": "desktop-linux"})
        self.abandon(row["id"])
        failed = self.journal.recover(cleanup_container=Mock(side_effect=ValueError("runtime unavailable")))[0]
        self.assertFalse(failed["cleanup_confirmed"])
        self.assertEqual(failed["resources"][0]["state"], "intent")
        single = DevelopmentJournal(replace(self.settings, max_concurrent_jobs=1))
        with self.assertRaisesRegex(JournalConflict, "concurrency_limit"):
            single.claim("new-request", "b" * 64, {})
        retry = Mock()
        fixed = self.journal.recover(cleanup_container=retry)[0]
        self.assertTrue(fixed["cleanup_confirmed"])
        self.assertEqual(fixed["status"], "interrupted")
        retry.assert_called_once()

    def test_interrupted_marker_write_is_cleaned_only_while_folder_is_empty(self):
        row = self.claim()
        ownership = self.journal.resource(row["id"], row["generation"], "checkout", row["id"], {})
        path = self.journal.checkout_path(row["id"])
        path.mkdir()
        (path / ".pda-owner").write_text(ownership[:5], encoding="ascii")
        self.journal.cleanup_checkout(row["id"], ownership)
        self.assertFalse(path.exists())
        path.mkdir()
        (path / ".pda-owner").write_text(ownership[:5], encoding="ascii")
        (path / "do-not-delete.txt").write_text("preserve")
        with self.assertRaises(JournalError):
            self.journal.cleanup_checkout(row["id"], ownership)
        self.assertTrue((path / "do-not-delete.txt").exists())

    def test_symlink_inside_owned_checkout_never_causes_outside_deletion(self):
        row = self.claim()
        ownership = self.journal.resource(row["id"], row["generation"], "checkout", row["id"], {})
        path = self.journal.checkout_path(row["id"])
        path.mkdir()
        (path / ".pda-owner").write_text(ownership, encoding="ascii")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("private")
        link = path / "jump"
        link.symlink_to(outside, target_is_directory=True)
        try:
            with self.assertRaises(JournalError):
                self.journal.cleanup_checkout(row["id"], ownership)
            self.assertEqual((outside / "keep.txt").read_text(), "private")
        finally:
            link.unlink()

    def test_partial_logs_are_redacted_before_storage(self):
        self.journal.redactor = SecretRedactor({"TEST_SECRET": "fixture-private-value"})
        row = self.claim()
        self.journal.phase(row["id"], row["generation"], "final", "digest")
        self.journal.output(row["id"], row["generation"], "fixture-private-value", "")
        encoded = json.dumps(DevelopmentJournal(self.settings).get(row["id"]))
        self.assertNotIn("fixture-private-value", encoded)
        self.assertIn("[REDACTED]", encoded)

    def test_failed_dispatch_without_receipt_retains_partial_output(self):
        row = self.claim()
        self.journal.phase(row["id"], row["generation"], "final", "digest")
        self.journal.output(row["id"], row["generation"], "partial output before transport failure", "")
        self.journal.checkpoint(row["id"], row["generation"], {"status": "failed", "checks": [], "reason": "transport_failed"}, finished=True)
        report = DevelopmentJournal(self.settings).get(row["id"])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["in_flight"]["state"], "uncertain")
        self.assertIn("partial output", report["in_flight"]["stdout"])
