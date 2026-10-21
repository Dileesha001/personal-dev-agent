import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from personal_dev_agent.config import Settings
from personal_dev_agent.worker import WorkerError, WorkerResult
from personal_dev_agent.worker.development import DevelopmentService, DevelopmentError, FileEdit, content_digest, _git
from personal_dev_agent.worker.docker import _archive_files


SLUG = 'def make_slug(text):\n    return text.lower().replace(" ", "-")\n'
FIXED = 'def make_slug(text):\n    return "-".join(text.lower().split())\n'
TEST = 'import unittest\nfrom slug import make_slug\nclass Basic(unittest.TestCase):\n def test_simple(self):\n  self.assertEqual(make_slug("Hello World"), "hello-world")\n'
REGRESSION = TEST + '\nclass Regression(unittest.TestCase):\n def test_whitespace(self):\n  self.assertEqual(make_slug("  Hello   World  "), "hello-world")\n'


def fixture(root):
    hooks = root / "empty-hooks"
    hooks.mkdir()
    _git(root, hooks, "init")
    (root / "tests").mkdir()
    (root / "slug.py").write_text(SLUG, encoding="utf-8", newline="")
    (root / "tests/test_slug.py").write_text(TEST, encoding="utf-8", newline="")
    (root / "untouched.txt").write_text("keep this", encoding="utf-8")
    _git(root, hooks, "add", "slug.py", "tests/test_slug.py", "untouched.txt")
    _git(root, hooks, "commit", "-m", "Fixture")
    return _git(root, hooks, "rev-parse", "HEAD").decode().strip(), hooks


class FakeChecks:
    def __init__(self, statuses=("completed", "completed"), mutate=None):
        self.statuses = iter(statuses)
        self.calls = []
        self.mutate = mutate

    def run_checks(self, files, *, cancel=None):
        self.calls.append(dict(files))
        status = next(self.statuses)
        returned = dict(files)
        if self.mutate:
            returned.update(self.mutate)
        return WorkerResult(status, 0 if status == "completed" else 1, "bounded log", "Ran 1 test in 0.001s\n", "container-fixture",
                            "sha256:" + "a" * 64, True, files_json=json.dumps(returned))


class DevelopmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.base, self.hooks = fixture(self.root)
        self.worker = FakeChecks()
        self.settings = Settings(workspace=self.root, repositories=frozenset({"owner/sandbox"}))

    def run_job(self, **changes):
        arguments = dict(repository="owner/sandbox", base_sha=self.base,
                         read_paths=("slug.py", "tests/test_slug.py"),
                         write_paths=frozenset({"slug.py", "tests/test_slug.py"}),
                         edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),))
        arguments.update(changes)
        return DevelopmentService(self.settings, self.worker).run(**arguments).report

    def test_real_git_branch_commit_and_diff_preserve_dirty_source_and_index(self):
        (self.root / "slug.py").write_text("user working tree edit", encoding="utf-8")
        _git(self.root, self.hooks, "add", "slug.py")
        before = _git(self.root, self.hooks, "status", "--porcelain=v1")
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["publication"], "not_published")
        self.assertTrue(result["checkout_cleaned"])
        self.assertEqual(len(result["commit_sha"]), len(self.base))
        self.assertIn('-    return text.lower().replace(" ", "-")', result["diff"])
        self.assertEqual([item["path"] for item in result["changed_files"]], ["slug.py"])
        self.assertEqual(self.worker.calls[0]["slug.py"], SLUG)
        self.assertEqual((self.root / "slug.py").read_text(), "user working tree edit")
        self.assertEqual(_git(self.root, self.hooks, "status", "--porcelain=v1"), before)
        self.assertEqual(_git(self.root, self.hooks, "rev-parse", "HEAD").decode().strip(), self.base)
        self.assertNotIn(result["branch"].encode(), _git(self.root, self.hooks, "branch", "--list"))

    def test_baseline_regression_and_final_are_distinct_receipts(self):
        self.worker = FakeChecks(("completed", "failed", "completed"))
        result = self.run_job(regression_edits=(FileEdit("tests/test_slug.py", content_digest(TEST), REGRESSION),))
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual([check["phase"] for check in result["checks"]], ["baseline", "regression", "final"])
        self.assertEqual([check["exit_code"] for check in result["checks"]], [0, 1, 0])
        self.assertNotEqual(result["checks"][0]["source_digest"], result["checks"][1]["source_digest"])

    def test_stale_outside_scope_and_test_removal_are_blocked_before_checks(self):
        bad_edits = [(FileEdit("slug.py", "0" * 64, FIXED),),
                     (FileEdit("untouched.txt", content_digest("keep this"), "overwrite"),),
                     (FileEdit("tests/test_slug.py", content_digest(TEST), ""),),
                     (FileEdit("tests/test_slug.py", content_digest(TEST), None),)]
        for edits in bad_edits:
            with self.subTest(edits=edits):
                result = self.run_job(edits=edits)
                self.assertEqual(result["status"], "blocked")
                self.assertTrue(result["checkout_cleaned"])
                self.assertIsNone(result["commit_sha"])
        self.assertEqual(self.worker.calls, [])

    def test_existing_unselected_file_cannot_be_overwritten_as_new(self):
        result = self.run_job(write_paths=frozenset({"untouched.txt"}),
                              edits=(FileEdit("untouched.txt", None, "overwrite"),))
        self.assertEqual(result["reason"], "existing_edit_targets_must_be_selected")
        self.assertEqual(self.worker.calls, [])

    def test_failed_baseline_and_final_keep_logs_and_never_make_commit(self):
        for statuses, phase in ((("failed",), "baseline"), (("completed", "failed"), "final")):
            self.worker = FakeChecks(statuses)
            result = self.run_job()
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["reason"], phase + "_checks_failed")
            self.assertIn("bounded log", result["checks"][-1]["stdout"])
            self.assertIsNone(result["commit_sha"])

    def test_unexpected_test_writes_block_patch(self):
        self.worker = FakeChecks(mutate={"outside.py": "unreviewed"})
        result = self.run_job()
        self.assertEqual(result["reason"], "check_workspace_changed_or_artifacts_rejected")
        self.assertIsNone(result["commit_sha"])
        self.assertEqual(len(result["checks"]), 1)

    def test_regression_must_fail_and_only_change_tests(self):
        result = self.run_job(regression_edits=(FileEdit("tests/test_slug.py", content_digest(TEST), REGRESSION),))
        self.assertEqual(result["reason"], "regression_not_observed")
        self.worker = FakeChecks()
        result = self.run_job(regression_edits=(FileEdit("slug.py", content_digest(SLUG), FIXED),))
        self.assertEqual(result["reason"], "regression_must_only_add_tests")
        self.assertEqual(self.worker.calls, [])

    def test_scope_and_exact_commit_are_required(self):
        for change in ({"repository": "other/repo"}, {"base_sha": "HEAD"}, {"read_paths": (".env",)},
                       {"read_paths": ("../outside",)}, {"write_paths": frozenset({".git/config"})}):
            with self.subTest(change=change), self.assertRaises(DevelopmentError):
                self.run_job(**change)

    def test_add_delete_operations_keep_unselected_base_tree(self):
        self.worker = FakeChecks()
        result = self.run_job(edits=(FileEdit("slug.py", content_digest(SLUG), None), FileEdit("new.py", None, "# new\n")),
                              write_paths=frozenset({"slug.py", "new.py"}))
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual({item["change"] for item in result["changed_files"]}, {"added", "deleted"})
        self.assertNotIn("untouched.txt", result["diff"])
        self.assertTrue((self.root / "slug.py").exists())

    def test_source_hook_and_filter_are_not_executed(self):
        marker = self.root / "MUST-NOT-EXIST"
        hook = self.root / ".git/hooks/post-checkout"
        hook.write_text("#!/bin/sh\ntouch '" + str(marker).replace("\\", "/") + "'\n", encoding="utf-8")
        result = self.run_job()
        self.assertEqual(result["status"], "completed", result)
        self.assertFalse(marker.exists())

    def test_zero_test_run_cannot_establish_success(self):
        class ZeroTests(FakeChecks):
            def run_checks(self, files, *, cancel=None):
                from dataclasses import replace
                return replace(super().run_checks(files, cancel=cancel), stderr="Ran 0 tests in 0.000s\nOK\n")
        self.worker = ZeroTests()
        result = self.run_job()
        self.assertEqual(result["reason"], "missing_or_reduced_test_coverage")
        self.assertIsNone(result["commit_sha"])

    def test_stopped_check_is_failed_with_its_logs_not_a_scope_success(self):
        self.worker = FakeChecks(("timeout",))
        result = self.run_job()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["reason"], "baseline_checks_failed")
        self.assertIn("bounded log", result["checks"][0]["stdout"])
        self.assertIsNone(result["commit_sha"])

    def test_external_git_object_stores_are_not_cloned(self):
        (self.root / ".git/objects/info/alternates").write_text("/outside/private/objects\n", encoding="utf-8")
        result = self.run_job()
        self.assertEqual(result["reason"], "external_git_store_denied")
        self.assertEqual(self.worker.calls, [])

    def test_tracked_symlink_is_never_materialized_on_host_or_worker(self):
        object_id = _git(self.root, self.hooks, "hash-object", "-w", "--stdin", data=b"../../private").decode().strip()
        _git(self.root, self.hooks, "update-index", "--cacheinfo", "120000," + object_id + ",slug.py")
        _git(self.root, self.hooks, "commit", "-m", "Tracked link")
        self.base = _git(self.root, self.hooks, "rev-parse", "HEAD").decode().strip()
        result = self.run_job()
        self.assertEqual(result["reason"], "unsupported_checkout_entry")
        self.assertEqual(self.worker.calls, [])


