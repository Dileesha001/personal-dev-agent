"""Real cross-process cancellation, controller loss and exact owned cleanup."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from personal_dev_agent.config import Settings
from personal_dev_agent.worker import DockerWorker, WorkerLimits
from personal_dev_agent.worker.development import FileEdit, content_digest, _git
from personal_dev_agent.worker.journal import JournalConflict
from personal_dev_agent.worker.recovery import DurableDevelopmentService
from personal_dev_agent.worker.rehearsal import SLUG, FIXED, BASE_TEST


WAITING_TEST = BASE_TEST + '''
if make_slug("  x ") == "x":
    import time
    print("T14_PARTIAL_EVIDENCE_READY", flush=True)
    time.sleep(120)
'''


class DurableRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.hooks = self.root / "empty-hooks"
        self.hooks.mkdir()
        _git(self.root, self.hooks, "init")
        (self.root / "tests").mkdir()
        for name, text in {"slug.py": SLUG, "tests/test_slug.py": BASE_TEST, "unrelated.txt": "preserve"}.items():
            (self.root / name).write_text(text, encoding="utf-8", newline="")
        _git(self.root, self.hooks, "add", "slug.py", "tests/test_slug.py", "unrelated.txt")
        _git(self.root, self.hooks, "commit", "-m", "Recovery fixture")
        self.base = _git(self.root, self.hooks, "rev-parse", "HEAD").decode().strip()
        self.image = os.environ["PDA_TEST_WORKER_IMAGE"]
        self.settings = Settings(workspace=self.root, repositories=frozenset({"owner/sandbox"}))
        self.worker = DockerWorker(self.image, limits=WorkerLimits(timeout_seconds=60))
        self.service = DurableDevelopmentService(self.settings, self.worker)
        self.plan = dict(repository="owner/sandbox", base_sha=self.base,
                         read_paths=("slug.py", "tests/test_slug.py"),
                         write_paths=frozenset({"slug.py", "tests/test_slug.py"}),
                         edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),
                                FileEdit("tests/test_slug.py", content_digest(BASE_TEST), WAITING_TEST)))

    def start(self, request_id):
        project = Path(__file__).resolve().parents[2]
        driver = self.root / "driver.py"
        driver.write_text("from pathlib import Path\nimport sys\nsys.path.insert(0," + repr(str(project)) + ")\n"
            "from personal_dev_agent.config import Settings\n"
            "from personal_dev_agent.worker import DockerWorker,WorkerLimits\n"
            "from personal_dev_agent.worker.development import FileEdit\n"
            "from personal_dev_agent.worker.recovery import DurableDevelopmentService\n"
            "settings=Settings(workspace=Path(" + repr(str(self.root)) + "),repositories=frozenset({'owner/sandbox'}))\n"
            "worker=DockerWorker(" + repr(self.image) + ",limits=WorkerLimits(timeout_seconds=60))\n"
            "service=DurableDevelopmentService(settings,worker)\n"
            "report=service.submit(request_id=" + repr(request_id) + ",**" + repr(self.plan) + ").report\n"
            "print(report['status'])\n", encoding="utf-8")
        process = subprocess.Popen([sys.executable, str(driver)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(self.stop_driver, process)
        deadline = time.monotonic() + 45
        report = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail("controller stopped before test marker: " + process.stderr.read().decode(errors="replace"))
            try:
                report = self.service.journal.find(request_id)
                if "T14_PARTIAL_EVIDENCE_READY" in report.get("in_flight", {}).get("stdout", ""):
                    return process, report
            except ValueError:
                pass
            time.sleep(0.05)
        self.fail("worker did not reach journaled final phase: " + str(report))

    def stop_driver(self, process):
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        process.stderr.close()
        self.service.recover()

    def assert_clean(self, report):
        self.assertTrue(report["cleanup_confirmed"], report)
        self.assertTrue(all(resource["state"] == "cleaned" for resource in report["resources"]))
        self.assertFalse(self.service.journal.checkout_path(report["job_id"]).exists())
        for resource in report["resources"]:
            if resource["kind"] == "container":
                self.assertEqual(self.worker._command("container", "ls", "--all", "--filter",
                    "name=^/" + resource["name"] + "$", "--format", "{{.ID}}").strip(), b"")

    def save_evidence(self, name, value):
        target = os.environ.get("PDA_T14_EVIDENCE_DIR")
        if target:
            directory = Path(target)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / name).write_text(json.dumps(value, indent=2), encoding="utf-8")

    def test_cross_process_cancel_and_concurrent_retry_do_not_duplicate_execution(self):
        driver, active = self.start("cancel-and-retry")
        cached = self.service.submit(request_id="cancel-and-retry", **self.plan).report
        self.assertEqual(cached["job_id"], active["job_id"])
        self.assertEqual(sum(event["kind"] == "phase_dispatch_intent" for event in cached["events"]), 2)
        started = time.monotonic()
        self.service.cancel(active["job_id"])
        driver.wait(timeout=20)
        self.assertLess(time.monotonic() - started, 20)
        report = self.service.get(active["job_id"]).report
        self.assertEqual(report["status"], "cancelled", report)
        self.assertEqual(report["checks"][0]["exit_code"], 0)
        self.assertIn("T14_PARTIAL_EVIDENCE_READY", str(report))
        self.assert_clean(report)
        again = self.service.submit(request_id="cancel-and-retry", **self.plan).report
        self.assertEqual(len(again["events"]), len(report["events"]))
        self.save_evidence("t14-cancel-and-retry.json", {"scenario": "cross_process_cancel_and_retry", "report": report,
            "cached_retry_same_job": again["job_id"] == report["job_id"], "retry_added_events": len(again["events"]) - len(report["events"])})

    def test_killed_controller_recovers_saved_evidence_without_replaying_phase(self):
        driver, active = self.start("crash-and-retry")
        driver.kill()
        driver.wait(timeout=5)
        reopened = DurableDevelopmentService(self.settings, self.worker)
        deadline = time.monotonic() + 5
        results = []
        while not results and time.monotonic() < deadline:
            results = reopened.recover()
            if not results:
                time.sleep(0.05)
        self.assertTrue(results, reopened.get(active["job_id"]).report)
        recovered = results[0]
        self.assertEqual(recovered["status"], "interrupted", recovered)
        self.assertEqual(recovered["in_flight"]["state"], "uncertain")
        self.assertFalse(recovered["in_flight"]["outcome_verified"])
        self.assertIn("T14_PARTIAL_EVIDENCE_READY", recovered["in_flight"]["stdout"])
        self.assertEqual(len(recovered["checks"]), 1)
        self.assert_clean(recovered)
        cached = reopened.submit(request_id="crash-and-retry", **self.plan).report
        self.assertEqual(cached["status"], "interrupted")
        self.assertEqual(len(cached["events"]), len(recovered["events"]))
        changed = {**self.plan, "edits": (FileEdit("slug.py", content_digest(SLUG), FIXED + "# changed\n"),)}
        with self.assertRaises(JournalConflict):
            reopened.submit(request_id="crash-and-retry", **changed)
        self.save_evidence("t14-controller-recovery.json", {"scenario": "controller_killed_during_final_check", "report": recovered,
            "cached_retry_same_job": cached["job_id"] == recovered["job_id"], "retry_added_events": len(cached["events"]) - len(recovered["events"])})

    def test_recovery_refuses_same_name_container_without_ownership_labels(self):
        row, _ = self.service.journal.claim("mismatched-container", "a" * 64, {})
        name = "pda-worker-" + uuid.uuid4().hex
        self.service.journal.resource(row["id"], row["generation"], "container", name,
                                      {"image_id": self.image, "context": self.worker.context,
                                       "runtime_id": self.worker._json("info", "--format", "{{json .ID}}"),
                                       "endpoint": self.worker._json("context", "inspect", self.worker.context)[0]["Endpoints"]["docker"]["Host"]})
        self.worker._command(*self.worker._create_args(name))
        try:
            with self.service.journal._db() as db:
                db.execute("UPDATE runs SET controller_start='dead-controller' WHERE id=?", (row["id"],))
            recovered = self.service.recover()[0]
            self.assertFalse(recovered["cleanup_confirmed"])
            self.assertEqual(recovered["recovery_errors"], ["container_cleanup_unconfirmed"])
            self.assertTrue(self.worker._command("container", "ls", "--all", "--filter", "name=^/" + name + "$",
                                                "--format", "{{.ID}}").strip())
        finally:
            self.worker._command("container", "rm", "--force", name)
            self.service.recover()
