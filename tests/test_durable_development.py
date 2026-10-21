import threading
import unittest
from unittest.mock import Mock, patch
import json

import test_development as fixtures
from personal_dev_agent.worker import WorkerLimits
from personal_dev_agent.worker.development import FileEdit, content_digest
from personal_dev_agent.worker.journal import JournalError, JournalConflict
from personal_dev_agent.worker.recovery import DurableDevelopmentService
from personal_dev_agent.worker import DockerWorker


SLUG, FIXED = fixtures.SLUG, fixtures.FIXED


class FakeDurableChecks(fixtures.FakeChecks):
    image_id = "sha256:" + "a" * 64
    context = "desktop-linux"
    limits = WorkerLimits()


class DurableDevelopmentTests(unittest.TestCase):
    setUp = fixtures.DevelopmentTests.setUp
    def plan(self):
        return dict(repository="owner/sandbox", base_sha=self.base,
                    read_paths=("slug.py", "tests/test_slug.py"), write_paths=frozenset({"slug.py"}),
                    edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),))

    def test_durable_completed_retry_and_reopen_do_not_reexecute(self):
        worker = FakeDurableChecks()
        service = DurableDevelopmentService(self.settings, worker)
        first = service.submit(request_id="once", **self.plan()).report
        self.assertEqual(first["status"], "completed", first)
        self.assertTrue(first["cleanup_confirmed"])
        with patch("personal_dev_agent.worker.recovery.DevelopmentService.run", side_effect=AssertionError("replayed")):
            second = DurableDevelopmentService(self.settings, worker).submit(request_id="once", **self.plan()).report
        self.assertEqual(first["job_id"], second["job_id"])
        self.assertEqual(len(first["events"]), len(second["events"]))
        self.assertEqual(len(worker.calls), 2)
        self.assertFalse(service.journal.checkout_path(first["job_id"]).exists())

    def test_changed_retry_is_rejected_before_any_new_execution(self):
        worker = FakeDurableChecks()
        service = DurableDevelopmentService(self.settings, worker)
        service.submit(request_id="once", **self.plan())
        changed = {**self.plan(), "edits": (FileEdit("slug.py", content_digest(SLUG), FIXED + "# changed\n"),)}
        with self.assertRaises(JournalConflict):
            service.submit(request_id="once", **changed)
        self.assertEqual(len(worker.calls), 2)

    def test_cancel_between_phases_preserves_baseline_and_dispatches_no_final(self):
        cancel = threading.Event()
        class CancellingChecks(FakeDurableChecks):
            def run_checks(self, files, *, cancel=None):
                receipt = super().run_checks(files, cancel=cancel)
                outer_cancel.set()
                return receipt
        outer_cancel = cancel
        worker = CancellingChecks()
        service = DurableDevelopmentService(self.settings, worker)
        report = service.submit(request_id="cancel-between", cancel=cancel, **self.plan()).report
        self.assertEqual(report["status"], "cancelled", report)
        self.assertTrue(report["cleanup_confirmed"])
        self.assertEqual(len(report["checks"]), 1)
        self.assertEqual(len(worker.calls), 1)

    def test_invalid_scope_is_not_claimed_and_changed_runtime_is_not_cleaned(self):
        service = DurableDevelopmentService(self.settings, FakeDurableChecks())
        with self.assertRaises(JournalError):
            service.submit(request_id="invalid", **{**self.plan(), "read_paths": (".env",)})
        self.assertEqual(service.journal.list(), [])
        resource = {"name": "pda-worker-" + "b" * 32, "ownership": "c" * 32,
                    "metadata_json": json.dumps({"image_id": "sha256:" + "a" * 64, "context": "desktop-linux",
                        "endpoint": "npipe:////./pipe/dockerDesktopLinuxEngine", "runtime_id": "original-engine"})}
        worker = Mock()
        worker.context = "desktop-linux"
        worker._json.side_effect = [[{"Endpoints": {"docker": {"Host": "npipe:////./pipe/dockerDesktopLinuxEngine"}}}], "different-engine"]
        with patch("personal_dev_agent.worker.recovery.DockerWorker", return_value=worker), \
                self.assertRaisesRegex(JournalError, "runtime_identity_changed"):
            service._cleanup_container("a" * 32, resource)
        worker._command.assert_not_called()

    def test_storage_failure_before_claim_or_container_intent_prevents_dispatch(self):
        service = DurableDevelopmentService(self.settings, FakeDurableChecks())
        with patch.object(service.journal, "claim", side_effect=JournalError("storage_unavailable")), \
                patch("personal_dev_agent.worker.recovery.DevelopmentService.run") as execute, self.assertRaises(JournalError):
            service.submit(request_id="unavailable", **self.plan())
        execute.assert_not_called()
        observer = Mock()
        observer.container_intent.side_effect = JournalError("storage_unavailable")
        worker = DockerWorker("sha256:" + "a" * 64)
        config = {"Labels": {"personal-dev-agent.worker.version": "2"}, "_runtime_id": "engine", "_runtime_endpoint": "unix:///local"}
        with patch.object(worker, "_preflight", return_value=config), patch.object(worker, "_command") as control, \
                self.assertRaises(JournalError):
            worker.run_checks({"tests/test_basic.py": "# test fixture"}, observer=observer)
        control.assert_not_called()
