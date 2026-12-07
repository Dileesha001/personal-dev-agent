"""Offline tests for JARVIS P2 tool registry, local/web/file/app/notes/risky tools, and approvals."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import pickle
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from personal_dev_agent.adapters.models.contract import ToolDefinition
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.state import StateConflict
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.tools import (
    ApprovalRequiredError, LocalToolConnector, NotesTodoStore, ShellPolicy,
    ToolContext, ToolPolicyError, build_default_registry,
)

EXPECTED_TOOLS = {
    "get_time", "get_system_status", "get_battery", "get_disk_usage",
    "web_search", "wikipedia_summary", "get_weather", "fetch_rss",
    "list_files", "read_file", "search_files",
    "clipboard_read", "clipboard_write", "open_app", "open_url", "set_volume", "media_control",
    "note_list", "note_add", "note_delete", "todo_list", "todo_add", "todo_complete", "todo_delete",
    "write_file", "delete_file", "run_shell", "git_commit", "git_push",
}


class _QuietHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass


class _FakeOllamaServer:
    def __init__(self, handler_fn):
        self._handler_fn = handler_fn
        parent = self

        class FakeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                body = json.dumps(parent._handler_fn(payload)).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = _QuietHTTPServer(("127.0.0.1", 0), FakeHandler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class _SingleCallModel:
    """Picklable single tool-call test adapter for OfflineRunner."""

    def __init__(self, tool_name: str, arguments: dict):
        self.tool_name = tool_name
        self.arguments = arguments

    def respond(self, _request):
        from personal_dev_agent.adapters.models.contract import ModelResponse, TokenUsage, ToolCall

        return ModelResponse(
            "tool_calls",
            TokenUsage(5, 5, "local"),
            "local",
            tool_calls=(ToolCall("c_risky", self.tool_name, json.dumps(self.arguments)),),
        )


def _valid_sample_args(name: str) -> dict:
    samples = {
        "get_time": {},
        "get_system_status": {},
        "get_battery": {},
        "get_disk_usage": {},
        "web_search": {"query": "python"},
        "wikipedia_summary": {"topic": "Python"},
        "get_weather": {"location": "Colombo"},
        "fetch_rss": {"url": "https://example.com/feed.xml"},
        "list_files": {},
        "read_file": {"path": "sample.txt"},
        "search_files": {"query": "hello"},
        "clipboard_read": {},
        "clipboard_write": {"text": "copied"},
        "open_app": {"app": "notepad"},
        "open_url": {"url": "https://example.com"},
        "set_volume": {"action": "up", "steps": 2},
        "media_control": {"action": "play_pause"},
        "note_list": {},
        "note_add": {"title": "Note", "content": "Body"},
        "note_delete": {"note_id": 1},
        "todo_list": {},
        "todo_add": {"title": "Task"},
        "todo_complete": {"todo_id": 1},
        "todo_delete": {"todo_id": 1},
        "write_file": {"path": "new.txt", "content": "hi"},
        "delete_file": {"path": "sample.txt"},
        "run_shell": {"command": ["echo", "hi"]},
        "git_commit": {"message": "feat: test", "paths": ["sample.txt"]},
        "git_push": {"branch": "jarvis-test"},
    }
    return samples[name]


class P2ToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / "sample.txt").write_text("hello world\n", encoding="utf-8")
        self.registry = build_default_registry()

    def tearDown(self):
        self.temp.cleanup()

    def test_registry_schema_and_policy_for_every_tool(self):
        self.assertEqual(set(self.registry.names()), EXPECTED_TOOLS)
        self.assertEqual(len(self.registry.names()), 29)
        context = ToolContext(workspace=self.root)
        expected_pairs = {"read": "auto", "low": "auto_logged", "risky": "approve_exact"}

        connector = LocalToolConnector(workspace=str(self.root))
        self.assertEqual(pickle.loads(pickle.dumps(connector)).workspace, str(self.root))

        for spec in self.registry.list_specs():
            with self.subTest(tool=spec.name):
                defn = spec.to_tool_definition()
                self.assertIsInstance(defn, ToolDefinition)
                self.assertFalse(spec.parameters["additionalProperties"])
                self.assertEqual(expected_pairs[spec.risk], spec.approval_mode)
                self.assertTrue(0.5 <= spec.timeout <= 60.0)

                valid_args = _valid_sample_args(spec.name)
                self.assertIsInstance(self.registry.validate_call(spec.name, valid_args, context), dict)

                with self.assertRaises(ValueError):
                    self.registry.validate_call(spec.name, {**valid_args, "unexpected": "x"}, context)

                for req in spec.parameters["required"]:
                    bad = dict(valid_args)
                    bad[req] = 12345 if spec.parameters["properties"][req]["type"] != "integer" else "not-int"
                    with self.assertRaises(ValueError):
                        self.registry.validate_call(spec.name, bad, context)

                if spec.risk == "risky":
                    self.assertTrue(spec.requires_approval)
                    with self.assertRaises(ApprovalRequiredError):
                        self.registry.execute(spec.name, valid_args, context, approved=False)
                else:
                    self.assertFalse(spec.requires_approval)

    def test_system_tools(self):
        context = ToolContext(workspace=self.root)
        t_local = self.registry.execute("get_time", {}, context)
        t_utc = self.registry.execute("get_time", {"utc": True}, context)
        self.assertTrue(t_local["ok"])
        self.assertTrue(t_utc["ok"])
        self.assertIn("UTC", t_utc["timezone"])

        sys_res = self.registry.execute("get_system_status", {}, context)
        self.assertTrue(sys_res["ok"])
        self.assertGreaterEqual(sys_res["cpu_count"], 1)

        bat_res = self.registry.execute("get_battery", {}, context)
        self.assertIn("status", bat_res)
        self.assertTrue(bat_res["evidence"].startswith("LOCAL:"))

        disk_res = self.registry.execute("get_disk_usage", {"path": "."}, context)
        self.assertTrue(disk_res["ok"])
        self.assertGreater(disk_res["total_gb"], 0)
        with self.assertRaises(ToolPolicyError):
            self.registry.execute("get_disk_usage", {"path": "../outside"}, context)

    def test_web_tools_with_fake_http_and_ssrf_xxe_guards(self):
        def fake_http(url: str, _timeout: float, _max_bytes: int) -> bytes:
            if "api.duckduckgo.com" in url:
                return json.dumps({
                    "Heading": "Python",
                    "AbstractText": "Python is a programming language.",
                    "AbstractURL": "https://python.org",
                    "RelatedTopics": [{"Text": "Docs", "FirstURL": "https://docs.python.org"}],
                }).encode("utf-8")
            if "en.wikipedia.org" in url:
                return json.dumps({
                    "title": "Python",
                    "description": "Programming language",
                    "extract": "Python was created by Guido van Rossum.",
                    "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Python"}},
                }).encode("utf-8")
            if "geocoding-api.open-meteo.com" in url:
                return json.dumps({
                    "results": [{"name": "Colombo", "admin1": "Western", "country": "Sri Lanka", "latitude": 6.93, "longitude": 79.85}]
                }).encode("utf-8")
            if "api.open-meteo.com" in url:
                return json.dumps({
                    "current": {"temperature_2m": 29.5, "apparent_temperature": 33.0, "relative_humidity_2m": 78, "wind_speed_10m": 12.4},
                    "daily": {"time": ["2026-12-07"], "temperature_2m_max": [31.0], "temperature_2m_min": [25.0], "precipitation_probability_max": [40]},
                }).encode("utf-8")
            if url == "https://news.example.com/rss.xml":
                return (
                    b"<rss version='2.0'><channel><title>Example RSS</title>"
                    b"<item><title>Item One</title><link>https://news.example.com/1</link><pubDate>Mon</pubDate></item>"
                    b"</channel></rss>"
                )
            if url == "https://news.example.com/atom.xml":
                return (
                    b"<feed xmlns='http://www.w3.org/2005/Atom'><title>Example Atom</title>"
                    b"<entry><title>Atom Entry</title><link href='https://news.example.com/a1'/><updated>2026-12-07</updated></entry>"
                    b"</feed>"
                )
            if url == "https://evil.example.com/xxe.xml":
                return b"<?xml version='1.0'?><!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><rss><channel/></rss>"
            raise AssertionError(f"Unexpected URL: {url}")

        context = ToolContext(workspace=self.root, http_get=fake_http)

        ddg = self.registry.execute("web_search", {"query": "python", "max_results": 3}, context)
        self.assertTrue(ddg["ok"])
        self.assertEqual(ddg["heading"], "Python")

        wiki = self.registry.execute("wikipedia_summary", {"topic": "Python"}, context)
        self.assertTrue(wiki["ok"])
        self.assertIn("Guido", wiki["extract"])

        weather = self.registry.execute("get_weather", {"location": "Colombo"}, context)
        self.assertTrue(weather["ok"])
        self.assertIn("Colombo", weather["location"])

        rss = self.registry.execute("fetch_rss", {"url": "https://news.example.com/rss.xml"}, context)
        self.assertEqual(rss["items"][0]["title"], "Item One")

        atom = self.registry.execute("fetch_rss", {"url": "https://news.example.com/atom.xml"}, context)
        self.assertEqual(atom["items"][0]["title"], "Atom Entry")

        for bad_url in (
            "https://127.0.0.1/feed",
            "https://169.254.169.254/latest",
            "https://localhost/feed",
            "http://news.example.com/rss.xml",
            "https://evil.example.com/xxe.xml",
        ):
            with self.subTest(bad_url=bad_url), self.assertRaises(ToolPolicyError):
                self.registry.execute("fetch_rss", {"url": bad_url}, context)

    def test_file_tools_exclusion_traversal_and_redaction(self):
        secret = "ghp_1234567890abcdefghijklmnop"
        (self.root / "src").mkdir()
        (self.root / "src" / "notes.txt").write_text(f"token={secret}\nalpha match\n", encoding="utf-8")
        (self.root / ".env").write_text("OPENAI_API_KEY=sk-secretvalue1234567890\n", encoding="utf-8")
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
        (self.root / ".venv-voice").mkdir()
        (self.root / ".venv-voice" / "secret.txt").write_text("alpha match\n", encoding="utf-8")

        context = ToolContext(workspace=self.root, redactor=SecretRedactor({}))
        listed = self.registry.execute("list_files", {"path": "."}, context)
        names = [item["name"] for item in listed["entries"]]
        self.assertIn("sample.txt", names)
        self.assertIn("src", names)
        for hidden in (".env", ".git", ".venv-voice"):
            self.assertNotIn(hidden, names)

        read_res = self.registry.execute("read_file", {"path": "src/notes.txt"}, context)
        self.assertTrue(read_res["ok"])
        self.assertNotIn(secret, read_res["content"])
        self.assertIn("[REDACTED]", read_res["content"])

        search_res = self.registry.execute("search_files", {"query": "alpha"}, context)
        self.assertEqual(len(search_res["matches"]), 1)
        self.assertEqual(search_res["matches"][0]["path"], "src/notes.txt")
        self.assertNotIn(secret, search_res["evidence"])

        for bad_path in (".env", ".git/config", ".venv-voice/secret.txt", "../escape.txt", "C:\\Windows\\win.ini"):
            with self.subTest(bad_path=bad_path), self.assertRaises(ToolPolicyError):
                self.registry.execute("read_file", {"path": bad_path}, context)

    def test_app_tools_with_injected_hooks(self):
        launched = []
        opened_urls = []
        keys_sent = []
        clipboard = {"value": "Authorization: Bearer secret-clipboard-token-999"}

        context = ToolContext(
            workspace=self.root,
            redactor=SecretRedactor({}),
            app_launcher=launched.append,
            url_opener=lambda u: opened_urls.append(u) or True,
            key_sender=lambda vk, steps: keys_sent.append((vk, steps)),
            clipboard_get=lambda: clipboard["value"],
            clipboard_set=lambda v: clipboard.__setitem__("value", v),
        )

        app_res = self.registry.execute("open_app", {"app": "notepad"}, context)
        self.assertTrue(app_res["evidence"].startswith("LOCAL [logged]:"))
        self.assertEqual(launched, [["notepad.exe"]])
        with self.assertRaises(ValueError):
            self.registry.execute("open_app", {"app": "powershell"}, context)

        url_res = self.registry.execute("open_url", {"url": "https://example.org/docs"}, context)
        self.assertTrue(url_res["ok"])
        self.assertEqual(opened_urls, ["https://example.org/docs"])
        for bad_url in ("file:///C:/Windows/System32", "javascript:alert(1)"):
            with self.assertRaises(ToolPolicyError):
                self.registry.execute("open_url", {"url": bad_url}, context)

        self.registry.execute("set_volume", {"action": "up", "steps": 3}, context)
        self.registry.execute("media_control", {"action": "next"}, context)
        self.assertEqual(keys_sent, [(0xAF, 3), (0xB0, 1)])
        with self.assertRaises(ValueError):
            self.registry.execute("set_volume", {"action": "up", "steps": 50}, context)

        clip_read = self.registry.execute("clipboard_read", {}, context)
        self.assertNotIn("secret-clipboard-token-999", clip_read["text"])
        self.assertIn("[REDACTED]", clip_read["text"])

        clip_write = self.registry.execute("clipboard_write", {"text": "hello clip"}, context)
        self.assertTrue(clip_write["evidence"].startswith("LOCAL [logged]:"))
        self.assertEqual(clipboard["value"], "hello clip")

    def test_notes_and_todo_crud_redaction_and_persistence(self):
        db_path = self.root / "data" / "jarvis_notes.sqlite3"
        context = ToolContext(workspace=self.root, notes_db_path=db_path, redactor=SecretRedactor({}))

        added = self.registry.execute(
            "note_add",
            {"title": "Keys", "content": "Never store sk-supersecret1234567890", "tags": "sec"},
            context,
        )
        self.assertTrue(added["evidence"].startswith("LOCAL [logged]:"))
        note_id = added["note"]["id"]

        listed = self.registry.execute("note_list", {"query": "Keys"}, context)
        self.assertEqual(len(listed["notes"]), 1)
        self.assertNotIn("sk-supersecret1234567890", listed["notes"][0]["content"])
        self.assertIn("[REDACTED]", listed["notes"][0]["content"])

        reopened = NotesTodoStore(db_path, workspace=self.root)
        self.assertEqual(len(reopened.list_notes()), 1)

        deleted = self.registry.execute("note_delete", {"note_id": note_id}, context)
        self.assertTrue(deleted["ok"])
        missing_note = self.registry.execute("note_delete", {"note_id": 999}, context)
        self.assertFalse(missing_note["ok"])

        todo = self.registry.execute("todo_add", {"title": "Review PR", "due": "today"}, context)
        todo_id = todo["todo"]["id"]
        self.assertEqual(len(self.registry.execute("todo_list", {}, context)["todos"]), 1)
        self.assertTrue(self.registry.execute("todo_complete", {"todo_id": todo_id}, context)["ok"])
        self.assertEqual(len(self.registry.execute("todo_list", {"include_done": False}, context)["todos"]), 0)
        self.assertEqual(len(self.registry.execute("todo_list", {"include_done": True}, context)["todos"]), 1)
        self.assertTrue(self.registry.execute("todo_delete", {"todo_id": todo_id}, context)["ok"])
        self.assertFalse(self.registry.execute("todo_complete", {"todo_id": 999}, context)["ok"])

    def test_shell_policy_and_risky_tools(self):
        # Allow-list & deny-list checks
        self.assertEqual(ShellPolicy.validate(["echo", "hello"]), ["echo", "hello"])
        self.assertEqual(ShellPolicy.validate(["git", "status"]), ["git", "status"])
        self.assertEqual(ShellPolicy.validate(["python", "--version"]), ["python", "--version"])
        for bad_cmd in (
            ["rm", "-rf", "."],
            ["powershell", "-Command", "dir"],
            ["cmd", "/c", "dir"],
            ["curl", "https://example.com"],
            ["shutdown", "/s"],
            ["del", "sample.txt"],
            ["echo", "hi && whoami"],
            ["echo", "hi | findstr h"],
            ["echo", "hi;ls"],
            ["echo", "hi>out.txt"],
            ["echo", "$(whoami)"],
            ["python", "-c", "print(1)"],
            ["git", "push", "origin", "main"],
            ["git", "-c", "core.editor=evil", "status"],
            ["uv", "run", "python"],
        ):
            with self.subTest(bad_cmd=bad_cmd), self.assertRaises(ToolPolicyError):
                ShellPolicy.validate(bad_cmd)

        with patch.dict(os.environ, {**os.environ, "OPENAI_API_KEY": "sk-secret1234567890"}):
            env = ShellPolicy.sanitized_env()
            self.assertNotIn("OPENAI_API_KEY", env)
            redacted = ShellPolicy.redact_output(
                "Bearer tok1234567890 ghp_1234567890abcdefghijklmnop",
                SecretRedactor({}),
            )
            self.assertNotIn("tok1234567890", redacted)
            self.assertNotIn("ghp_1234567890", redacted)

        context = ToolContext(workspace=self.root, redactor=SecretRedactor({}))

        # write_file + overwrite guard + delete_file
        w1 = self.registry.execute("write_file", {"path": "sub/hello.txt", "content": "v1"}, context, approved=True)
        self.assertTrue(w1["ok"])
        with self.assertRaises(ToolPolicyError):
            self.registry.execute("write_file", {"path": "sub/hello.txt", "content": "v2"}, context, approved=True)
        w2 = self.registry.execute(
            "write_file",
            {"path": "sub/hello.txt", "content": "v2", "overwrite": True},
            context,
            approved=True,
        )
        self.assertTrue(w2["ok"])
        self.assertEqual((self.root / "sub" / "hello.txt").read_text(encoding="utf-8"), "v2")

        for bad_target in (".env", ".git/hooks", "../outside.txt"):
            with self.assertRaises(ToolPolicyError):
                self.registry.execute("write_file", {"path": bad_target, "content": "x"}, context, approved=True)

        d1 = self.registry.execute("delete_file", {"path": "sub/hello.txt"}, context, approved=True)
        self.assertTrue(d1["ok"])
        self.assertFalse((self.root / "sub" / "hello.txt").exists())
        with self.assertRaises(ToolPolicyError):
            self.registry.execute("delete_file", {"path": "sub"}, context, approved=True)

        # run_shell
        sh = self.registry.execute("run_shell", {"command": [Path(sys.executable).name.replace(".exe", ""), "--version"]}, context, approved=True)
        self.assertTrue(sh["ok"])

        # git_commit & git_push with a real local bare remote
        bare = self.root / "bare_remote.git"
        repo = self.root / "repo"
        bare.mkdir()
        repo.mkdir()
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "init", "-b", "jarvis-feature"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Jarvis Test"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "jarvis@example.local"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=repo, check=True, capture_output=True)
        (repo / "tracked.txt").write_text("hello git\n", encoding="utf-8")

        repo_ctx = ToolContext(workspace=repo, redactor=SecretRedactor({}))
        commit_res = self.registry.execute(
            "git_commit",
            {"message": "feat: add tracked file", "paths": ["tracked.txt"]},
            repo_ctx,
            approved=True,
        )
        self.assertTrue(commit_res["ok"])

        with self.assertRaises(ToolPolicyError):
            self.registry.execute("git_commit", {"message": "bad", "paths": [".env"]}, repo_ctx, approved=True)

        push_res = self.registry.execute("git_push", {"branch": "jarvis-feature"}, repo_ctx, approved=True)
        self.assertTrue(push_res["ok"])
        for bad_branch in ("main", "master", "--force", "../bad"):
            with self.assertRaises(ToolPolicyError):
                self.registry.execute("git_push", {"branch": bad_branch}, repo_ctx, approved=True)

    def test_end_to_end_ollama_read_and_risky_approval_flow(self):
        # 1) Read-only tool auto-executes via AgentService + fake Ollama
        def handle_read_turn(payload):
            if payload["messages"][-1]["role"] == "user":
                return {
                    "done": True,
                    "prompt_eval_count": 12,
                    "eval_count": 6,
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"id": "call_time", "function": {"name": "get_time", "arguments": {}}}],
                    },
                }
            tool_res = json.loads(payload["messages"][-1]["content"])
            self.assertTrue(tool_res["ok"])
            self.assertTrue(tool_res["evidence"].startswith("LOCAL:"))
            return {
                "done": True,
                "prompt_eval_count": 20,
                "eval_count": 8,
                "message": {"role": "assistant", "content": "It is checked locally."},
            }

        read_server = _FakeOllamaServer(handle_read_turn)
        self.addCleanup(read_server.close)
        settings = Settings(workspace=self.root, model_provider="ollama", jarvis_ollama_url=read_server.url)
        service = AgentService(settings)
        job = service.submit("What time is it?", registry=self.registry)
        self.assertEqual(job["status"], "completed")
        self.assertEqual(job["snapshot"]["answer"]["text"], "It is checked locally.")
        self.assertEqual(job["tools"][0]["state"], "succeeded")

        # 2) Risky tool pauses at approval_required, executes once after owner approval, blocks replay
        def handle_write_turn(_payload):
            return {
                "done": True,
                "prompt_eval_count": 15,
                "eval_count": 10,
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "call_write",
                        "function": {
                            "name": "write_file",
                            "arguments": {"path": "approved.txt", "content": "approved content"},
                        },
                    }],
                },
            }

        write_server = _FakeOllamaServer(handle_write_turn)
        self.addCleanup(write_server.close)
        write_settings = Settings(workspace=self.root, model_provider="ollama", jarvis_ollama_url=write_server.url)
        write_service = AgentService(write_settings)
        pending = write_service.submit("Create approved.txt", registry=self.registry)
        self.assertEqual(pending["status"], "approval_required")
        self.assertFalse((self.root / "approved.txt").exists())

        approval_id = pending["approvals"][0]["id"]
        review = write_service.store.review_approval(approval_id)
        self.assertTrue(review["effects"].startswith("LOCAL ACTION:"))
        self.assertEqual(review["plan"]["mode"], "local")

        write_service.decide_approval(
            approval_id,
            decision="approved",
            digest=review["plan_digest"],
            version=review["plan_version"],
        )
        resumed = write_service.resume_approved(approval_id)
        self.assertEqual(resumed["status"], "completed")
        self.assertEqual((self.root / "approved.txt").read_text(encoding="utf-8"), "approved content")
        self.assertEqual(resumed["tools"][0]["state"], "succeeded")

        with self.assertRaises(StateConflict):
            write_service.resume_approved(approval_id)

        # 3) Every risky tool stops at approval_required without executing when proposed in run_job
        from personal_dev_agent.agent.loop import run_job

        for risky_name in ("write_file", "delete_file", "run_shell", "git_commit", "git_push"):
            with self.subTest(risky_tool=risky_name):
                res = run_job(
                    f"Propose {risky_name}",
                    settings=Settings(workspace=self.root),
                    provider=_SingleCallModel(risky_name, _valid_sample_args(risky_name)),
                    operations=(risky_name,),
                    registry=self.registry,
                )
                self.assertEqual(res.status, "approval_required")
                self.assertFalse(res.executions[0].executed)
                self.assertEqual(res.executions[0].result["error"], "approval_required")


if __name__ == "__main__":
    unittest.main()
