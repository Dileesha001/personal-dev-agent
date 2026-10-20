from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.adapters.models import Message, ToolCall
from personal_dev_agent.adapters.models.responses import FakeResponsesModel
from personal_dev_agent.agent.loop import JobResult
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.agent.tools import FakeConnector
from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.state import StateConflict, StateError, StateStore
from personal_dev_agent.state.redaction import SecretRedactor


class JournalCheckingConnector(FakeConnector):
    def __init__(self, path):
        self.path = path

    def execute(self, name, arguments):
        db = sqlite3.connect(self.path)
        try:
            row = db.execute("SELECT state FROM tool_attempts").fetchone()
            if row != ("in_progress",):
                raise RuntimeError("Dispatch intent was not durably committed")
        finally:
            db.close()
        return super().execute(name, arguments)


class MarkerConnector(FakeConnector):
    def __init__(self, path):
        self.path = path

    def execute(self, name, arguments):
        Path(self.path).write_text("executed")
        return super().execute(name, arguments)


class FailingIntentStore(StateStore):
    def checkpoint(self, job_id, run_id, snapshot, *, intent=None):
        if intent is not None:
            raise StateError("Simulated storage failure")
        super().checkpoint(job_id, run_id, snapshot, intent=intent)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.config = Settings(workspace=self.root, repositories=frozenset({"owner/sandbox"}))
        self.store = StateStore(self.config.state_path, redactor=SecretRedactor({}))
        self.service = AgentService(self.config, self.store)

    def tearDown(self):
        self.temporary.cleanup()

    def create_running(self, *, request_id="manual", scope=None):
        scope = {"mode": "simulation"} if scope is None else scope
        row, _ = self.store.create_job("hello", scope=scope, request_id=request_id)
        run_id = self.store.claim(row["id"], lease_seconds=60)
        return row, run_id

    def record_intent(self, row, run_id):
        call = ToolCall("call_1", "inspect_repository", '{"repository":"owner/sandbox"}')
        messages = (Message("user", "hello"), Message("assistant", tool_calls=(call,)))
        snapshot = asdict(JobResult("running", messages))
        self.store.checkpoint(row["id"], run_id, snapshot, intent=asdict(call))
        return snapshot, call

    def test_conversation_messages_and_answer_survive_reopen(self):
        saved = self.service.submit("hello", request_id="first")
        reopened = StateStore(self.config.state_path)
        found = reopened.get_job(saved["id"])
        self.assertEqual(found["status"], "completed")
        self.assertEqual(found["snapshot"]["answer"]["text"], "[offline mock] Received: hello")
        self.assertEqual([item["role"] for item in found["snapshot"]["messages"]], ["system", "user", "assistant"])
        second = self.service.submit("another message", conversation_id=saved["conversation_id"])
        history = reopened.history(conversation_id=saved["conversation_id"])
        self.assertEqual(len(history["jobs"]), 2)
        self.assertEqual(second["conversation_id"], saved["conversation_id"])

    def test_dispatch_intent_is_visible_before_connector_executes(self):
        saved = self.service.submit("Inspect owner/sandbox", provider=FakeResponsesModel(),
                    connector=JournalCheckingConnector(str(self.config.state_path)), operations=("inspect_repository",))
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["tools"][0]["state"], "succeeded")
        self.assertTrue(json.loads(saved["tools"][0]["result_json"])["ok"])
        self.assertEqual(len(saved["snapshot"]["usage"]), 2)

    def test_write_proposal_has_durable_plan_pending_approval_and_scope(self):
        saved = self.service.submit("Create a draft PR for owner/sandbox", provider=FakeResponsesModel(),
                                    operations=("create_draft_pr",))
        self.assertEqual(saved["status"], "approval_required")
        self.assertEqual(saved["tools"][0]["state"], "denied")
        self.assertEqual(len(saved["plans"]), 1)
        plan, approval = saved["plans"][0], saved["approvals"][0]
        self.assertEqual(hashlib.sha256(plan["payload_json"].encode()).hexdigest(), plan["digest"])
        payload = json.loads(plan["payload_json"])
        self.assertEqual(payload["scope"]["repositories"], ["owner/sandbox"])
        self.assertEqual(payload["steps"][0]["name"], "create_draft_pr")
        self.assertEqual(approval["plan_digest"], plan["digest"])
        self.assertEqual(approval["status"], "pending")
        self.assertEqual(datetime.fromisoformat(approval["expires_at"]) -
                         datetime.fromisoformat(approval["created_at"]), timedelta(minutes=15))
        self.store.recover_interrupted(now=datetime.now(timezone.utc) + timedelta(minutes=16))
        self.assertEqual(self.store.get_job(saved["id"])["approvals"][0]["status"], "expired")

    def test_same_request_returns_original_job_without_running_provider_again(self):
        first = self.service.submit("hello", request_id="stable-request")
        with patch("personal_dev_agent.agent.service.run_job", side_effect=AssertionError("replayed")):
            second = AgentService(self.config).submit("hello", request_id="stable-request")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["status"], "completed")
        with self.assertRaises(StateConflict):
            self.service.submit("different input", request_id="stable-request")

    def test_simultaneous_request_creation_is_atomic(self):
        def create(_):
            return StateStore(self.config.state_path).create_job("same", scope={}, request_id="concurrent")
        with ThreadPoolExecutor(max_workers=2) as executor:
            records = list(executor.map(create, range(2)))
        self.assertEqual(sum(created for _, created in records), 1)
        self.assertEqual(records[0][0]["id"], records[1][0]["id"])

    def test_expired_lease_recovers_uncertain_tool_and_never_replays_it(self):
        row, run_id = self.create_running()
        self.record_intent(row, run_id)
        future = datetime.now(timezone.utc) + timedelta(minutes=2)
        self.assertEqual(self.store.recover_interrupted(now=future), 1)
        found = self.store.get_job(row["id"])
        self.assertEqual(found["status"], "interrupted")
        self.assertEqual(found["snapshot"]["status"], "interrupted")
        self.assertEqual(found["tools"][0]["state"], "uncertain")
        duplicate, created = self.store.create_job("hello", scope={"mode": "simulation"}, request_id="manual")
        self.assertFalse(created)
        self.assertEqual(duplicate["id"], row["id"])
        with self.assertRaises(StateConflict):
            self.store.claim(row["id"], lease_seconds=60)
        with self.assertRaises(StateConflict):
            self.store.checkpoint(row["id"], run_id, asdict(JobResult("completed", (Message("user", "hello"),))))

    def test_active_lease_is_not_recovered_by_second_store(self):
        row, _ = self.create_running()
        self.assertEqual(StateStore(self.config.state_path).recover_interrupted(), 0)
        self.assertEqual(self.store.get_job(row["id"])["status"], "running")

    def test_abandoned_queued_job_becomes_interrupted_without_being_claimed(self):
        row, _ = self.store.create_job("never started", scope={}, request_id="queued-crash")
        future = datetime.now(timezone.utc) + timedelta(seconds=31)
        with patch("personal_dev_agent.state.store._now", return_value=future):
            with self.assertRaises(StateConflict):
                self.store.claim(row["id"], lease_seconds=60)
            self.assertEqual(self.store.recover_interrupted(), 1)
        self.assertEqual(self.store.get_job(row["id"])["status"], "interrupted")
        self.store.delete_conversation(row["conversation_id"])

    def test_duplicate_dispatch_intent_is_rejected_transactionally(self):
        row, run_id = self.create_running()
        snapshot, call = self.record_intent(row, run_id)
        with self.assertRaises(StateConflict):
            self.store.checkpoint(row["id"], run_id, snapshot, intent=asdict(call))
        self.assertEqual(self.store.get_job(row["id"])["tools"][0]["state"], "in_progress")

    def test_storage_failure_before_dispatch_prevents_tool_side_effect(self):
        failing = FailingIntentStore(self.config.state_path)
        marker = self.root / "tool-executed"
        with self.assertRaises(StateError):
            AgentService(self.config, failing).submit("Inspect owner/sandbox", provider=FakeResponsesModel(),
                      connector=MarkerConnector(str(marker)), operations=("inspect_repository",))
        self.assertFalse(marker.exists())
        history = self.store.history()
        job = self.store.history(conversation_id=history[0]["id"])["jobs"][0]
        self.assertEqual(job["status"], "interrupted")
        self.assertEqual(self.store.get_job(job["id"])["tools"][0]["state"], "proposed")

    def test_owner_scope_prevents_reads_continuation_and_deletion(self):
        saved = self.service.submit("private message", request_id="owner-request")
        other = StateStore(self.config.state_path, owner_id="other-owner")
        self.assertEqual(other.history(), [])
        for action in (lambda: other.get_job(saved["id"]),
                       lambda: other.history(conversation_id=saved["conversation_id"]),
                       lambda: other.delete_conversation(saved["conversation_id"]),
                       lambda: other.create_job("hello", scope={}, conversation_id=saved["conversation_id"])):
            with self.assertRaises(StateError):
                action()

    def test_deletion_cascades_but_request_tombstone_prevents_reuse(self):
        saved = self.service.submit("Create a draft PR for owner/sandbox", request_id="deleted-request",
                                   provider=FakeResponsesModel(), operations=("create_draft_pr",))
        self.store.delete_conversation(saved["conversation_id"])
        self.assertEqual(self.store.history(), [])
        with closing(sqlite3.connect(self.config.state_path)) as db:
            for table in ("jobs", "messages", "tool_attempts", "plans", "approvals"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM request_ids").fetchone()[0], 1)
        with self.assertRaises(StateConflict):
            self.service.submit("new message", request_id="deleted-request")

    def test_active_conversations_cannot_be_deleted_or_run_concurrently(self):
        row, _ = self.create_running()
        with self.assertRaises(StateConflict):
            self.store.delete_conversation(row["conversation_id"])
        with self.assertRaises(StateConflict):
            self.store.create_job("another", scope={}, conversation_id=row["conversation_id"])

    def test_retention_only_purges_inactive_history_and_preserves_retry_guard(self):
        past = datetime.now(timezone.utc) - timedelta(days=31)
        with patch("personal_dev_agent.state.store._now", return_value=past):
            row, run_id = self.create_running(request_id="expired-history")
            self.store.checkpoint(row["id"], run_id, asdict(JobResult("cancelled", (Message("user", "hello"),))))
            active, _ = self.create_running(request_id="old-active")
        self.assertEqual(self.store.purge_expired(days=30), 1)
        self.assertEqual(len(self.store.history()), 1)
        self.assertEqual(self.store.get_job(active["id"])["status"], "running")
        self.store.recover_interrupted()
        self.assertEqual(self.store.purge_expired(days=30), 0)
        with self.assertRaises(StateConflict):
            self.store.create_job("hello", scope={"mode": "simulation"}, request_id="expired-history")

    def test_redacts_known_credentials_structured_secrets_and_bearer_tokens(self):
        secret = "private-api-value-12345"
        redactor = SecretRedactor({"OPENAI_API_KEY": secret})
        service = AgentService(self.config, StateStore(self.config.state_path, redactor=redactor))
        saved = service.submit(f'Hello {secret}; password="hidden-password"; Bearer hidden-bearer-value')
        found = service.store.get_job(saved["id"])
        encoded = json.dumps(found)
        for value in (secret, "hidden-password", "hidden-bearer-value"):
            self.assertNotIn(value, encoded)
            self.assertNotIn(value.encode(), self.config.state_path.read_bytes())
        self.assertIn("[REDACTED]", encoded)
        self.assertEqual(json.loads(redactor.clean('{"password":"hidden"}'))["password"], "[REDACTED]")

    def test_unknown_schema_and_corrupt_database_fail_without_overwrite(self):
        path = self.root / "future.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE sentinel(value TEXT)")
            db.execute("PRAGMA user_version=99")
        with self.assertRaises(StateError):
            StateStore(path)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 99)
        corrupt = self.root / "bad.sqlite3"
        corrupt.write_text("secret-broken-db")
        with self.assertRaises(StateError) as caught:
            StateStore(corrupt)
        self.assertNotIn("secret-broken-db", str(caught.exception))

    def test_state_path_and_retention_config_are_validated(self):
        for env in ({"AGENT_STATE_PATH": "../outside.sqlite3"}, {"AGENT_STATE_PATH": ""},
                    {"AGENT_STATE_PATH": "."}, {"AGENT_STATE_PATH": "unignored-file"},
                    {"AGENT_HISTORY_RETENTION_DAYS": "0"},
                    {"AGENT_HISTORY_RETENTION_DAYS": "366"}):
            with self.subTest(env=env), self.assertRaises(ConfigurationError):
                load_settings({"AGENT_WORKSPACE": str(self.root), **env})

    def test_cli_history_and_explicit_deletion_use_saved_state(self):
        saved = self.service.submit("cli history message")
        env = {"AGENT_WORKSPACE": str(self.root)}
        with patch.dict("os.environ", env, clear=True):
            with patch("sys.argv", ["personal_dev_agent", "--history"]), \
                    patch("sys.stdout", new_callable=io.StringIO) as output:
                main()
                self.assertEqual(json.loads(output.getvalue())[0]["id"], saved["conversation_id"])
            with patch("sys.argv", ["personal_dev_agent", "--delete-conversation", saved["conversation_id"]]), \
                    patch("sys.stdout", new_callable=io.StringIO):
                main()
        self.assertEqual(self.store.history(), [])


if __name__ == "__main__":
    unittest.main()
