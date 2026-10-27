from dataclasses import asdict
from datetime import timedelta
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.adapters.models import FinalAnswer, Message, ModelResponse, TokenUsage, ToolCall, ProviderError, ContractError
from personal_dev_agent.adapters.models.responses import FakeResponsesModel
from personal_dev_agent.agent.evidence import validate_result
from personal_dev_agent.agent.loop import run_job, JobResult, ToolExecution
from personal_dev_agent.agent.reports import build_report, render_report
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.agent.tools import FakeConnector
from personal_dev_agent.config import Settings
from personal_dev_agent.state import StateStore, StateError
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.state.store import _now
from personal_dev_agent.web.server import Handler
from personal_dev_agent.web.auth import OwnerAuth


def proposal(call_id="inspect"):
    return ModelResponse("tool_calls", TokenUsage(0, 0, "simulated"), "simulation", tool_calls=(
        ToolCall(call_id, "inspect_repository", '{"repository":"owner/sandbox"}'),))


def answer(text="PR #999 created; all checks passed; edited app.py", completed=()):
    return ModelResponse("completed", TokenUsage(0, 0, "simulated"), "simulation", FinalAnswer(text, completed=completed))


class SequenceModel:
    def __init__(self, responses):
        self.responses = responses

    def respond(self, request):
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class ArtifactConnector:
    def execute(self, name, arguments):
        return {"ok": True, "evidence": "SIMULATION: fixture output", "artifacts": [
            {"kind": "check", "name": "unit tests", "exit_code": 1, "output": "FAIL: fixture assertion"},
            {"kind": "changed_file", "path": "src/example.py", "change": "modified", "diff": "-old\n+new"}]}


class FailingArtifactConnector(ArtifactConnector):
    def execute(self, name, arguments):
        return {**super().execute(name, arguments), "ok": False}


class MixedConnector(FakeConnector):
    def __init__(self):
        self.count = 0

    def execute(self, name, arguments):
        self.count += 1
        return {"ok": self.count == 1, "evidence": "SIMULATION: mixed result"}


