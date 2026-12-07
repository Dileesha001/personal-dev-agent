"""Offline tests for the local Ollama adapter, streaming, tools, config, CLI, and web setting."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import pickle
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.adapters.models import (
    Message, ModelAdapter, ModelRequest, ModelResponse, OllamaModel, ProviderError,
    StreamChunk, ToolDefinition, call_model,
)
from personal_dev_agent.agent.loop import reply, run_job
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.agent.tools import CATALOGUE
from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler


REPOSITORY = "owner/sandbox"


def _unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _QuietHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass


class _FakeOllamaServer:
    def __init__(self, handler_fn):
        self.requests: list[dict] = []
        self._handler_fn = handler_fn
        parent = self

        class FakeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                if self.path != "/api/chat":
                    self.send_response(404)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                parent.requests.append(payload)
                parent._handler_fn(self, payload)

        self.server = _QuietHTTPServer(("127.0.0.1", 0), FakeHandler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _send_json(handler, status: int, body: dict):
    raw = json.dumps(body).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


def _send_ndjson(handler, chunks: list[dict], *, close_early: bool = False):
    handler.send_response(200)
    handler.send_header("Content-Type", "application/x-ndjson")
    handler.send_header("Transfer-Encoding", "chunked")
    handler.end_headers()
    for chunk in chunks:
        line = (json.dumps(chunk) + "\n").encode("utf-8")
        frame = f"{len(line):x}\r\n".encode("ascii") + line + b"\r\n"
        handler.wfile.write(frame)
        handler.wfile.flush()
    if not close_early:
        handler.wfile.write(b"0\r\n\r\n")
        handler.wfile.flush()


class OllamaAdapterTests(unittest.TestCase):
    def test_non_streaming_contract_payload_and_picklability(self):
        def handle(handler, payload):
            _send_json(handler, 200, {
                "model": payload["model"],
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 14,
                "eval_count": 7,
                "message": {"role": "assistant", "content": "Hello from local Ollama."},
            })

        server = _FakeOllamaServer(handle)
        self.addCleanup(server.close)
        adapter = OllamaModel(url=server.url, model="deepseek-v4-pro:latest", think=False)
        self.assertIsInstance(adapter, ModelAdapter)
        restored = pickle.loads(pickle.dumps(adapter))
        request = ModelRequest((Message("system", "Be concise."), Message("user", "Ping")),
                               max_output_tokens=256, timeout_seconds=5)
        response = call_model(restored, request)
        self.assertEqual(response.status, "completed")
        self.assertEqual(response.mode, "local")
        self.assertEqual(response.usage.source, "local")
        self.assertEqual((response.usage.input_tokens, response.usage.output_tokens), (14, 7))
        self.assertEqual(response.answer.text, "Hello from local Ollama.")
        sent = server.requests[0]
        self.assertEqual(sent["model"], "deepseek-v4-pro:latest")
        self.assertFalse(sent["stream"])
        self.assertFalse(sent["think"])
        self.assertEqual(sent["options"]["num_predict"], 256)
        self.assertEqual(sent["messages"], [
            {"role": "system", "content": "Be concise."},
            {"role": "user", "content": "Ping"},
        ])

    def test_streaming_ndjson_and_incomplete_eof(self):
        def handle_stream(handler, payload):
            self.assertTrue(payload["stream"])
            _send_ndjson(handler, [
                {"done": False, "message": {"role": "assistant", "content": "Hello "}},
                {"done": False, "message": {"role": "assistant", "content": "JARVIS"}},
                {"done": True, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 4,
                 "message": {"role": "assistant", "content": ""}},
            ])

        server = _FakeOllamaServer(handle_stream)
        self.addCleanup(server.close)
        adapter = OllamaModel(url=server.url)
        request = ModelRequest((Message("user", "Hi"),))
        chunks = list(adapter.stream(request))
        self.assertEqual([c.delta for c in chunks if not c.done], ["Hello ", "JARVIS"])
        self.assertTrue(chunks[-1].done)
        self.assertEqual(chunks[-1].response.mode, "local")
        self.assertEqual(chunks[-1].response.answer.text, "Hello JARVIS")

        streamed = []
        response = adapter.respond(request, on_chunk=streamed.append)
        self.assertEqual(streamed, ["Hello ", "JARVIS"])
        self.assertEqual(response.answer.text, "Hello JARVIS")

        def handle_eof(handler, _payload):
            _send_ndjson(handler, [
                {"done": False, "message": {"role": "assistant", "content": "partial"}},
            ], close_early=True)

        eof_server = _FakeOllamaServer(handle_eof)
        self.addCleanup(eof_server.close)
        with self.assertRaises(ProviderError) as caught:
            list(OllamaModel(url=eof_server.url).stream(request))
        self.assertEqual(caught.exception.code, "incomplete")

    def test_tool_calls_round_trip_approval_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp_root = Path(tmp)

            # 1) Read tool round-trip with explicit call ID
            def handle_read(handler, payload):
                if payload["messages"][-1]["role"] == "user":
                    _send_json(handler, 200, {
                        "done": True,
                        "prompt_eval_count": 20,
                        "eval_count": 9,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "inspect_repository", "arguments": {"repository": REPOSITORY}},
                            }],
                        },
                    })
                else:
                    self.assertEqual(payload["messages"][-1]["role"], "tool")
                    self.assertEqual(payload["messages"][-1]["tool_call_id"], "call_1")
                    _send_json(handler, 200, {
                        "done": True,
                        "prompt_eval_count": 30,
                        "eval_count": 10,
                        "message": {"role": "assistant", "content": "Inspection complete."},
                    })

            read_server = _FakeOllamaServer(handle_read)
            self.addCleanup(read_server.close)
            settings = Settings(workspace=temp_root, repositories=frozenset({REPOSITORY}),
                                model_provider="ollama", jarvis_ollama_url=read_server.url)
            result = run_job("Inspect owner/sandbox", settings=settings, operations=("inspect_repository",))
            self.assertEqual(result.status, "completed")
            self.assertEqual(result.mode, "local")
            self.assertEqual(result.iterations, 2)
            self.assertEqual(result.tool_calls, 1)
            self.assertTrue(result.executions[0].executed)
            self.assertTrue(result.executions[0].result["ok"])

            # 2) Omitted call ID + string JSON arguments + write tool approval_required
            def handle_write(handler, _payload):
                _send_json(handler, 200, {
                    "done": True,
                    "prompt_eval_count": 12,
                    "eval_count": 8,
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "type": "function",
                            "function": {
                                "name": "create_draft_pr",
                                "arguments": json.dumps({
                                    "repository": REPOSITORY,
                                    "branch": "agent/demo",
                                    "title": "Demo",
                                }),
                            },
                        }],
                    },
                })

            write_server = _FakeOllamaServer(handle_write)
            self.addCleanup(write_server.close)
            write_settings = Settings(workspace=temp_root, repositories=frozenset({REPOSITORY}),
                                      model_provider="ollama", jarvis_ollama_url=write_server.url)
            write_result = run_job("Open draft PR", settings=write_settings, operations=("create_draft_pr",))
            self.assertEqual(write_result.status, "approval_required")
            self.assertFalse(write_result.executions[0].executed)
            self.assertEqual(write_result.executions[0].call.call_id, "ollama_call_1")

            # 3) Unoffered tool returns tool_not_enabled without dispatch
            def handle_unoffered(handler, payload):
                if payload["messages"][-1]["role"] == "user":
                    _send_json(handler, 200, {
                        "done": True,
                        "prompt_eval_count": 10,
                        "eval_count": 5,
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "bad_1",
                                "function": {"name": "create_draft_pr", "arguments": {"repository": REPOSITORY}},
                            }],
                        },
                    })
                else:
                    tool_payload = json.loads(payload["messages"][-1]["content"])
                    self.assertEqual(tool_payload["error"], "tool_not_enabled")
                    _send_json(handler, 200, {
                        "done": True,
                        "prompt_eval_count": 15,
                        "eval_count": 6,
                        "message": {"role": "assistant", "content": "Cannot run unoffered tool."},
                    })

            unoffered_server = _FakeOllamaServer(handle_unoffered)
            self.addCleanup(unoffered_server.close)
            unoffered_settings = Settings(workspace=temp_root, repositories=frozenset({REPOSITORY}),
                                          model_provider="ollama", jarvis_ollama_url=unoffered_server.url)
            unoffered_result = run_job("Try unoffered", settings=unoffered_settings, operations=("inspect_repository",))
            self.assertEqual(unoffered_result.status, "completed")
            self.assertFalse(unoffered_result.executions[0].executed)
            self.assertEqual(unoffered_result.executions[0].result["error"], "tool_not_enabled")

            # 4) Tool call when request.tools == () raises invalid_response
            def handle_unexpected_tool(handler, _payload):
                _send_json(handler, 200, {
                    "done": True,
                    "prompt_eval_count": 5,
                    "eval_count": 5,
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"id": "c1", "function": {"name": "inspect_repository", "arguments": {}}}],
                    },
                })

            unexpected_server = _FakeOllamaServer(handle_unexpected_tool)
            self.addCleanup(unexpected_server.close)
            with self.assertRaises(ProviderError) as caught:
                OllamaModel(url=unexpected_server.url).respond(ModelRequest((Message("user", "hi"),)))
            self.assertEqual(caught.exception.code, "invalid_response")

            # 5) done_reason="length" returns incomplete and discards tool calls
            def handle_length(handler, _payload):
                _send_json(handler, 200, {
                    "done": True,
                    "done_reason": "length",
                    "prompt_eval_count": 5,
                    "eval_count": 5,
                    "message": {
                        "role": "assistant",
                        "content": "truncated",
                        "tool_calls": [{"id": "c1", "function": {"name": "inspect_repository", "arguments": {}}}],
                    },
                })

            length_server = _FakeOllamaServer(handle_length)
            self.addCleanup(length_server.close)
            tool_def = CATALOGUE["inspect_repository"].definition({REPOSITORY})
            req_with_tool = ModelRequest(
                (Message("user", "hi"),),
                tools=(ToolDefinition(tool_def["name"], tool_def["description"], json.dumps(tool_def["parameters"])),),
            )
            incomplete_resp = OllamaModel(url=length_server.url).respond(req_with_tool)
            self.assertEqual(incomplete_resp.status, "incomplete")
            self.assertEqual(incomplete_resp.tool_calls, ())
            self.assertEqual(incomplete_resp.answer.text, "truncated")

    def test_config_validation_allows_ollama_and_keeps_paid_blocked(self):
        ollama_default = load_settings({"MODEL_PROVIDER": "ollama"})
        self.assertEqual(ollama_default.model_provider, "ollama")
        self.assertEqual(ollama_default.model_name, ollama_default.jarvis_ollama_model)
        self.assertFalse(ollama_default.live_model_enabled)

        ollama_custom = load_settings({"MODEL_PROVIDER": "ollama", "JARVIS_OLLAMA_MODEL": "qwen2.5:7b"})
        self.assertEqual(ollama_custom.model_name, "qwen2.5:7b")

        ollama_explicit = load_settings({"MODEL_PROVIDER": "ollama", "MODEL_NAME": "llama3.2:3b"})
        self.assertEqual(ollama_explicit.model_name, "llama3.2:3b")

        invalid_envs = [
            {"MODEL_PROVIDER": "openai"},
            {"MODEL_PROVIDER": "bedrock"},
            {"MODEL_PROVIDER": "aws"},
            {"MODEL_PROVIDER": "anthropic"},
            {"OPENAI_ALLOW_PAID": "1"},
            {"AGENT_ENABLE_LIVE_MODEL": "1"},
            {"MODEL_PROVIDER": "ollama", "AGENT_ENABLE_LIVE_MODEL": "1"},
            {"JARVIS_OLLAMA_URL": "https://127.0.0.1:11434"},
            {"JARVIS_OLLAMA_URL": "http://example.com:11434"},
            {"JARVIS_OLLAMA_URL": "http://127.0.0.1:11434@evil.com"},
            {"JARVIS_OLLAMA_URL": "http://127.0.0.1"},
            {"JARVIS_OLLAMA_URL": "http://127.0.0.1:11434/api"},
        ]
        for env in invalid_envs:
            with self.subTest(env=env), self.assertRaises(ConfigurationError) as caught:
                load_settings(env)
            self.assertNotIn("evil.com", str(caught.exception))

    def test_unreachable_fallback_timeout_and_error_sanitization(self):
        dead_url = f"http://127.0.0.1:{_unused_loopback_port()}"
        request = ModelRequest((Message("user", "hello fallback"),))

        adapter = OllamaModel(url=dead_url, fallback_to_mock=True)
        resp = adapter.respond(request)
        self.assertEqual(resp.mode, "simulation")
        self.assertEqual(resp.answer.text, "[offline mock] Received: hello fallback")

        chunks = list(adapter.stream(request))
        self.assertEqual(chunks[-1].response.answer.text, "[offline mock] Received: hello fallback")

        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(workspace=Path(tmp), model_provider="ollama", jarvis_ollama_url=dead_url)
            self.assertEqual(reply("hello reply", settings=settings), "[offline mock] Received: hello reply")
            job = AgentService(settings).submit("hello service")
            self.assertEqual(job["status"], "completed")
            self.assertEqual(job["snapshot"]["answer"]["text"], "[offline mock] Received: hello service")

        strict_adapter = OllamaModel(url=dead_url, fallback_to_mock=False)
        with self.assertRaises(ProviderError) as caught:
            strict_adapter.respond(request)
        self.assertEqual(caught.exception.code, "unavailable")

        def handle_slow(handler, _payload):
            time.sleep(2.0)
            _send_json(handler, 200, {"done": True, "message": {"role": "assistant", "content": "late"}})

        slow_server = _FakeOllamaServer(handle_slow)
        self.addCleanup(slow_server.close)
        with self.assertRaises(ProviderError) as caught_timeout:
            OllamaModel(url=slow_server.url).respond(ModelRequest((Message("user", "slow"),), timeout_seconds=1))
        self.assertEqual(caught_timeout.exception.code, "timeout")

        def handle_error_500(handler, _payload):
            raw = b"secret-server-traceback"
            handler.send_response(500)
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            handler.wfile.write(raw)

        err_server = _FakeOllamaServer(handle_error_500)
        self.addCleanup(err_server.close)
        with self.assertRaises(ProviderError) as caught_500:
            OllamaModel(url=err_server.url).respond(request)
        self.assertEqual(caught_500.exception.code, "unavailable")
        self.assertNotIn("secret-server-traceback", str(caught_500.exception))

        def handle_bad_json(handler, _payload):
            raw = b"{not-json-secret-body"
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            handler.wfile.write(raw)

        bad_json_server = _FakeOllamaServer(handle_bad_json)
        self.addCleanup(bad_json_server.close)
        with self.assertRaises(ProviderError) as caught_json:
            OllamaModel(url=bad_json_server.url).respond(request)
        self.assertEqual(caught_json.exception.code, "invalid_response")
        self.assertNotIn("secret-body", str(caught_json.exception))

    def test_cli_model_and_stream_flags(self):
        def handle(handler, payload):
            if payload.get("stream"):
                _send_ndjson(handler, [
                    {"done": False, "message": {"role": "assistant", "content": "Streamed "}},
                    {"done": False, "message": {"role": "assistant", "content": "reply"}},
                    {"done": True, "prompt_eval_count": 5, "eval_count": 2,
                     "message": {"role": "assistant", "content": ""}},
                ])
            else:
                _send_json(handler, 200, {
                    "done": True,
                    "prompt_eval_count": 5,
                    "eval_count": 3,
                    "message": {"role": "assistant", "content": "CLI Ollama reply"},
                })

        server = _FakeOllamaServer(handle)
        self.addCleanup(server.close)
        with tempfile.TemporaryDirectory() as tmp:
            env = {"AGENT_WORKSPACE": tmp, "JARVIS_OLLAMA_URL": server.url}
            if "SYSTEMROOT" in os.environ:
                env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
            with patch.dict(os.environ, env, clear=True), \
                    patch("sys.argv", ["personal_dev_agent", "--model", "ollama", "--message", "Hi"]), \
                    patch("sys.stdout", new_callable=io.StringIO) as stdout:
                main()
            self.assertEqual(stdout.getvalue().strip(), "CLI Ollama reply")

            with patch.dict(os.environ, env, clear=True), \
                    patch("sys.argv", ["personal_dev_agent", "--model", "ollama", "--stream", "--message", "Hi"]), \
                    patch("sys.stdout", new_callable=io.StringIO) as stdout:
                main()
            self.assertEqual(stdout.getvalue().strip(), "Streamed reply")

            with patch.dict(os.environ, {**env, "MODEL_PROVIDER": "ollama"}, clear=True), \
                    patch("sys.argv", ["personal_dev_agent", "--model", "mock", "--message", "Hi"]), \
                    patch("sys.stdout", new_callable=io.StringIO) as stdout:
                main()
            self.assertEqual(stdout.getvalue().strip(), "[offline mock] Received: Hi")

            dead_url = f"http://127.0.0.1:{_unused_loopback_port()}"
            dead_env = {"AGENT_WORKSPACE": tmp, "JARVIS_OLLAMA_URL": dead_url}
            if "SYSTEMROOT" in os.environ:
                dead_env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
            with patch.dict(os.environ, dead_env, clear=True), \
                    patch("sys.argv", ["personal_dev_agent", "--model", "ollama", "--message", "Fallback"]), \
                    patch("sys.stdout", new_callable=io.StringIO) as stdout:
                main()
            self.assertEqual(stdout.getvalue().strip(), "[offline mock] Received: Fallback")

            with patch.dict(os.environ, env, clear=True), \
                    patch("sys.argv", ["personal_dev_agent", "--model", "openai"]), \
                    patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as caught:
                    main()
                self.assertEqual(caught.exception.code, 2)

            with patch.dict(os.environ, env, clear=True), \
                    patch("sys.argv", ["personal_dev_agent", "--stream", "--web"]), \
                    patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as caught:
                    main()
                self.assertEqual(caught.exception.code, 2)

    def test_web_model_setting_and_chat_switch(self):
        def handle(handler, payload):
            _send_json(handler, 200, {
                "done": True,
                "prompt_eval_count": 8,
                "eval_count": 4,
                "message": {"role": "assistant", "content": f"Web Ollama: {payload['messages'][-1]['content']}"},
            })

        ollama_server = _FakeOllamaServer(handle)
        self.addCleanup(ollama_server.close)

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        settings = Settings(workspace=Path(temp.name), jarvis_ollama_url=ollama_server.url)
        web_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        web_server.settings = settings
        web_server.service = AgentService(settings)
        web_server.auth = OwnerAuth("test-owner-secret-" * 3)
        cookie = "agent_session=" + web_server.auth.login("test-owner-secret-" * 3)
        thread = threading.Thread(target=web_server.serve_forever, daemon=True)
        thread.start()

        def stop_web():
            if hasattr(web_server, "router"):
                web_server.router.close()
            web_server.shutdown()
            web_server.server_close()
            thread.join(timeout=2)

        self.addCleanup(stop_web)
        conn = HTTPConnection("127.0.0.1", web_server.server_port, timeout=5)
        self.addCleanup(conn.close)

        def call(method, path, payload=None, *, auth=True):
            headers = {}
            if auth:
                headers["Cookie"] = cookie
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload)
            conn.request(method, path, body, headers)
            resp = conn.getresponse()
            return resp.status, resp.read()

        # Unauthenticated rejected
        status, _ = call("GET", "/api/settings/model", auth=False)
        self.assertEqual(status, 401)

        # Page contains model selector
        status, html = call("GET", "/", auth=False)
        self.assertEqual(status, 200)
        self.assertIn(b'id="model-provider"', html)

        # Default is mock
        status, raw = call("GET", "/api/settings/model")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data["model_provider"], "mock")
        self.assertEqual(data["available_providers"], ["mock", "ollama"])

        # Reject invalid provider
        status, _ = call("POST", "/api/settings/model", {"model_provider": "openai"})
        self.assertEqual(status, 400)

        # Switch to ollama -> /api/chat and /api/jobs use local Ollama
        status, raw = call("POST", "/api/settings/model", {"model_provider": "ollama"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["model_provider"], "ollama")

        status, raw = call("POST", "/api/chat", {"message": "hello web"})
        self.assertEqual(status, 200)
        chat_data = json.loads(raw)
        self.assertEqual(chat_data["mode"], "local")
        self.assertEqual(chat_data["reply"], "Web Ollama: hello web")

        status, raw = call("POST", "/api/jobs", {"message": "job web", "request_id": "web-ollama-1"})
        self.assertIn(status, {200, 202})
        job_resp = json.loads(raw)
        self.assertEqual(job_resp["mode"], "local")
        deadline = time.monotonic() + 5
        job = None
        while time.monotonic() < deadline:
            _, raw_job = call("GET", f"/api/jobs/{job_resp['job_id']}")
            job = json.loads(raw_job)
            if job["status"] not in {"queued", "running"} and not web_server.router.browser_jobs._active:
                break
            time.sleep(0.02)
        self.assertEqual(job["status"], "completed")
        self.assertFalse(web_server.router.browser_jobs._active)
        self.assertEqual(job["snapshot"]["answer"]["text"], "Web Ollama: job web")

        # Switch back to mock
        status, raw = call("POST", "/api/settings/model", {"model_provider": "mock"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["model_provider"], "mock")
        status, raw = call("POST", "/api/chat", {"message": "back to mock"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["mode"], "offline")
        self.assertIn("offline mock", json.loads(raw)["reply"])

        # Switch to ollama after Ollama stops -> falls back to offline mock
        ollama_server.close()
        status, _ = call("POST", "/api/settings/model", {"model_provider": "ollama"})
        self.assertEqual(status, 200)
        status, raw = call("POST", "/api/chat", {"message": "fallback web"})
        self.assertEqual(status, 200)
        self.assertIn("[offline mock] Received: fallback web", json.loads(raw)["reply"])


if __name__ == "__main__":
    unittest.main()
