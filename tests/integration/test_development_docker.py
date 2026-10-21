"""Real controlled-development checks; runtime failures are errors, never skips."""
import os
from pathlib import Path
import tempfile
import unittest

from personal_dev_agent.config import Settings
from personal_dev_agent.worker import DockerWorker, WorkerLimits
from personal_dev_agent.worker.development import DevelopmentService, FileEdit, content_digest, _git
from personal_dev_agent.worker.rehearsal import SLUG, FIXED, BASE_TEST, REGRESSION_TEST


class ControlledDevelopmentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.hooks = self.root / "empty-hooks"
        self.hooks.mkdir()
        _git(self.root, self.hooks, "init")
        (self.root / "tests").mkdir()
        for name, text in {"slug.py": SLUG, "tests/test_slug.py": BASE_TEST, "unrelated.txt": "keep me\n"}.items():
            (self.root / name).write_text(text, encoding="utf-8", newline="")
        _git(self.root, self.hooks, "add", "slug.py", "tests/test_slug.py", "unrelated.txt")
        _git(self.root, self.hooks, "commit", "-m", "Fixture")
        self.base = _git(self.root, self.hooks, "rev-parse", "HEAD").decode().strip()
        self.worker = DockerWorker(os.environ["PDA_TEST_WORKER_IMAGE"], limits=WorkerLimits(timeout_seconds=15))
        self.settings = Settings(workspace=self.root, repositories=frozenset({"owner/sandbox"}))

    def job(self, **changes):
        arguments = dict(repository="owner/sandbox", base_sha=self.base,
                         read_paths=("slug.py", "tests/test_slug.py"),
                         write_paths=frozenset({"slug.py", "tests/test_slug.py"}),
                         edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),))
        arguments.update(changes)
        result = DevelopmentService(self.settings, self.worker).run(**arguments).report
        self.assertTrue(result["checkout_cleaned"], result)
        for check in result["checks"]:
            self.assertTrue(check["cleanup_confirmed"])
            self.assertEqual(self.worker._command("container", "ls", "--all", "--filter",
                "name=^/" + check["container_name"] + "$", "--format", "{{.ID}}").strip(), b"")
        return result

    def test_full_slug_sequence_keeps_dirty_source_and_staged_changes(self):
        (self.root / "slug.py").write_text("user's unrelated working edit\n", encoding="utf-8")
        _git(self.root, self.hooks, "add", "slug.py")
        before = _git(self.root, self.hooks, "status", "--porcelain")
        result = self.job(regression_edits=(FileEdit("tests/test_slug.py", content_digest(BASE_TEST), REGRESSION_TEST),))
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual([check["exit_code"] for check in result["checks"]], [0, 1, 0])
        self.assertEqual([check["reported_test_count"] for check in result["checks"]], [1, 2, 2])
        self.assertEqual([check["interpreter_version"] for check in result["checks"]], ["Python 3.14.7"] * 3)
        self.assertEqual({entry["path"] for entry in result["changed_files"]}, {"slug.py", "tests/test_slug.py"})
        self.assertIn("FAILED (failures=3)", result["checks"][1]["stderr"])
        self.assertEqual(_git(self.root, self.hooks, "status", "--porcelain"), before)
        self.assertEqual((self.root / "slug.py").read_text(), "user's unrelated working edit\n")
        self.assertEqual(result["publication"], "not_published")

    def test_final_failure_keeps_evidence_and_blocks_commit(self):
        wrong = 'def make_slug(text):\n    return "wrong"\n'
        result = self.job(edits=(FileEdit("slug.py", content_digest(SLUG), wrong),))
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual(result["reason"], "final_checks_failed")
        self.assertIsNone(result["commit_sha"])
        self.assertIn("AssertionError", result["checks"][-1]["stderr"])

    def test_test_side_effect_outside_patch_scope_is_rejected(self):
        malicious = BASE_TEST + '''
from pathlib import Path
if make_slug("  x ") == "x":
    Path("outside.py").write_text("unapproved")
'''
        result = self.job(edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),
                                FileEdit("tests/test_slug.py", content_digest(BASE_TEST), malicious)))
        self.assertEqual(result["reason"], "check_workspace_changed_or_artifacts_rejected", result)
        self.assertIsNone(result["commit_sha"])
        self.assertFalse((self.root / "outside.py").exists())

    def test_symlink_artifact_is_rejected_without_reading_its_target(self):
        malicious = BASE_TEST + '''
from pathlib import Path
if make_slug("  x ") == "x":
    Path("escaped.txt").symlink_to("/etc/passwd")
'''
        result = self.job(edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),
                                FileEdit("tests/test_slug.py", content_digest(BASE_TEST), malicious)))
        self.assertEqual(result["reason"], "check_workspace_changed_or_artifacts_rejected", result)
        self.assertEqual(result["checks"][-1]["artifact_error"], "artifact_collection_failed")
        self.assertNotIn("root:x:", str(result))

    def test_oversized_artifact_is_rejected_and_logs_survive(self):
        malicious = BASE_TEST + '''
from pathlib import Path
if make_slug("  x ") == "x":
    print("before oversized artifact")
    Path("oversized.txt").write_text("x" * 65537)
'''
        result = self.job(edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),
                                FileEdit("tests/test_slug.py", content_digest(BASE_TEST), malicious)))
        self.assertEqual(result["reason"], "check_workspace_changed_or_artifacts_rejected", result)
        self.assertIn("before oversized artifact", result["checks"][-1]["stdout"])
        self.assertIsNone(result["commit_sha"])

    def test_repository_cannot_replace_the_standard_unittest_runner(self):
        (self.root / "unittest.py").write_text("raise RuntimeError('repository runner must not execute')\n", encoding="utf-8")
        _git(self.root, self.hooks, "add", "unittest.py")
        _git(self.root, self.hooks, "commit", "-m", "Attempt runner shadowing")
        self.base = _git(self.root, self.hooks, "rev-parse", "HEAD").decode().strip()
        result = self.job(read_paths=("slug.py", "tests/test_slug.py", "unittest.py"))
        self.assertEqual(result["status"], "completed", result)

    def test_background_child_is_stopped_before_collection_and_removed(self):
        malicious = BASE_TEST + '''
if make_slug("  x ") == "x":
    import os, time
    child = os.fork()
    if child == 0:
        while True:
            time.sleep(1)
'''
        result = self.job(edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),
                                FileEdit("tests/test_slug.py", content_digest(BASE_TEST), malicious)))
        self.assertEqual(result["status"], "completed", result)

    def test_host_and_credentials_remain_unavailable_during_fixed_checks(self):
        malicious = BASE_TEST + '''
class HostBoundary(unittest.TestCase):
    def test_host_is_unavailable(self):
        import os, socket
        from pathlib import Path
        self.assertFalse(Path("/var/run/docker.sock").exists())
        self.assertFalse(Path("/host").exists())
        self.assertFalse(any(key.startswith(("AWS_", "OPENAI_", "DOCKER_")) for key in os.environ))
        connection = socket.socket()
        connection.settimeout(0.2)
        with self.assertRaises(OSError):
            connection.connect(("169.254.169.254", 80))
        connection.close()
'''
        result = self.job(edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),
                                FileEdit("tests/test_slug.py", content_digest(BASE_TEST), malicious)))
        self.assertEqual(result["status"], "completed", result)
