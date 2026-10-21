from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.adapters.models.responses import FakeResponsesModel
from personal_dev_agent.adapters.models import ModelResponse, TokenUsage, ToolCall, ModelRequest, Message
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.agent.runner import CallStopped
from personal_dev_agent.agent.tools import FakeConnector
from personal_dev_agent.config import Settings
from personal_dev_agent.state import StateStore, StateConflict, StateError
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.state.store import _now, _stamp


class BatchProposalModel:
    def respond(self, request):
        arguments = json.dumps({"repository": "owner/sandbox", "branch": "agent/demo", "title": "First draft"})
        return ModelResponse("tool_calls", TokenUsage(0, 0, "simulated"), "simulation", tool_calls=(
            ToolCall("first", "create_draft_pr", arguments), ToolCall("second", "create_draft_pr", arguments)))


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = Settings(workspace=self.root, repositories=frozenset({"owner/sandbox"}))
        self.store = StateStore(self.settings.state_path, redactor=SecretRedactor({}))
        self.service = AgentService(self.settings, self.store)
        self.job = self.service.submit("Create a draft PR for owner/sandbox", provider=FakeResponsesModel(),
                                       operations=("create_draft_pr",))
        self.approval_id = self.job["approvals"][0]["id"]
        self.review = self.store.review_approval(self.approval_id)

    def tearDown(self):
        self.temp.cleanup()

    def decide(self, decision="approved", **kwargs):
        return self.service.decide_approval(self.approval_id, decision=decision,
            digest=kwargs.get("digest", self.review["plan_digest"]),
            version=kwargs.get("version", self.review["plan_version"]))

    def mutate(self, sql, arguments=()):
        with closing(sqlite3.connect(self.settings.state_path)) as db:
            db.execute(sql, arguments)
            db.commit()

    def test_review_and_successful_single_use_resume_survive_reopen(self):
        self.assertEqual(self.review["status"], "pending")
        step = self.review["plan"]["steps"][0]
        self.assertEqual(json.loads(step["arguments_json"]),
                         {"repository": "owner/sandbox", "branch": "agent/demo", "title": "Offline demo draft"})
        self.assertIn("no branch, commit or pull request", self.review["effects"])
        self.decide()
        reopened = AgentService(self.settings)
        record = reopened.resume_approved(self.approval_id)
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["tools"][0]["state"], "succeeded")
        self.assertIn("SIMULATION:", record["snapshot"]["answer"]["text"])
        self.assertFalse(record["report"]["real_work_verified"])
        self.assertEqual(len(record["report"]["simulated"]), 1)
        self.assertEqual(record["snapshot"]["tool_calls"], self.job["snapshot"]["tool_calls"])
        self.assertEqual(record["snapshot"]["accounted_tokens"], self.job["snapshot"]["accounted_tokens"])
        self.assertEqual([e["decision"] for e in reopened.store.review_approval(self.approval_id)["events"]],
                         ["approved", "dispatch_claimed", "dispatch_completed"])
        with self.assertRaises(StateConflict):
            reopened.resume_approved(self.approval_id)

    def test_pending_and_rejected_cannot_dispatch(self):
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)
        self.decide("rejected")
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)
        with self.assertRaises(StateConflict):
            self.decide()

    def test_review_binding_is_required(self):
        for arguments in ({"digest": "0" * 64}, {"version": 2}, {"version": True}):
            with self.subTest(arguments=arguments), self.assertRaises(StateConflict):
                self.decide(**arguments)
        self.assertEqual(self.store.review_approval(self.approval_id)["status"], "pending")

    def test_revocation_blocks_dispatch_and_reapproval(self):
        self.decide()
        self.decide("revoked")
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)
        with self.assertRaises(StateConflict):
            self.decide()

    def test_expiry_checked_at_decision_and_dispatch(self):
        self.decide()
        self.mutate("UPDATE approvals SET expires_at=?", (_stamp(_now() - timedelta(seconds=1)),))
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)
        self.assertEqual(self.store.review_approval(self.approval_id)["status"], "expired")
        with self.assertRaises(StateConflict):
            self.decide()

    def test_owner_boundary_for_review_decision_and_claim(self):
        other = StateStore(self.settings.state_path, owner_id="someone-else")
        for action in (lambda: other.review_approval(self.approval_id),
                       lambda: other.decide_approval(self.approval_id, decision="approved", digest=self.review["plan_digest"],
                                                    version=1, scope=self.job["scope"]),
                       lambda: other.claim_approved_step(self.approval_id, scope=self.job["scope"])):
            with self.assertRaises(StateError):
                action()

    def test_changed_scope_invalidates_approved_plan_permanently(self):
        self.decide()
        changed = AgentService(replace(self.settings, repositories=frozenset()))
        with self.assertRaises(StateConflict):
            changed.resume_approved(self.approval_id)
        self.assertEqual(self.store.review_approval(self.approval_id)["status"], "invalidated")
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)

    def test_changed_limits_invalidate_before_decision(self):
        changed = AgentService(replace(self.settings, max_tool_calls=21))
        with self.assertRaises(StateConflict):
            changed.decide_approval(self.approval_id, decision="approved", digest=self.review["plan_digest"], version=1)

    def test_tampered_plan_or_attempt_cannot_dispatch(self):
        self.decide()
        self.mutate("UPDATE tool_attempts SET arguments_json=?", ('{"repository":"other/repo"}',))
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)
        self.mutate("UPDATE plans SET payload_json=?", ('{}',))
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)

    def test_only_one_concurrent_claim_wins_and_claim_is_durable(self):
        self.decide()
        def claim():
            try:
                return self.store.claim_approved_step(self.approval_id, scope=self.job["scope"])
            except StateConflict:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim(), range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(StateStore(self.settings.state_path).get_job(self.job["id"])["tools"][0]["state"], "in_progress")
        with self.assertRaises(StateConflict):
            self.decide("revoked")

    def test_interrupted_claim_becomes_uncertain_never_replayed(self):
        self.decide()
        self.store.claim_approved_step(self.approval_id, scope=self.job["scope"])
        self.store.recover_interrupted(now=_now() + timedelta(minutes=20))
        record = self.store.get_job(self.job["id"])
        self.assertEqual(record["status"], "interrupted")
        self.assertEqual(record["tools"][0]["state"], "uncertain")
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)

    def test_timeout_after_claim_is_recorded_without_retry(self):
        self.decide()
        with patch("personal_dev_agent.agent.service.OfflineRunner.invoke", side_effect=CallStopped("timeout")):
            record = self.service.resume_approved(self.approval_id)
        self.assertEqual(record["status"], "interrupted")
        self.assertEqual(record["tools"][0]["state"], "uncertain")
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)

    def test_cancel_before_claim_leaves_action_unused(self):
        self.decide()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id, cancel=cancel)
        self.assertEqual(self.store.get_job(self.job["id"])["tools"][0]["state"], "denied")

    def test_redacted_arguments_require_new_proposal(self):
        self.store.redactor = SecretRedactor({"MY_SECRET": "Offline demo draft"})
        job = self.service.submit("Create a draft PR for owner/sandbox", provider=FakeResponsesModel(), operations=("create_draft_pr",))
        approval = self.store.review_approval(job["approvals"][0]["id"])
        self.assertFalse(approval["plan"]["reviewable"])
        with self.assertRaises(StateConflict):
            self.service.decide_approval(approval["id"], decision="approved", digest=approval["plan_digest"], version=1)

    def test_v1_migration_preserves_job_and_pending_plan(self):
        self.mutate("DROP TABLE approval_events")
        self.mutate("PRAGMA user_version=1")
        reopened = StateStore(self.settings.state_path)
        self.assertEqual(reopened.review_approval(self.approval_id)["plan_digest"], self.review["plan_digest"])
        self.assertEqual(reopened.get_job(self.job["id"])["status"], "approval_required")
        with closing(sqlite3.connect(self.settings.state_path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_cli_review_and_bound_decision(self):
        output = io.StringIO()
        with patch("personal_dev_agent.__main__.load_settings", return_value=self.settings), patch("sys.stdout", output), \
                patch("sys.argv", ["agent", "--review-approval", self.approval_id]):
            main()
        self.assertEqual(json.loads(output.getvalue())["plan"]["steps"], self.review["plan"]["steps"])
        with patch("personal_dev_agent.__main__.load_settings", return_value=self.settings), patch("sys.stdout", io.StringIO()), \
                patch("sys.argv", ["agent", "--approve", self.approval_id, "--plan-digest", self.review["plan_digest"], "--plan-version", "1"]):
            main()
        self.assertEqual(self.store.review_approval(self.approval_id)["status"], "approved")

    def test_active_conversation_prevents_old_job_resume(self):
        self.decide()
        self.store.create_job("new", scope=self.job["scope"], conversation_id=self.job["conversation_id"])
        with self.assertRaises(StateConflict):
            self.service.resume_approved(self.approval_id)

    def test_dispatch_uses_stored_arguments_after_committed_claim(self):
        self.decide()
        expected = self.review["plan"]["steps"][0]
        def inspect(operation, payload, timeout):
            self.assertEqual(operation, "tool")
            self.assertEqual(payload, (expected["name"], json.loads(expected["arguments_json"])))
            reopened = StateStore(self.settings.state_path)
            self.assertEqual(reopened.get_job(self.job["id"])["tools"][0]["state"], "in_progress")
            self.assertEqual(reopened.review_approval(self.approval_id)["events"][-1]["decision"], "dispatch_claimed")
            return FakeConnector().execute(*payload)
        with patch("personal_dev_agent.agent.service.OfflineRunner.invoke", side_effect=inspect):
            self.service.resume_approved(self.approval_id)

    def test_storage_failure_before_claim_never_reaches_connector(self):
        self.decide()
        with patch.object(self.store, "claim_approved_step", side_effect=StateError("Unavailable")), \
                patch("personal_dev_agent.agent.service.OfflineRunner.invoke") as invoke:
            with self.assertRaises(StateError):
                self.service.resume_approved(self.approval_id)
            invoke.assert_not_called()

    def test_only_reviewed_step_executes_from_model_batch(self):
        job = self.service.submit("draft", provider=BatchProposalModel(), operations=("create_draft_pr",))
        approval = self.store.review_approval(job["approvals"][0]["id"])
        self.assertEqual(len(approval["plan"]["steps"]), 1)
        self.service.decide_approval(approval["id"], decision="approved", digest=approval["plan_digest"], version=1)
        result = self.service.resume_approved(approval["id"])
        states = {item["call_id"]: item["state"] for item in result["tools"]}
        self.assertEqual(states, {"first": "succeeded", "second": "denied"})
        self.assertEqual(result["snapshot"]["answer"]["completed"], [])
        self.assertEqual([item["call_id"] for item in result["report"]["simulated"]], ["first"])
        messages = tuple(Message(**{**m, "tool_calls": tuple(ToolCall(**c) for c in m["tool_calls"])})
                         for m in result["snapshot"]["messages"])
        # The closed batch remains a valid correlated transcript for later reads.
        ModelRequest(messages + (Message("user", "next"),))

    def test_deletion_cascades_decision_audit(self):
        self.decide("rejected")
        self.store.delete_conversation(self.job["conversation_id"])
        with closing(sqlite3.connect(self.settings.state_path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM approval_events").fetchone()[0], 0)

    def test_runner_start_failure_is_safe_and_leaves_claim_unused(self):
        self.decide()
        with patch("personal_dev_agent.agent.service.OfflineRunner", side_effect=CallStopped("timeout")):
            with self.assertRaises(StateConflict):
                self.service.resume_approved(self.approval_id)
        self.assertEqual(self.store.get_job(self.job["id"])["tools"][0]["state"], "denied")

    def test_cli_demo_creates_a_reviewable_proposal(self):
        output = io.StringIO()
        with patch("personal_dev_agent.__main__.load_settings", return_value=self.settings), patch("sys.stdout", output), \
                patch("sys.argv", ["agent", "--demo-proposal", "--request-id", "cli-demo"]):
            main()
        result = json.loads(output.getvalue())
        review = self.store.review_approval(result["approvals"][0]["id"])
        self.assertEqual(result["status"], "approval_required")
        self.assertTrue(review["plan"]["reviewable"])
        self.assertGreater(review["plan"]["remaining_execution_seconds"], 0)
        self.assertLess(review["plan"]["remaining_execution_seconds"], self.settings.job_timeout_seconds)
