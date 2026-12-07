"""Offline tests and throwaway-repo acceptance suite for JARVIS P7 Dev Copilot."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from personal_dev_agent.config import Settings
from personal_dev_agent.copilot import (
    CopilotError, CopilotPublicationBridge, DevCopilot, HostSubprocessWorker,
    InMemoryDraftPRAPI, handle_dev_command, parse_dev_command, select_local_worker,
)
from personal_dev_agent.copilot.__main__ import main as copilot_main
from personal_dev_agent.github.publication_plan import PublicationError
from personal_dev_agent.voice.service import VoicePipeline
from personal_dev_agent.voice.state import VoiceStateController
from personal_dev_agent.voice.tts import TTSResult
from personal_dev_agent.worker.development import _git
from personal_dev_agent.worker.docker import DockerWorker


BUGGY_CALC = 'def add(a, b):\n    return a - b\n'
FIXED_CALC = 'def add(a, b):\n    return a + b\n'
BASE_TEST = (
    'import unittest\n'
    'from calc import add\n'
    'class CalcTests(unittest.TestCase):\n'
    '    def test_zero(self):\n'
    '        self.assertEqual(add(2, 0), 2)\n'
)
REGRESSION_TEST = (
    BASE_TEST
    + '\n'
    + '    def test_add_positive(self):\n'
    + '        self.assertEqual(add(2, 3), 5)\n'
)


def _create_throwaway_repo(root: Path) -> str:
    hooks = root / ".test-hooks"
    hooks.mkdir(exist_ok=True)
    _git(root, hooks, "init", "-b", "main")
    (root / "tests").mkdir(exist_ok=True)
    (root / "calc.py").write_text(BUGGY_CALC, encoding="utf-8", newline="")
    (root / "tests" / "test_calc.py").write_text(BASE_TEST, encoding="utf-8", newline="")
    _git(root, hooks, "add", "calc.py", "tests/test_calc.py")
    _git(root, hooks, "commit", "-m", "Initial buggy repo")
    return _git(root, hooks, "rev-parse", "HEAD").decode().strip()


class _FakeOllamaCopilotServer:
    def __init__(self, reply_text: str):
        self.requests: list[dict] = []
        parent = self

        class FakeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                parent.requests.append(payload)
                body = json.dumps({
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 20,
                    "eval_count": 25,
                    "message": {"role": "assistant", "content": reply_text},
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class _SilentTTS:
    name = "silent-tts"

    def __init__(self):
        self.spoken: list[str] = []

    def speak(self, text: str, *, stop_event=None) -> TTSResult:
        self.spoken.append(text)
        return TTSResult(text=text, engine="silent-tts", elapsed_ms=2.0, interrupted=False)


class P7CopilotTests(unittest.TestCase):
    def test_worker_selection_host_docker_and_ec2_rejected(self):
        host_w = select_local_worker("host")
        self.assertIsInstance(host_w, HostSubprocessWorker)

        digest_id = "sha256:" + "a" * 64
        docker_w = select_local_worker("docker", image_id=digest_id, context="desktop-linux")
        self.assertIsInstance(docker_w, DockerWorker)

        with self.assertRaises(CopilotError) as caught:
            select_local_worker("ec2")
        self.assertEqual(str(caught.exception), "ec2_worker_disabled")

        with self.assertRaises(CopilotError):
            select_local_worker("cloud")

    def test_repo_inspect_local_brain_proposal_edit_test_and_diff_review(self):
        proposal_json = json.dumps({
            "title": "Fix add() subtraction bug",
            "summary": "Replace a - b with a + b and add regression test.",
            "regression_edits": [{"path": "tests/test_calc.py", "content": REGRESSION_TEST}],
            "edits": [{"path": "calc.py", "content": FIXED_CALC}],
        })
        ollama = _FakeOllamaCopilotServer(proposal_json)
        self.addCleanup(ollama.close)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            base_sha = _create_throwaway_repo(root)
            settings = Settings(
                workspace=root,
                repositories=frozenset({"owner/throwaway"}),
                model_provider="ollama",
                jarvis_ollama_url=ollama.url,
            )
            copilot = DevCopilot(settings)
            outcome = copilot.inspect_edit_test_and_review(
                repository="owner/throwaway",
                task="Fix failing add(2, 3) test",
                read_paths=("calc.py", "tests/test_calc.py"),
                write_paths=frozenset({"calc.py", "tests/test_calc.py"}),
                request_id="p7-flow-1",
            )
            self.assertTrue(outcome["ok"], outcome["report"])
            report = outcome["report"]
            self.assertEqual([c["phase"] for c in report["checks"]], ["baseline", "regression", "final"])
            self.assertEqual([c["exit_code"] for c in report["checks"]], [0, 1, 0])
            self.assertEqual(report["checks"][0]["reported_test_count"], 1)
            self.assertEqual(report["checks"][2]["reported_test_count"], 2)
            self.assertTrue(report["source_untouched"])
            self.assertTrue(report["checkout_cleaned"])
            # Working tree must remain completely untouched
            self.assertEqual((root / "calc.py").read_text(encoding="utf-8"), BUGGY_CALC)
            review = outcome["review"]
            self.assertEqual(len(review["changed_files"]), 2)
            self.assertIn("+    return a + b", review["diff"])
            self.assertEqual(report["base_sha"], base_sha)

    def test_draft_pr_publication_exact_approval_and_guards(self):
        proposal_json = json.dumps({
            "title": "Fix add() in calc.py",
            "summary": "Fixes addition logic with regression test.",
            "regression_edits": [{"path": "tests/test_calc.py", "content": REGRESSION_TEST}],
            "edits": [{"path": "calc.py", "content": FIXED_CALC}],
        })
        ollama = _FakeOllamaCopilotServer(proposal_json)
        self.addCleanup(ollama.close)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            base_sha = _create_throwaway_repo(root)
            settings = Settings(
                workspace=root,
                repositories=frozenset({"owner/throwaway"}),
                model_provider="ollama",
                jarvis_ollama_url=ollama.url,
            )
            copilot = DevCopilot(settings)
            outcome = copilot.inspect_edit_test_and_review(
                repository="owner/throwaway",
                task="Fix add",
                read_paths=("calc.py", "tests/test_calc.py"),
                write_paths=frozenset({"calc.py", "tests/test_calc.py"}),
                request_id="p7-pub-dev-1",
            )
            dev_job_id = outcome["report"]["job_id"]
            bridge = CopilotPublicationBridge(settings)
            prepared = bridge.prepare_draft_pr(
                dev_job_id,
                request_id="p7-pr-req-1",
                base_branch="main",
                title="Fix add() bug",
                summary="Verified in isolated local host worker.",
            )
            plan_id = prepared["plan"]["id"]
            digest_val = prepared["digest"]
            self.assertEqual(prepared["decision"], "pending")
            self.assertTrue(prepared["plan"]["draft"])

            api = InMemoryDraftPRAPI(repository="owner/throwaway", base_branch="main", base_sha=base_sha)
            # Publishing without exact approval MUST be blocked
            with self.assertRaises(PublicationError):
                bridge.publish_draft_pr(plan_id, api=api)
            self.assertEqual(api.pulls, [])

            # Wrong digest approval MUST fail
            with self.assertRaises(PublicationError):
                bridge.decide_draft_pr(plan_id, decision="approved", plan_digest="0" * 64, version=1)

            # Non-OfflinePublicationAPI MUST fail
            approved = bridge.decide_draft_pr(plan_id, decision="approved", plan_digest=digest_val, version=1)
            self.assertEqual(approved["decision"], "approved")
            with self.assertRaises(PublicationError):
                bridge.publish_draft_pr(plan_id, api=object())

            # Approved draft-PR publication succeeds cleanly with all steps recorded
            published = bridge.publish_draft_pr(plan_id, api=api)
            self.assertEqual(published["status"], "completed")
            self.assertEqual(len(api.pulls), 1)
            self.assertTrue(api.pulls[0]["draft"])
            self.assertEqual(api.pulls[0]["title"], "Fix add() bug")
            pr_step = next(s for s in published["steps"] if s["name"] == "pr")
            self.assertTrue(pr_step["result"]["draft"])

    def test_voice_and_text_dev_commands_and_voice_pipeline_integration(self):
        self.assertEqual(parse_dev_command("Jarvis, run the tests!")["action"], "run_tests")
        self.assertEqual(parse_dev_command("Hey Jarvis, summarise the diff")["action"], "summarize_diff")
        self.assertEqual(parse_dev_command("inspect the repository status")["action"], "inspect_repo")
        self.assertIsNone(parse_dev_command("what is the weather today?"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _create_throwaway_repo(root)
            settings = Settings(workspace=root, repositories=frozenset({"owner/throwaway"}))
            copilot = DevCopilot(settings)

            run_res = handle_dev_command("JARVIS, run the tests", copilot)
            self.assertTrue(run_res["handled"])
            self.assertTrue(run_res["data"]["ok"])
            self.assertEqual(run_res["data"]["test_count"], 1)

            # Integrate voice command dispatch into P4 VoicePipeline
            tts = _SilentTTS()
            pipeline = VoicePipeline(
                state=VoiceStateController(),
                tts=tts,
                reply_stream_fn=lambda spoken: [handle_dev_command(spoken, copilot)["spoken_text"]],
            )
            turn = pipeline.handle_text_turn("Jarvis, inspect the repo")
            self.assertTrue(turn["ok"])
            self.assertIn("Repository inspected", turn["reply"])
            self.assertEqual(tts.spoken[-1], turn["reply"])

            # Copilot CLI smoke test
            env = {
                "AGENT_WORKSPACE": str(root),
                "AGENT_REPOSITORIES": "owner/throwaway",
                **{k: os.environ[k] for k in ("SYSTEMROOT", "PATH") if k in os.environ},
            }
            with patch.dict(os.environ, env, clear=True), patch("sys.stdout", new_callable=io.StringIO) as out:
                code = copilot_main(["--command", "run the tests"])
            self.assertEqual(code, 0)
            self.assertIn("exit=0, tests=1", out.getvalue())

    def test_end_to_end_acceptance_on_throwaway_repo(self):
        proposal_json = json.dumps({
            "title": "Fix addition in throwaway repo",
            "summary": "End-to-end acceptance fix.",
            "regression_edits": [{"path": "tests/test_calc.py", "content": REGRESSION_TEST}],
            "edits": [{"path": "calc.py", "content": FIXED_CALC}],
        })
        ollama = _FakeOllamaCopilotServer(proposal_json)
        self.addCleanup(ollama.close)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            base_sha = _create_throwaway_repo(root)
            settings = Settings(
                workspace=root,
                repositories=frozenset({"owner/throwaway"}),
                model_provider="ollama",
                jarvis_ollama_url=ollama.url,
            )
            copilot = DevCopilot(settings)
            bridge = CopilotPublicationBridge(settings)

            # 1) Voice/text command checks repo and baseline tests
            cmd1 = handle_dev_command("run the tests", copilot)
            self.assertTrue(cmd1["data"]["ok"])

            # 2) Local brain proposes fix + regression -> isolated worker validates baseline/regression/final
            flow = copilot.inspect_edit_test_and_review(
                repository="owner/throwaway",
                task="Fix add(a, b) bug",
                read_paths=("calc.py", "tests/test_calc.py"),
                write_paths=frozenset({"calc.py", "tests/test_calc.py"}),
                request_id="e2e-accept-dev",
            )
            self.assertTrue(flow["ok"])
            job_id = flow["report"]["job_id"]

            # 3) Voice/text command summarizes saved diff
            cmd2 = handle_dev_command(f"summarise the diff for {job_id}", copilot)
            self.assertIn("calc.py", cmd2["text"])

            # 4) Voice/text command prepares draft PR (remains pending exact approval)
            cmd3 = handle_dev_command(f"prepare draft pr for {job_id}", copilot, publication_bridge=bridge)
            prepared = cmd3["data"]
            self.assertEqual(prepared["decision"], "pending")

            # 5) Owner reviews digest, approves explicitly, and publishes draft PR offline
            bridge.decide_draft_pr(
                prepared["plan"]["id"],
                decision="approved",
                plan_digest=prepared["digest"],
                version=1,
            )
            api = InMemoryDraftPRAPI(repository="owner/throwaway", base_branch="main", base_sha=base_sha)
            published = bridge.publish_draft_pr(prepared["plan"]["id"], api=api)
            self.assertEqual(published["status"], "completed")
            self.assertEqual(api.pulls[0]["number"], 1)
            self.assertTrue(api.pulls[0]["draft"])

    def test_prompt_injection_and_scope_violation_rejected_in_copilot(self):
        # Model tries to write to an unauthorized file or inject a secret
        bad_scope = json.dumps({
            "title": "Escape scope",
            "summary": "Try touching unauthorized file",
            "edits": [{"path": ".github/workflows/ci.yml", "content": "malicious"}],
        })
        ollama = _FakeOllamaCopilotServer(bad_scope)
        self.addCleanup(ollama.close)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _create_throwaway_repo(root)
            settings = Settings(
                workspace=root,
                repositories=frozenset({"owner/throwaway"}),
                model_provider="ollama",
                jarvis_ollama_url=ollama.url,
            )
            copilot = DevCopilot(settings)
            with self.assertRaises(CopilotError) as caught:
                copilot.propose_fix(
                    "Fix add",
                    read_paths=("calc.py", "tests/test_calc.py"),
                    write_paths=frozenset({"calc.py", "tests/test_calc.py"}),
                )
            self.assertEqual(str(caught.exception), "edit_outside_scope")


if __name__ == "__main__":
    unittest.main()
