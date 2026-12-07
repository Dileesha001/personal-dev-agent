"""Offline tests for P5 JARVIS web UI streaming, voice orb proxy, tool activity, tray, and remote tunnel."""
import asyncio
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.voice.service import VoiceHTTPServer, VoicePipeline
from personal_dev_agent.voice.state import VoiceStateController
from personal_dev_agent.voice.stt import TranscriptionResult
from personal_dev_agent.voice.tts import TTSResult
from personal_dev_agent.web.api import Router
from personal_dev_agent.web.asgi import Application, WebSettings
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler
from personal_dev_agent.web.tray import MENU_ITEMS, TrayConfig, TrayController, main as tray_main
from personal_dev_agent.web.tunnel import (
    build_cloudflare_command, build_tailscale_command, remote_access_status, validate_remote_origin,
)


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _parse_sse(raw_bytes: bytes) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    text = raw_bytes.decode("utf-8")
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


class _FakeOllamaStreamServer:
    def __init__(self):
        class FakeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                if self.path != "/api/chat":
                    self.send_response(404)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                _ = json.loads(self.rfile.read(length).decode("utf-8"))
                chunks = [
                    {"done": False, "message": {"role": "assistant", "content": "Hello "}},
                    {"done": False, "message": {"role": "assistant", "content": "Sir."}},
                    {"done": True, "done_reason": "stop", "prompt_eval_count": 12, "eval_count": 4,
                     "message": {"role": "assistant", "content": ""}},
                ]
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for item in chunks:
                    line = (json.dumps(item) + "\n").encode("utf-8")
                    self.wfile.write(f"{len(line):x}\r\n".encode("ascii") + line + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class _FakeSTT:
    name = "fake-stt"

    def transcribe(self, audio_pcm: bytes, *, sample_rate: int = 16000) -> TranscriptionResult:
        return TranscriptionResult(text="check system time", language="en", duration_seconds=0.5, elapsed_ms=4.0, engine="fake-stt")


class _FakeTTS:
    name = "fake-tts"

    def __init__(self):
        self.spoken: list[str] = []

    def speak(self, text: str, *, stop_event=None) -> TTSResult:
        self.spoken.append(text)
        return TTSResult(text=text, engine="fake-tts", elapsed_ms=3.0, interrupted=False)


def _start_web_server(settings: Settings):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.settings = settings
    server.service = AgentService(settings)
    server.auth = OwnerAuth("p5-owner-secret-" * 3)
    cookie = "agent_session=" + server.auth.login("p5-owner-secret-" * 3)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, cookie, thread


def _stop_web_server(server, thread):
    if hasattr(server, "router"):
        server.router.close()
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


class P5UiTests(unittest.TestCase):
    def test_streaming_chat_sse_mock_ollama_and_persistence(self):
        ollama = _FakeOllamaStreamServer()
        self.addCleanup(ollama.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = Settings(workspace=Path(tmp.name), jarvis_ollama_url=ollama.url)
        server, cookie, thread = _start_web_server(settings)
        self.addCleanup(_stop_web_server, server, thread)

        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        self.addCleanup(conn.close)

        def call(method, path, payload=None, *, auth=True, headers=None):
            hdrs = dict(headers or {})
            if auth:
                hdrs["Cookie"] = cookie
            body = None
            if payload is not None:
                hdrs["Content-Type"] = "application/json"
                body = json.dumps(payload)
            conn.request(method, path, body, hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()

        # Auth and HTTP method enforcement
        status, _, _ = call("POST", "/api/chat/stream", {"message": "hi"}, auth=False)
        self.assertEqual(status, 401)
        status, hdrs, _ = call("GET", "/api/chat/stream")
        self.assertEqual(status, 405)
        self.assertEqual(hdrs.get("allow"), "POST")
        status, _, _ = call("POST", "/api/chat/stream", {"message": "hi", "extra": 1})
        self.assertEqual(status, 400)

        # Mock streaming SSE + persistence + idempotency
        status, hdrs, raw = call("POST", "/api/chat/stream", {
            "message": "hello stream",
            "request_id": "sse-mock-1",
        })
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", hdrs.get("content-type", ""))
        events = _parse_sse(raw)
        self.assertEqual(events[0][0], "start")
        token_events = [item for item in events if item[0] == "token"]
        self.assertGreaterEqual(len(token_events), 2)
        self.assertEqual(events[-1][0], "done")
        done_payload = events[-1][1]
        self.assertEqual(done_payload["status"], "completed")
        self.assertEqual(done_payload["mode"], "offline")
        self.assertIn("hello stream", done_payload["reply"])
        job_id = done_payload["job_id"]
        conv_id = done_payload["conversation_id"]

        # Same request_id replays saved response cleanly; conflicting payload returns 409
        status, _, replay_raw = call("POST", "/api/chat/stream", {
            "message": "hello stream",
            "request_id": "sse-mock-1",
        })
        self.assertEqual(status, 200)
        replay_events = _parse_sse(replay_raw)
        self.assertTrue(replay_events[0][1].get("replayed"))
        self.assertEqual(replay_events[-1][1]["job_id"], job_id)
        status, _, _ = call("POST", "/api/chat/stream", {
            "message": "different text",
            "request_id": "sse-mock-1",
        })
        self.assertEqual(status, 409)

        # Switch to Ollama and stream NDJSON deltas end-to-end
        status, _, _ = call("POST", "/api/settings/model", {"model_provider": "ollama"})
        self.assertEqual(status, 200)
        status, _, ollama_raw = call("POST", "/api/chat/stream", {
            "message": "status report",
            "conversation_id": conv_id,
            "request_id": "sse-ollama-1",
        })
        self.assertEqual(status, 200)
        ollama_events = _parse_sse(ollama_raw)
        deltas = [p["delta"] for ev, p in ollama_events if ev == "token"]
        self.assertEqual(deltas, ["Hello ", "Sir."])
        self.assertEqual(ollama_events[-1][1]["mode"], "local")
        self.assertEqual(ollama_events[-1][1]["reply"], "Hello Sir.")
        self.assertEqual(len(server.service.store.history(conversation_id=conv_id)["jobs"]), 2)

    def test_streaming_chat_asgi_and_capacity_release(self):
        async def run_test():
            with tempfile.TemporaryDirectory() as tmp:
                settings = Settings(workspace=Path(tmp))
                service = AgentService(settings)
                auth = OwnerAuth("asgi-stream-secret-" * 3)
                origin = "https://agent.example"
                router = Router(origin=origin, auth=auth, service=service)
                app = Application(router, WebSettings(origin, body_timeout=0.5, request_timeout=5.0))
                cookie = "agent_session=" + auth.login("asgi-stream-secret-" * 3)
                try:
                    body = json.dumps({"message": "asgi hello", "request_id": "asgi-sse-1"}).encode()
                    headers = [
                        (b"host", b"agent.example"),
                        (b"origin", origin.encode()),
                        (b"cookie", cookie.encode()),
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ]
                    scope = {
                        "type": "http", "asgi": {"version": "3.0"}, "method": "POST",
                        "path": "/api/chat/stream", "raw_path": b"/api/chat/stream",
                        "query_string": b"", "scheme": "https", "headers": headers,
                    }
                    queue = asyncio.Queue()
                    queue.put_nowait({"type": "http.request", "body": body})
                    sent = []
                    await app(scope, queue.get, lambda ev: sent.append(ev) or asyncio.sleep(0))
                    self.assertEqual(sent[0]["status"], 200)
                    raw_stream = b"".join(ev.get("body", b"") for ev in sent[1:])
                    events = _parse_sse(raw_stream)
                    self.assertEqual(events[0][0], "start")
                    self.assertEqual(events[-1][0], "done")
                    self.assertIn("asgi hello", events[-1][1]["reply"])
                    # Capacity semaphore must be free for next request
                    self.assertTrue(router._jobs.acquire(blocking=False))
                    router._jobs.release()
                finally:
                    app.close()

        asyncio.run(run_test())

    def test_voice_proxy_status_control_turn_and_speak(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tts = _FakeTTS()
        voice_state = VoiceStateController()
        pipeline = VoicePipeline(
            state=voice_state,
            stt=_FakeSTT(),
            tts=tts,
            reply_stream_fn=lambda text: ["Working. ", "Time checked."],
        )
        voice_server = VoiceHTTPServer(pipeline, port=0)
        voice_url = voice_server.start()
        self.addCleanup(voice_server.close)

        # Verify offline fallback when voice port is unreachable first
        dead_settings = Settings(workspace=Path(tmp.name), jarvis_voice_url=f"http://127.0.0.1:{_unused_port()}")
        web_dead, cookie_dead, thread_dead = _start_web_server(dead_settings)
        self.addCleanup(_stop_web_server, web_dead, thread_dead)
        conn_dead = HTTPConnection("127.0.0.1", web_dead.server_port, timeout=4)
        self.addCleanup(conn_dead.close)
        conn_dead.request("GET", "/api/voice/status", headers={"Cookie": cookie_dead})
        resp = conn_dead.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertFalse(json.loads(resp.read())["available"])
        conn_dead.request(
            "POST", "/api/voice/control", json.dumps({"action": "mute"}),
            {"Cookie": cookie_dead, "Content-Type": "application/json"},
        )
        resp = conn_dead.getresponse()
        self.assertEqual(resp.status, 503)
        resp.read()

        # Verify connected loopback voice service proxy
        settings = Settings(workspace=Path(tmp.name), jarvis_voice_url=voice_url)
        web, cookie, thread = _start_web_server(settings)
        self.addCleanup(_stop_web_server, web, thread)
        conn = HTTPConnection("127.0.0.1", web.server_port, timeout=4)
        self.addCleanup(conn.close)

        def call(method, path, payload=None):
            hdrs = {"Cookie": cookie}
            body = None
            if payload is not None:
                hdrs["Content-Type"] = "application/json"
                body = json.dumps(payload)
            conn.request(method, path, body, hdrs)
            r = conn.getresponse()
            return r.status, json.loads(r.read())

        status, data = call("GET", "/api/voice/status")
        self.assertEqual(status, 200)
        self.assertTrue(data["available"])
        self.assertFalse(data["muted"])

        status, data = call("POST", "/api/voice/control", {"action": "mute"})
        self.assertEqual((status, data["muted"]), (200, True))
        status, data = call("POST", "/api/voice/control", {"action": "unmute"})
        self.assertEqual((status, data["muted"]), (200, False))
        status, _ = call("POST", "/api/voice/control", {"action": "invalid"})
        self.assertEqual(status, 400)

        status, data = call("POST", "/api/voice/speak", {"text": "Ready, Sir."})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual(tts.spoken[-1], "Ready, Sir.")

        status, data = call("POST", "/api/voice/turn", {"text": "what is my status?"})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertIn("Working.", data["reply"])

    def test_tools_endpoint_and_ui_assets(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = Settings(workspace=Path(tmp.name))
        server, cookie, thread = _start_web_server(settings)
        self.addCleanup(_stop_web_server, server, thread)
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
        self.addCleanup(conn.close)

        conn.request("GET", "/api/tools")
        self.assertEqual(conn.getresponse().status, 401)

        conn.request("GET", "/api/tools", headers={"Cookie": cookie})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        tools = json.loads(resp.read())["tools"]
        names = {item["name"] for item in tools}
        self.assertIn("get_system_status", names)
        self.assertIn("run_shell", names)
        self.assertEqual(len(tools), 29)

        conn.request("GET", "/")
        html = conn.getresponse().read().decode("utf-8")
        for expected in (
            'id="jarvis-orb"',
            'id="mic-btn"',
            'id="voice-mute-btn"',
            'id="stream-toggle"',
            'id="tool-activity-panel"',
            'id="approval-cards-summary"',
            '/jarvis-ui.js',
            '/jarvis-ui.css',
        ):
            self.assertIn(expected, html)

        conn.request("GET", "/jarvis-ui.js")
        js_resp = conn.getresponse()
        self.assertEqual(js_resp.status, 200)
        js_text = js_resp.read().decode("utf-8")
        self.assertIn("/api/chat/stream", js_text)
        self.assertIn("/api/voice/status", js_text)

        conn.request("GET", "/jarvis-ui.css")
        css_resp = conn.getresponse()
        self.assertEqual(css_resp.status, 200)
        css_text = css_resp.read().decode("utf-8")
        self.assertIn(".jarvis-orb", css_text)
        self.assertIn(".approval-card", css_text)
        self.assertIn("@media(max-width:420px)", css_text)

    def test_tray_controller_config_menu_and_hotkey(self):
        with self.assertRaises(ConfigurationError):
            TrayConfig(web_url="https://evil.example:8765")
        with self.assertRaises(ConfigurationError):
            TrayConfig(hotkey="space")

        opened: list[str] = []
        voice_calls: list[tuple[str, str, dict | None]] = []
        muted = {"value": False}

        def fake_voice(url, method, path, payload):
            voice_calls.append((method, path, payload))
            if path == "/voice/mute":
                muted["value"] = True
            elif path == "/voice/unmute":
                muted["value"] = False
            return 200, {"muted": muted["value"], "state": "muted" if muted["value"] else "idle"}

        quit_flag = {"done": False}
        ctrl = TrayController(
            TrayConfig(hotkey="ctrl+shift+space"),
            browser_open_fn=lambda url: opened.append(url) or True,
            voice_request_fn=fake_voice,
            on_quit_fn=lambda: quit_flag.__setitem__("done", True),
        )
        self.assertEqual(len(MENU_ITEMS), 4)
        self.assertTrue(ctrl.dispatch_menu_action("open_ui")["ok"])
        self.assertEqual(opened, ["http://127.0.0.1:8765"])

        self.assertTrue(ctrl.dispatch_menu_action("toggle_mute")["muted"])
        self.assertFalse(ctrl.dispatch_menu_action("toggle_mute")["muted"])

        # Edge-triggered global hotkey poll
        pressed = {0x11, 0x10, 0x20}
        self.assertTrue(ctrl.poll_hotkey_once(key_state_fn=lambda vk: vk in pressed))
        self.assertFalse(ctrl.poll_hotkey_once(key_state_fn=lambda vk: vk in pressed))
        self.assertTrue(any(path == "/voice/barge-in" for _, path, _ in voice_calls))

        ctrl.dispatch_menu_action("quit")
        self.assertTrue(quit_flag["done"])

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = tray_main(["--check", "--hotkey", "ctrl+alt+j"])
        self.assertEqual(code, 0)
        snap = json.loads(out.getvalue())
        self.assertEqual(snap["hotkey"], "ctrl+alt+j")

        # Main CLI validation refuses --tray --stream
        with patch.dict(os.environ, {}, clear=True), \
                patch("sys.argv", ["personal_dev_agent", "--tray", "--stream"]), \
                patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as caught:
                main()
            self.assertEqual(caught.exception.code, 2)

    def test_remote_tunnel_origin_auth_and_commands(self):
        # Config validation rejects insecure/malformed JARVIS_REMOTE_ORIGIN without echoing
        for bad in (
            "http://jarvis.tail123.ts.net",
            "https://jarvis.tail123.ts.net/path",
            "https://user:pass@jarvis.tail123.ts.net",
            "https://JARVIS.tail123.ts.net",
            "https://*.ts.net",
        ):
            with self.subTest(bad=bad), self.assertRaises(ConfigurationError) as caught:
                load_settings({"JARVIS_REMOTE_ORIGIN": bad})
            self.assertNotIn("tail123", str(caught.exception))
            self.assertNotIn("pass", str(caught.exception))

        remote = "https://jarvis.tailnet-abc.ts.net"
        ok_settings = load_settings({"JARVIS_REMOTE_ORIGIN": remote})
        self.assertEqual(ok_settings.jarvis_remote_origin, remote)
        self.assertEqual(validate_remote_origin(remote)["provider"], "tailscale")
        self.assertEqual(
            validate_remote_origin("https://demo.trycloudflare.com")["provider"],
            "cloudflare",
        )
        self.assertEqual(build_tailscale_command(8765), ["tailscale", "serve", "--bg", "http://127.0.0.1:8765"])
        self.assertEqual(
            build_cloudflare_command(8765, tunnel_name="jarvis-phone"),
            ["cloudflared", "tunnel", "run", "--url", "http://127.0.0.1:8765", "jarvis-phone"],
        )
        status_info = remote_access_status(remote_origin=remote)
        self.assertTrue(status_info["enabled"])
        self.assertTrue(status_info["owner_login_required"])
        self.assertTrue(status_info["loopback_only"])

        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(workspace=Path(tmp), jarvis_remote_origin=remote)
            server, _cookie, thread = _start_web_server(settings)
            self.addCleanup(_stop_web_server, server, thread)
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            self.addCleanup(conn.close)

            # Remote Host header without login is still blocked with 401
            conn.request("GET", "/api/settings/remote", headers={"Host": "jarvis.tailnet-abc.ts.net"})
            self.assertEqual(conn.getresponse().status, 401)

            # Spoofed host is rejected 403
            conn.request("GET", "/", headers={"Host": "evil.example"})
            self.assertEqual(conn.getresponse().status, 403)

            # POST via remote tunnel without exact matching Origin is rejected 403 (CSRF protection)
            conn.request(
                "POST", "/api/login",
                json.dumps({"secret": "p5-owner-secret-" * 3}),
                {"Host": "jarvis.tailnet-abc.ts.net", "Content-Type": "application/json"},
            )
            self.assertEqual(conn.getresponse().status, 403)

            # POST via exact remote Host + exact remote Origin succeeds and issues ; Secure cookie
            conn.request(
                "POST", "/api/login",
                json.dumps({"secret": "p5-owner-secret-" * 3}),
                {
                    "Host": "jarvis.tailnet-abc.ts.net",
                    "Origin": remote,
                    "Content-Type": "application/json",
                },
            )
            login_resp = conn.getresponse()
            self.assertEqual(login_resp.status, 200)
            cookie_hdr = dict(login_resp.getheaders()).get("set-cookie", "")
            self.assertIn("; Secure", cookie_hdr)
            session_cookie = cookie_hdr.split(";", 1)[0]
            login_resp.read()

            conn.request(
                "GET", "/api/settings/remote",
                headers={"Host": "jarvis.tailnet-abc.ts.net", "Cookie": session_cookie},
            )
            remote_resp = conn.getresponse()
            self.assertEqual(remote_resp.status, 200)
            remote_json = json.loads(remote_resp.read())
            self.assertTrue(remote_json["enabled"])
            self.assertEqual(remote_json["provider"], "tailscale")


if __name__ == "__main__":
    unittest.main()