class ArtifactTests(unittest.TestCase):
    def archive(self, entries):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w") as archive:
            for name, kind, data in entries:
                entry = tarfile.TarInfo(name)
                entry.type = kind
                entry.size = len(data) if kind == tarfile.REGTYPE else 0
                entry.linkname = "/etc/passwd" if kind in {tarfile.SYMTYPE, tarfile.LNKTYPE} else ""
                archive.addfile(entry, io.BytesIO(data) if kind == tarfile.REGTYPE else None)
        return output.getvalue()

    def test_regular_utf8_artifacts_are_data_and_links_traversal_are_rejected(self):
        raw = self.archive([("./", tarfile.DIRTYPE, b""), ("./a.py", tarfile.REGTYPE, b"print(1)\n")])
        self.assertEqual(_archive_files(raw), {"a.py": "print(1)\n"})
        for name, kind, data in [("a", tarfile.SYMTYPE, b""), ("a", tarfile.LNKTYPE, b""),
                                  ("../outside", tarfile.REGTYPE, b"x"), (".env", tarfile.REGTYPE, b"x"),
                                  ("a", tarfile.FIFOTYPE, b""), ("a", tarfile.REGTYPE, b"\xff")]:
            with self.subTest(name=name, kind=kind), self.assertRaises(WorkerError):
                _archive_files(self.archive([(name, kind, data)]))

    def test_duplicate_oversize_and_corrupt_archives_are_rejected(self):
        for raw in (b"not a tar", self.archive([("a", tarfile.REGTYPE, b"x" * 65537)]),
                    self.archive([("a", tarfile.REGTYPE, b"1"), ("a", tarfile.REGTYPE, b"2")])):
            with self.assertRaises(WorkerError):
                _archive_files(raw)