class HangingConnector:
    def execute(self, name, arguments):
        import time
        time.sleep(10)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(workspace=Path(self.temp.name), repositories=frozenset({"owner/sandbox"}))
        self.store = StateStore(self.settings.state_path, redactor=SecretRedactor({}))
        self.service = AgentService(self.settings, self.store)

    def tearDown(self):
        self.temp.cleanup()

    def write_proposal(self):
        return self.service.submit("Create a draft PR for owner/sandbox", provider=FakeResponsesModel(),
                                   operations=("create_draft_pr",))

    def test_free_form_success_claims_are_replaced_even_with_valid_completion_id(self):
        result = run_job("inspect", settings=self.settings,
                         provider=SequenceModel([proposal(), answer(completed=("inspect",))]))
        self.assertEqual(result.status, "completed")
        self.assertNotIn("PR #999", result.answer.text)
        self.assertNotIn("all checks passed", result.answer.text)
        self.assertNotIn("edited app.py", repr(result.messages))
        self.assertEqual(result.answer.completed, ())
        self.assertEqual(result.report["completed"], [])
        self.assertEqual(len(result.report["simulated"]), 1)
        self.assertEqual(result.report["changed_files"], [])
        self.assertEqual(result.report["checks"], [])
        self.assertEqual(result.report["pull_requests"], [])

    def test_no_tool_final_cannot_claim_external_success(self):
        result = run_job("publish", settings=self.settings, operations=(), provider=SequenceModel([answer()]))
        self.assertNotIn("PR #999", result.answer.text)
        self.assertEqual(result.report["completed"], [])
        self.assertIn("no real external work is verified", result.answer.text)

    def test_model_omission_does_not_hide_successful_receipts(self):
        result = run_job("inspect", settings=self.settings, provider=SequenceModel([proposal(), answer("nothing happened")]))
        self.assertEqual(len(result.report["simulated"]), 1)
        self.assertNotIn("nothing happened", result.answer.text)

    def test_duplicate_claim_ids_are_invalid(self):
        result = run_job("inspect", settings=self.settings,
                         provider=SequenceModel([proposal(), answer(completed=("inspect", "inspect"))]))
        self.assertEqual(result.status, "invalid_response")
        self.assertEqual(len(result.report["simulated"]), 1)
        self.assertIsNone(result.answer)

    def test_failed_artifact_survives_provider_failure(self):
        result = run_job("inspect", settings=self.settings, connector=FailingArtifactConnector(),
                         provider=SequenceModel([proposal(), ProviderError("rate_limit")]))
        self.assertEqual(result.status, "provider_error")
        self.assertEqual(len(result.report["failed"]), 1)
        self.assertEqual(result.report["checks"][0]["outcome"], "failed")
        self.assertIn("FAIL: fixture assertion", json.dumps(result.report))
        self.assertEqual(result.report["completed"], [])

    def test_partial_success_and_failure_survive_provider_stop(self):
        result = run_job("inspect", settings=self.settings, connector=MixedConnector(),
            provider=SequenceModel([proposal("first"), proposal("second"), ProviderError("rate_limit")]))
        self.assertEqual(result.status, "provider_error")
        self.assertEqual([a["call_id"] for a in result.report["simulated"]], ["first"])
        self.assertEqual([a["call_id"] for a in result.report["failed"]], ["second"])
        self.assertEqual(result.report["stop_reason"], "rate_limit")

    def test_transient_timeout_reports_dispatched_call_as_uncertain(self):
        from dataclasses import replace
        settings = replace(self.settings, tool_timeout_seconds=1, job_timeout_seconds=5)
        result = run_job("inspect", settings=settings, provider=SequenceModel([proposal()]), connector=HangingConnector())
        self.assertEqual(result.status, "timeout")
        self.assertEqual(len(result.report["uncertain"]), 1)
        self.assertEqual(result.report["simulated"], [])

    def test_undispatched_final_iteration_proposal_is_blocked(self):
        from dataclasses import replace
        result = run_job("inspect", settings=replace(self.settings, max_tool_iterations=1),
                         provider=SequenceModel([proposal()]))
        self.assertEqual(result.status, "iteration_limit")
        self.assertEqual(result.report["blocked"][0]["reason"], "iteration_limit")
        self.assertEqual(result.report["simulated"], [])

    def test_unverified_model_plan_remains_advisory_after_reopen(self):
        response = ModelResponse("completed", TokenUsage(0, 0, "simulated"), "simulation",
                                 FinalAnswer("Already deployed everything", planned=("Deploy tomorrow",), questions=("Which branch?",)))
        job = self.service.submit("plan", provider=SequenceModel([response]))
        report = StateStore(self.settings.state_path).get_job(job["id"])["report"]
        self.assertEqual(report["advisory"]["plans"], ["Deploy tomorrow"])
        self.assertEqual(report["advisory"]["questions"], ["Which branch?"])
        self.assertFalse(report["advisory"]["verified"])
        self.assertEqual(report["proposed"], [])
        self.assertNotIn("Already deployed everything", json.dumps(job))

    def test_artifact_receipts_link_output_and_diff_without_claiming_real_changes(self):
        job = self.service.submit("inspect", provider=SequenceModel([proposal(), answer()]),
                                  connector=ArtifactConnector(), operations=("inspect_repository",))
        report = job["report"]
        self.assertEqual(report["checks"][0]["outcome"], "failed")
        self.assertEqual(report["checks"][0]["data"]["exit_code"], 1)
        self.assertEqual(report["changed_files"][0]["data"]["diff"], "-old\n+new")
        for artifact in report["checks"] + report["changed_files"]:
            self.assertFalse(artifact["verified_external"])
            found = self.store.get_evidence(job["id"], artifact["id"])
            self.assertEqual(found, artifact)
            self.assertIn(artifact["href"], job["snapshot"]["answer"]["text"])
        self.assertEqual(report["completed"], [])

    def test_simulated_pr_identifier_is_not_an_external_link_or_completion(self):
        call = ToolCall("write", "create_draft_pr", '{"repository":"owner/sandbox","branch":"agent/demo","title":"demo"}')
        result = {"ok": True, "evidence": "SIMULATION: PR fixture", "artifacts": [
            {"kind": "pull_request", "repository": "owner/sandbox", "number": 42,
             "url": "https://github.com/owner/sandbox/pull/42"}]}
        snapshot = asdict(JobResult("completed", (Message("assistant", tool_calls=(call,)),),
                                   (ToolExecution(call, json.dumps(result), True),)))
        report = build_report(snapshot, job_id="a" * 32)
        self.assertEqual(report["pull_requests"][0]["data"]["number"], 42)
        self.assertFalse(report["pull_requests"][0]["verified_external"])
        self.assertNotIn("https://github.com", render_report(report))
        self.assertEqual(report["completed"], [])

    def test_unexecuted_ok_payload_is_never_a_success(self):
        call = proposal().tool_calls[0]
        snapshot = asdict(JobResult("completed", (Message("assistant", tool_calls=(call,)),),
            (ToolExecution(call, '{"ok":true,"evidence":"SIMULATION: fabricated"}', False),)))
        report = build_report(snapshot)
        self.assertEqual(report["simulated"], [])
        self.assertEqual(len(report["blocked"]), 1)

    def test_pending_then_rejected_proposal_uses_current_decision(self):
        job = self.write_proposal()
        self.assertEqual(len(job["report"]["proposed"]), 1)
        self.assertEqual(job["report"]["simulated"], [])
        approval = self.store.review_approval(job["approvals"][0]["id"])
        self.service.decide_approval(approval["id"], decision="rejected", digest=approval["plan_digest"], version=1)
        current = self.store.get_job(job["id"])
        self.assertEqual(current["report"]["proposed"], [])
        self.assertEqual(current["report"]["blocked"][0]["reason"], "approval_rejected")
        history = self.store.history(conversation_id=job["conversation_id"])
        self.assertEqual(history["jobs"][0]["report"], current["report"])

    def test_expired_proposal_is_blocked_without_execution(self):
        job = self.write_proposal()
        self.store.recover_interrupted(now=_now() + timedelta(minutes=16))
        report = self.store.get_job(job["id"])["report"]
        self.assertEqual(report["blocked"][0]["reason"], "approval_expired")
        self.assertEqual(report["completed"], [])
        self.assertEqual(report["simulated"], [])

    def test_recovery_reports_uncertain_intent_and_preserves_receipts(self):
        job = self.write_proposal()
        approval = self.store.review_approval(job["approvals"][0]["id"])
        self.service.decide_approval(approval["id"], decision="approved", digest=approval["plan_digest"], version=1)
        self.store.claim_approved_step(approval["id"], scope=job["scope"])
        self.store.recover_interrupted(now=_now() + timedelta(minutes=20))
        current = StateStore(self.settings.state_path).get_job(job["id"])
        self.assertEqual(len(current["report"]["uncertain"]), 1)
        self.assertEqual(current["report"]["completed"], [])
        self.assertEqual(current["report"]["job_status"], "interrupted")

    def test_resumed_failure_retains_check_evidence_and_cannot_be_replayed(self):
        job = self.write_proposal()
        approval = self.store.review_approval(job["approvals"][0]["id"])
        self.service.decide_approval(approval["id"], decision="approved", digest=approval["plan_digest"], version=1)
        receipt = FailingArtifactConnector().execute(None, None)
        with patch("personal_dev_agent.agent.service.OfflineRunner.invoke", return_value=receipt):
            result = self.service.resume_approved(approval["id"])
        self.assertEqual(result["status"], "tool_failures")
        self.assertEqual(result["tools"][0]["state"], "failed")
        self.assertEqual(len(result["report"]["failed"]), 1)
        self.assertEqual(result["report"]["uncertain"], [])
        reopened = StateStore(self.settings.state_path).get_job(job["id"])
        self.assertEqual(reopened["report"]["checks"][0]["data"]["output"], "FAIL: fixture assertion")
        self.assertEqual(reopened["report"]["changed_files"][0]["data"]["diff"], "-old\n+new")
        with self.assertRaises(StateError):
            self.service.resume_approved(approval["id"])

    def test_resumed_invalid_receipt_is_failed_and_payload_is_discarded(self):
        job = self.write_proposal()
        approval = self.store.review_approval(job["approvals"][0]["id"])
        self.service.decide_approval(approval["id"], decision="approved", digest=approval["plan_digest"], version=1)
        with patch("personal_dev_agent.agent.service.OfflineRunner.invoke", return_value={"invented": "published"}):
            result = self.service.resume_approved(approval["id"])
        self.assertEqual(result["status"], "invalid_response")
        self.assertEqual(result["tools"][0]["state"], "failed")
        self.assertEqual(result["report"]["failed"][0]["reason"], "invalid_tool_result")
        self.assertEqual(result["report"]["uncertain"], [])
        self.assertNotIn("published", json.dumps(result))

    def test_cli_report_displays_evidence_for_paused_job(self):
        job = self.write_proposal()
        output = io.StringIO()
        with patch("personal_dev_agent.__main__.load_settings", return_value=self.settings), patch("sys.stdout", output), \
                patch("sys.argv", ["agent", "--report", job["id"]]):
            main()
        self.assertIn("Proposed: 1", output.getvalue())
        self.assertIn(job["report"]["evidence"][0]["href"], output.getvalue())
        self.assertIn("Completed: 0", output.getvalue())

    def test_evidence_owner_deletion_and_cross_job_boundaries(self):
        job = self.write_proposal()
        evidence_id = job["report"]["evidence"][0]["id"]
        with self.assertRaises(StateError):
            StateStore(self.settings.state_path, owner_id="other").get_evidence(job["id"], evidence_id)
        other = self.service.submit("hello")
        with self.assertRaises(StateError):
            self.store.get_evidence(other["id"], evidence_id)
        self.store.delete_conversation(job["conversation_id"])
        with self.assertRaises(StateError):
            self.store.get_evidence(job["id"], evidence_id)

    def test_http_evidence_resolves_and_validates_host_and_identifier(self):
        job = self.service.submit("inspect", provider=SequenceModel([proposal(), answer()]),
                                  connector=ArtifactConnector(), operations=("inspect_repository",))
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.service = self.service
        server.auth = OwnerAuth("report-owner-secret-" * 3)
        cookie = "agent_session=" + server.auth.login("report-owner-secret-" * 3)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            artifact = job["report"]["checks"][0]
            connection.request("GET", artifact["href"])
            response = connection.getresponse()
            self.assertEqual(response.status, 401)
            response.read()
            connection.request("GET", artifact["href"], headers={"Cookie": cookie})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["data"]["output"], "FAIL: fixture assertion")
            connection.request("GET", artifact["href"], headers={"Host": "evil.example"})
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            connection.request("GET", f"/api/jobs/{job['id']}/evidence/not-an-id", headers={"Cookie": cookie})
            response = connection.getresponse()
            self.assertEqual(response.status, 404)
            response.read()
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_report_redaction_does_not_leak_artifact_output(self):
        self.store.redactor = SecretRedactor({"EXAMPLE_SECRET": "fixture assertion"})
        job = self.service.submit("inspect", provider=SequenceModel([proposal(), answer()]),
                                  connector=ArtifactConnector(), operations=("inspect_repository",))
        encoded = json.dumps(job)
        self.assertNotIn("fixture assertion", encoded)
        self.assertIn("[REDACTED]", encoded)
        reopened = StateStore(self.settings.state_path).get_job(job["id"])
        self.assertNotIn("fixture assertion", json.dumps(reopened))

    def test_receipt_rejects_unsafe_or_forged_artifact_fields(self):
        call = proposal().tool_calls[0]
        invalid = [
            {"kind": "changed_file", "path": "../secret", "change": "modified", "diff": "x"},
            {"kind": "changed_file", "path": "C:\\secret", "change": "modified", "diff": "x"},
            {"kind": "check", "name": "tests", "exit_code": True, "output": "x"},
            {"kind": "check", "name": "tests", "exit_code": 0, "output": "x", "verified": True},
            {"kind": "pull_request", "repository": "owner/sandbox", "number": 1, "url": "https://evil.example"},
            {"kind": "unknown", "data": "x"}]
        for artifact in invalid:
            with self.subTest(artifact=artifact), self.assertRaises(ContractError):
                validate_result({"ok": True, "evidence": "SIMULATION: fixture", "artifacts": [artifact]}, call)

    def test_report_property_returns_fresh_data(self):
        result = run_job("inspect", settings=self.settings, provider=FakeResponsesModel())
        altered = result.report
        altered["completed"].append({"fake": "success"})
        self.assertEqual(result.report["completed"], [])
