"""Offline publication, exact approvals and interruption checks. No live writes."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import subprocess

from test_github_auth import APP, REPO
import test_github_auth as auth_fixtures
from test_github_reads import ReadAPI, TEXT, BLOB, REVISION
from personal_dev_agent.config import Settings
from personal_dev_agent.github.auth import AppCredential, GitHubError, REPOSITORY, READ_PERMISSIONS, WRITE_PERMISSIONS
from personal_dev_agent.github.reader import APP_ID, PREFIX, RepositoryReader
from personal_dev_agent.github.publication_live import PublicationService, digest, expected_commit

TREE = "c" * 40
BASE_TREE = "d" * 40


class PublishAPI(ReadAPI):
    def __init__(self, permissions=WRITE_PERMISSIONS):
        super().__init__()
        self.app["permissions"] = dict(permissions)
        self.installations[0]["permissions"] = dict(permissions)
        self.token_permissions = dict(permissions)
        self.refs = {"main": REVISION}
        self.objects = {}
        self.pulls = []
        self.plan = None
        self.lose = None
        self.before_post = None

    def request(self, method, path, bearer=None, body=None):
        if path.startswith(PREFIX + "/git/ref/heads/"):
            self.calls.append((method, path, bearer, body))
            name = path.split("/heads/", 1)[1]
            if name not in self.refs:
                raise GitHubError("github_http_404")
            return {"ref": "refs/heads/" + name, "object": {"type": "commit", "sha": self.refs[name]}}
        if method == "POST" and path.startswith(PREFIX):
            self.calls.append((method, path, bearer, copy.deepcopy(body)))
            if self.before_post:
                self.before_post(path)
            if path.endswith("/git/trees"):
                result = {"sha": TREE, "truncated": False, "tree": []}
                self.objects[PREFIX + "/git/trees/" + TREE] = result
            elif path.endswith("/git/commits"):
                result = {"sha": self.plan["commit_sha"], "tree": {"sha": TREE},
                          "parents": [{"sha": REVISION}], "message": body["message"]}
                self.objects[PREFIX + "/git/commits/" + result["sha"]] = result
            elif path.endswith("/git/refs"):
                self.refs[body["ref"].split("/heads/", 1)[1]] = body["sha"]
                result = {}
            elif path.endswith("/pulls"):
                result = {**copy.deepcopy(body), "number": 2, "html_url": "https://github.com/" + REPOSITORY + "/pull/2",
                          "state": "open", "base": {"repo": copy.deepcopy(REPO), "ref": "main", "sha": REVISION},
                          "head": {"repo": copy.deepcopy(REPO), "ref": self.plan["head_branch"], "sha": self.plan["commit_sha"]}}
                self.pulls.append(result)
            else:
                raise AssertionError(path)
            if self.lose == path:
                self.lose = None
                raise GitHubError("github_transport_failed")
            return result
        if path.startswith(PREFIX + "/pulls?state=all&head="):
            self.calls.append((method, path, bearer, body))
            return copy.deepcopy(self.pulls)
        if path == PREFIX + "/pulls/2":
            self.calls.append((method, path, bearer, body))
            return copy.deepcopy(self.pulls[0])
        if path == PREFIX + "/git/commits/" + REVISION:
            self.calls.append((method, path, bearer, body))
            return {"sha": REVISION, "tree": {"sha": BASE_TREE}}
        if path == PREFIX + "/git/trees/" + BASE_TREE + "?recursive=1":
            self.calls.append((method, path, bearer, body))
            return self.tree
        if path in self.objects:
            self.calls.append((method, path, bearer, body))
            return self.objects[path]
        if path.startswith(PREFIX + "/git/") and path not in {
                PREFIX + "/git/trees/" + REVISION, PREFIX + "/git/blobs/" + BLOB}:
            raise GitHubError("github_http_404")
        return super().request(method, path, bearer, body)


class PublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        auth_fixtures.GitHubAuthTests.setUpClass()
        cls.credential = AppCredential(APP_ID, APP["client_id"], auth_fixtures.GitHubAuthTests.pem)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.settings = Settings(workspace=Path(self.temp.name).resolve(), repositories=frozenset({REPOSITORY}))
        self.service = PublicationService(self.settings)
        self.api = PublishAPI()
        report = json.loads((Path(__file__).parents[2] / "docs/evidence/t13-slug-rehearsal.json").read_text())
        report.update(repository=REPOSITORY.lower(), base_sha=REVISION, tree_sha=TREE)
        change = report["changed_files"][0]
        change["before_sha256"] = hashlib.sha256(TEXT).hexdigest()
        report["changed_files"] = [change]
        row, _ = self.service.journal.claim("fixture", "fixture", {})
        self.job = row["id"]
        report["job_id"] = self.job
        self.service.journal.checkpoint(self.job, row["generation"], report, finished=True)

    def prepare(self):
        api = PublishAPI(READ_PERMISSIONS)
        with RepositoryReader(self.credential, api=api) as reader:
            review = self.service.prepare(self.job, reader, base_branch="main", head_branch="agent/test-job",
                title="Fix whitespace", body="Collapse repeated whitespace.", message="Fix whitespace")
        self.api.plan = review["plan"]
        self.publication = review["id"]
        return review

    def approve(self):
        review = self.prepare()
        self.service.decide(review["id"], "approved", review["digest"])
        return review

    def writes(self):
        return [(m, p, b) for m, p, _, b in self.api.calls if m == "POST" and p.startswith(PREFIX)]

    def execute(self, **kwargs):
        return self.service.execute(self.publication, self.credential, api=self.api, **kwargs)

    def test_exact_review_includes_diff_check_receipts_and_ordered_operations(self):
        review = self.prepare()
        self.assertEqual(review["decision"], "pending")
        self.assertEqual(review["digest"], digest(review["plan"]))
        self.assertIn("diff --git", review["plan"]["diff"])
        self.assertIn("regression: exit 1", review["plan"]["body"])
        self.assertEqual(review["plan"]["commit_sha"], expected_commit(review["plan"]))
        self.assertTrue(review["plan"]["draft"])
        self.assertEqual(self.writes(), [])

    def test_happy_path_creates_exact_tree_commit_unused_branch_and_draft_pr(self):
        self.approve()
        result = self.execute()
        self.assertEqual([p.removeprefix(PREFIX) for _, p, _ in self.writes()],
                         ["/git/trees", "/git/commits", "/git/refs", "/pulls"])
        self.assertEqual({s["state"] for s in result["steps"].values()}, {"succeeded"})
        self.assertEqual(result["steps"]["pull_request"]["result"]["url"], "https://github.com/" + REPOSITORY + "/pull/2")
        self.assertEqual(sum(m == "DELETE" for m, *_ in self.api.calls), 3)
        self.assertTrue(self.writes()[-1][2]["draft"])
        self.assertFalse(self.writes()[-1][2]["maintainer_can_modify"])

    def test_retry_after_success_reconciles_without_repeating_any_write(self):
        self.approve()
        self.execute()
        before = self.writes()
        self.service = PublicationService(self.settings)
        self.execute()
        self.assertEqual(self.writes(), before)
        self.assertEqual(len(self.api.pulls), 1)

    def test_every_lost_write_response_is_reconciled_after_restart_without_post_replay(self):
        for suffix in ("/git/trees", "/git/commits", "/git/refs", "/pulls"):
            with self.subTest(suffix=suffix):
                if hasattr(self, "publication"):
                    self.setUp()
                self.approve()
                self.api.lose = PREFIX + suffix
                with self.assertRaisesRegex(GitHubError, "transport_failed"):
                    self.execute()
                self.assertEqual(self.service.review(self.publication)["steps"][
                    {"/git/trees": "tree", "/git/commits": "commit", "/git/refs": "branch", "/pulls": "pull_request"}[suffix]]["state"], "uncertain")
                self.service = PublicationService(self.settings)
                self.execute()
                self.assertEqual(len(self.writes()), 4)
                self.assertEqual(len(self.api.pulls), 1)

    def test_uncertain_absent_remote_object_is_never_blindly_retried(self):
        self.approve()
        self.service._record(self.publication, "tree", {"state": "uncertain"})
        with self.assertRaises(GitHubError):
            self.execute()
        self.assertEqual(self.writes(), [])

    def test_pending_rejected_revoked_expired_and_wrong_digest_refuse_before_network(self):
        review = self.prepare()
        for decision in ("pending", "rejected", "revoked", "approved"):
            with self.service.journal._db() as db:
                db.execute("UPDATE github_publications SET decision=?,expires=? WHERE id=?",
                           (decision, time.time() - 1 if decision == "approved" else time.time() + 900, self.publication))
            with self.subTest(decision=decision), self.assertRaises(GitHubError):
                self.execute()
        self.assertEqual(self.api.calls, [])
        with self.assertRaises(GitHubError):
            self.service.decide(self.publication, "approved", "f" * 64)

    def test_base_or_branch_drift_blocks_without_writes(self):
        self.approve()
        self.api.refs["main"] = "e" * 40
        with self.assertRaisesRegex(GitHubError, "base_changed"):
            self.execute()
        self.api.refs["main"] = REVISION
        self.api.refs["agent/test-job"] = self.api.plan["commit_sha"]
        with self.assertRaisesRegex(GitHubError, "branch_collision"):
            self.execute()
        self.assertEqual(self.writes(), [])

    def test_app_permission_and_repository_selection_drift_fail_before_writes(self):
        self.approve()
        self.api.extra_selection = True
        with self.assertRaises(GitHubError):
            self.execute()
        self.api.extra_selection = False
        self.api.app["permissions"] = dict(READ_PERMISSIONS)
        with self.assertRaises(GitHubError):
            self.execute()
        self.assertEqual(self.writes(), [])

    def test_plan_tampering_and_cross_owner_are_denied(self):
        self.approve()
        other = PublicationService(self.settings, owner_id="another-owner")
        with self.assertRaisesRegex(GitHubError, "not_found"):
            other.review(self.publication)
        with self.service.journal._db() as db:
            db.execute("UPDATE github_publications SET plan=? WHERE id=?", ("{}", self.publication))
        with self.assertRaisesRegex(GitHubError, "binding_invalid"):
            self.execute()
        self.assertEqual(self.writes(), [])

    def test_durable_worker_cancellation_invalidates_approval(self):
        self.approve()
        with self.service.journal._db() as db:
            db.execute("UPDATE runs SET cancel_requested=1 WHERE id=?", (self.job,))
        with self.assertRaisesRegex(GitHubError, "not_publishable"):
            self.execute()
        self.assertEqual(self.api.calls, [])

    def test_active_controller_lock_prevents_concurrent_dispatch(self):
        self.approve()
        with self.service.journal.run_lock(self.publication) as acquired:
            self.assertTrue(acquired)
            with self.assertRaisesRegex(GitHubError, "busy"):
                self.execute()
        self.assertEqual(self.api.calls, [])

    def test_cancellation_and_revocation_between_steps_preserve_partial_evidence(self):
        self.approve()
        def revoke(path):
            if path.endswith("/git/trees"):
                self.service.decide(self.publication, "revoked", self.service.review(self.publication)["digest"])
        self.api.before_post = revoke
        with self.assertRaisesRegex(GitHubError, "approval_required_or_stale"):
            self.execute()
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual(self.service.review(self.publication)["steps"]["tree"]["state"], "succeeded")

    def test_pr_modified_outside_approved_plan_is_not_success(self):
        self.approve()
        self.execute()
        self.api.pulls[0]["draft"] = False
        with self.assertRaisesRegex(GitHubError, "pr_mismatch"):
            self.execute()
        self.assertEqual(len(self.writes()), 4)

    def test_unpublishable_or_secret_worker_evidence_is_rejected(self):
        report = self.service.journal.get(self.job)
        for field, value in (("status", "failed"), ("repository", "other/repo"), ("patch_digest", "wrong")):
            changed = {**report, field: value}
            with self.subTest(field=field), self.assertRaises(GitHubError):
                PublicationService._report(changed)
        for path in (".env", ".github/workflows/check.yml", "../escape"):
            changed = copy.deepcopy(report)
            changed["changed_files"][0]["path"] = path
            changed["write_paths"] = [path]
            with self.subTest(path=path), self.assertRaises(GitHubError):
                PublicationService._report(changed)

    def test_renewal_requires_new_digest_and_explicit_decision_without_resetting_steps(self):
        review = self.approve()
        self.api.lose = PREFIX + "/git/trees"
        with self.assertRaises(GitHubError):
            self.execute()
        renewed = self.service.renew(self.publication)
        self.assertNotEqual(review["digest"], renewed["digest"])
        self.assertEqual(renewed["decision"], "pending")
        self.assertEqual(renewed["steps"]["tree"]["state"], "uncertain")
        with self.assertRaises(GitHubError):
            self.service.decide(self.publication, "approved", review["digest"])
        self.service.decide(self.publication, "approved", renewed["digest"])
        self.execute()
        self.assertEqual(len(self.writes()), 4)
        self.assertIn("review_renewed", [e["kind"] for e in self.service.review(self.publication)["events"]])

    def test_returned_pr_url_survives_failed_followup_read(self):
        self.approve()
        original = self.api.request
        def request(method, path, bearer=None, body=None):
            if path == PREFIX + "/pulls/2":
                raise GitHubError("github_transport_failed")
            return original(method, path, bearer, body)
        with patch.object(self.api, "request", request), self.assertRaises(GitHubError):
            self.execute()
        state = self.service.review(self.publication)["steps"]["pull_request"]
        self.assertEqual(state["state"], "uncertain")
        self.assertEqual(state["returned"]["url"], "https://github.com/" + REPOSITORY + "/pull/2")
        self.execute()
        self.assertEqual(len(self.writes()), 4)

    def test_wrong_returned_tree_stops_before_commit_or_branch(self):
        self.approve()
        original = self.api.request
        def request(method, path, bearer=None, body=None):
            value = original(method, path, bearer, body)
            return {**value, "sha": "f" * 40} if method == "POST" and path.endswith("/git/trees") else value
        with patch.object(self.api, "request", request), self.assertRaisesRegex(GitHubError, "object_mismatch"):
            self.execute()
        self.assertEqual(len(self.writes()), 1)
        self.assertNotIn("agent/test-job", self.api.refs)

    def test_cancellation_and_deadline_before_dispatch_are_enforced(self):
        import threading
        self.approve()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaisesRegex(GitHubError, "cancelled"):
            self.execute(cancel=cancel)
        self.assertEqual(self.api.calls, [])

    def test_failed_token_revocation_is_not_success_and_completed_steps_are_retained(self):
        self.approve()
        original = self.api.request
        deletions = 0
        def request(method, path, bearer=None, body=None):
            nonlocal deletions
            if method == "DELETE":
                deletions += 1
                if deletions == 3:
                    raise GitHubError("github_transport_failed")
            return original(method, path, bearer, body)
        with patch.object(self.api, "request", request), self.assertRaises(GitHubError):
            self.execute()
        self.assertEqual(len(self.writes()), 4)
        self.assertEqual(self.service.review(self.publication)["steps"]["pull_request"]["state"], "succeeded")

    def test_commit_identity_matches_real_git_hash_object(self):
        plan = self.prepare()["plan"]
        timestamp = int(__import__("datetime").datetime.fromisoformat(plan["date"].replace("Z", "+00:00")).timestamp())
        raw = (f"tree {TREE}\nparent {REVISION}\n"
               f"author Personal Dev Agent <agent@localhost> {timestamp} +0000\n"
               f"committer Personal Dev Agent <agent@localhost> {timestamp} +0000\n\nFix whitespace\n").encode()
        result = subprocess.run(["git", "hash-object", "-t", "commit", "--stdin"],
                                input=raw, capture_output=True, timeout=10, check=True)
        self.assertEqual(result.stdout.decode().strip(), plan["commit_sha"])

    def test_duplicate_prepare_rejected_without_second_publication(self):
        self.prepare()
        with self.assertRaisesRegex(GitHubError, "already_has_publication"):
            self.prepare()

    def test_changed_worker_receipt_and_deleted_file_refused(self):
        report = self.service.journal.get(self.job)
        changed = copy.deepcopy(report)
        changed["checks"][-1]["exit_code"] = 1
        with self.assertRaisesRegex(GitHubError, "checks_invalid"):
            PublicationService._report(changed)
        changed = copy.deepcopy(report)
        changed["changed_files"][0].update(change="deleted", content=None, after_sha256=None)
        with self.assertRaisesRegex(GitHubError, "changes_invalid"):
            PublicationService._report(changed)

    def test_drift_after_intent_blocks_each_write(self):
        for step in ("tree", "commit", "branch", "pull_request"):
            for drift in ("base", "head", "repository", "approval", "expiry", "renewal", "diff"):
                with self.subTest(step=step, drift=drift):
                    self.setUp()
                    self.approve()
                    record = self.service._record

                    def change(publication, current, value):
                        record(publication, current, value)
                        if current != step or value["state"] != "uncertain":
                            return
                        if drift == "base":
                            self.api.refs["main"] = "e" * 40
                        elif drift == "head":
                            self.api.refs["agent/test-job"] = "e" * 40
                        elif drift == "repository":
                            self.api.identity["id"] = 1
                        elif drift == "approval":
                            self.service.decide(publication, "revoked", self.service.review(publication)["digest"])
                        elif drift == "expiry":
                            with self.service.journal._db() as db:
                                db.execute("UPDATE github_publications SET expires=0 WHERE id=?", (publication,))
                        elif drift == "renewal":
                            # Even a newly approved review cannot substitute for the
                            # snapshot this controller used to construct its request.
                            with self.service.journal._db() as db:
                                row = self.service._row(db, publication)
                                plan = json.loads(row["plan"])
                                plan["approval_round"] += 1
                                db.execute("UPDATE github_publications SET plan=?,digest=? WHERE id=?",
                                           (json.dumps(plan), digest(plan), publication))
                        else:
                            report = self.service.journal.get(self.job)
                            report["diff"] += "tampered"
                            report["patch_digest"] = hashlib.sha256(report["diff"].encode()).hexdigest()
                            with self.service.journal._db() as db:
                                db.execute("UPDATE runs SET report_json=? WHERE id=?", (json.dumps(report), self.job))

                    with patch.object(self.service, "_record", change), self.assertRaises(GitHubError):
                        self.execute()
                    self.assertEqual(len(self.writes()), ("tree", "commit", "branch", "pull_request").index(step))

    def test_reviewed_edits_must_still_match_worker_diff(self):
        self.approve()
        with self.service.journal._db() as db:
            row = self.service._row(db, self.publication)
            plan = json.loads(row["plan"])
            plan["edits"][0]["content"] += "unreviewed change"
            db.execute("UPDATE github_publications SET plan=?,digest=? WHERE id=?",
                       (json.dumps(plan), digest(plan), self.publication))
        with self.assertRaisesRegex(GitHubError, "diff_binding_invalid"):
            self.execute()
        self.assertEqual(self.api.calls, [])

    def test_unsupported_mutations_are_unavailable(self):
        from personal_dev_agent.github.publication_live import PublicationSession
        plan = self.approve()["plan"]
        for operation in ("merge", "delete", "force_push", "update_branch", "unknown"):
            with self.subTest(operation=operation), self.assertRaisesRegex(GitHubError, "invalid_publication_operation"):
                self.service._request(plan, operation)
        with PublicationSession(self.credential, api=self.api) as session:
            for suffix in ("/merges", "/pulls/2/merge", "/git/refs/heads/main"):
                with self.subTest(suffix=suffix), self.assertRaisesRegex(GitHubError, "invalid_publication_operation"):
                    session.post(suffix, {})
        self.assertEqual(self.writes(), [])


if __name__ == "__main__":
    unittest.main()
