"""Consolidated JARVIS v2.0 offline acceptance tests (D6-1)."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

from personal_dev_agent.config import load_settings
import personal_dev_agent.desktop as desktop_mod
from personal_dev_agent.desktop import resolve_desktop_paths, web_assets_dir
from personal_dev_agent.web import api as web_api
from personal_dev_agent.web.api import ASSETS, SECURITY_HEADERS, Router, _resolve_asset_bytes
from personal_dev_agent.web.auth import OwnerAuth


EXPECTED_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


class _AmplitudeStubRouter(Router):
    def _voice_proxy(self, method, path, payload=None, *, timeout=1.0):
        raise OSError("voice offline")


class DesktopUiV2Tests(unittest.TestCase):
    def test_boot_health_loopback_vs_hosted(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings({"AGENT_WORKSPACE": tmp})
            auth = OwnerAuth("d6-boot-secret-" * 3)
            local_router = Router(
                origin="http://127.0.0.1:8765",
                auth=auth,
                settings=settings,
                secure=False,
                boot_probe_fn=lambda *_a, **_kw: False,
            )
            req = local_router.prepare("GET", "/api/health/boot", [("Host", "127.0.0.1:8765")], scheme="http")
            resp = local_router.handle(req, b"")
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.body.decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["tool_count"], 29)
            self.assertEqual(payload["cost"], "INR 0 / $0")
            self.assertEqual([s["id"] for s in payload["steps"]], ["kernel", "server", "ollama", "tools", "voice", "ready"])
            self.assertNotIn("secret", json.dumps(payload).lower())

            hosted_router = Router(
                origin="https://jarvis.example.com",
                auth=auth,
                settings=settings,
                secure=True,
                boot_probe_fn=lambda *_a, **_kw: False,
            )
            with self.assertRaises(Exception) as exc:
                hosted_router.prepare("GET", "/api/health/boot", [("Host", "jarvis.example.com")], scheme="https")
            self.assertEqual(exc.exception.response.status, 401)

    def test_frozen_meipass_asset_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "meipass"
            bundled_web = bundle / "personal_dev_agent" / "web"
            bundled_web.mkdir(parents=True)
            markers = {
                "index.html": "<!doctype html><title>Frozen JARVIS</title>",
                "jarvis-face.js": "// frozen face bundle",
                "jarvis-splash.css": "/* frozen splash css */",
                "jarvis-icon.svg": "<svg></svg>",
            }
            for filename, content in markers.items():
                (bundled_web / filename).write_text(content, encoding="utf-8")

            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "_MEIPASS", str(bundle), create=True):
                self.assertEqual(desktop_mod.bundle_root(), bundle.resolve())
                self.assertEqual(web_assets_dir(), bundled_web.resolve())
                for filename, content in markers.items():
                    self.assertEqual(_resolve_asset_bytes(filename), content.encode("utf-8"))

    def test_localappdata_path_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            local_app_data = Path(tmp) / "LocalAppData"
            workspace = Path(tmp) / "ReadOnlyInstallDir"
            workspace.mkdir(parents=True)
            with mock.patch.object(os, "name", "nt"), mock.patch.object(sys, "frozen", True, create=True):
                paths = resolve_desktop_paths(environ={"LOCALAPPDATA": str(local_app_data)})
                self.assertEqual(paths.root, (local_app_data / "JARVIS").resolve())
                self.assertEqual(paths.data_dir, (local_app_data / "JARVIS" / "data").resolve())
                settings = load_settings(
                    {"AGENT_WORKSPACE": str(workspace), "LOCALAPPDATA": str(local_app_data)}
                )
                self.assertEqual(settings.data_dir, paths.data_dir)
                self.assertEqual(settings.state_path, paths.data_dir / "agent.sqlite3")

    def test_strict_csp_and_v2_static_routes(self):
        headers = dict(SECURITY_HEADERS)
        self.assertEqual(headers.get("content-security-policy"), EXPECTED_CSP)
        for route in ("/", "/jarvis-face.js", "/jarvis-splash.css", "/jarvis-icon.svg"):
            self.assertIn(route, ASSETS)
            filename, _ctype = ASSETS[route]
            raw = _resolve_asset_bytes(filename)
            self.assertIsNotNone(raw)

        html = _resolve_asset_bytes("index.html").decode("utf-8")
        self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE))
        self.assertIsNone(re.search(r"\sstyle\s*=", html, re.IGNORECASE))

    def test_voice_amplitude_sse_and_desktop_auto_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings({"AGENT_WORKSPACE": tmp})
            auth = OwnerAuth("d6-sse-secret-" * 3)
            boot_tok = "d6-bootstrap-token-987654"
            router = _AmplitudeStubRouter(
                origin="http://127.0.0.1:8765",
                auth=auth,
                settings=settings,
                secure=False,
                desktop_bootstrap_token=boot_tok,
            )

            # Unauthenticated /api/voice/amplitude is rejected
            with self.assertRaises(Exception) as exc:
                router.prepare("GET", "/api/voice/amplitude", [("Host", "127.0.0.1:8765")], scheme="http")
            self.assertEqual(exc.exception.response.status, 401)

            # Auto-login exchanges bootstrap token on loopback for HttpOnly SameSite=Strict cookie
            login_body = json.dumps({"token": boot_tok}).encode("utf-8")
            login_req = router.prepare(
                "POST",
                "/api/desktop/auto-login",
                [
                    ("Host", "127.0.0.1:8765"),
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(login_body))),
                ],
                scheme="http",
            )
            login_resp = router.handle(login_req, login_body)
            self.assertEqual(login_resp.status, 200)
            cookie_hdr = dict(login_resp.headers).get("set-cookie", "")
            self.assertIn("HttpOnly", cookie_hdr)
            self.assertIn("SameSite=Strict", cookie_hdr)
            cookie_pair = cookie_hdr.split(";", 1)[0]

            # Cookie unlocks /api/session and /api/voice/amplitude SSE stream
            sess_req = router.prepare("GET", "/api/session", [("Host", "127.0.0.1:8765"), ("Cookie", cookie_pair)], scheme="http")
            self.assertEqual(router.handle(sess_req, b"").status, 200)

            amp_req = router.prepare("GET", "/api/voice/amplitude", [("Host", "127.0.0.1:8765"), ("Cookie", cookie_pair)], scheme="http")
            amp_resp = router.handle(amp_req, b"")
            self.assertEqual(amp_resp.status, 200)
            self.assertIn("text/event-stream", dict(amp_resp.wire_headers()).get("content-type", ""))
            stream_bytes = b"".join(amp_resp.chunks).decode("utf-8")
            self.assertIn("event: amplitude", stream_bytes)
            self.assertIn('"available": false', stream_bytes)

    def test_desktop_launch_token_redirect_and_tray_show(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = load_settings({"AGENT_WORKSPACE": tmp})
            auth = OwnerAuth("d6-launch-secret-" * 3)
            boot_tok = "launch-bootstrap-token-4567"
            router = Router(
                origin="http://127.0.0.1:8765",
                auth=auth,
                settings=settings,
                secure=False,
                desktop_bootstrap_token=boot_tok,
            )

            # Valid loopback launch token issues cookie & redirects to /
            req = router.prepare("GET", f"/desktop/launch/{boot_tok}", [("Host", "127.0.0.1:8765")], scheme="http")
            resp = router.handle(req, b"")
            self.assertEqual(resp.status, 302)
            hdrs = {k.lower(): v for k, v in resp.headers}
            self.assertEqual(hdrs.get("location"), "/")
            self.assertIn("HttpOnly", hdrs.get("set-cookie", ""))
            cookie_pair = hdrs.get("set-cookie", "").split(";", 1)[0]
            sess_req = router.prepare("GET", "/api/session", [("Host", "127.0.0.1:8765"), ("Cookie", cookie_pair)], scheme="http")
            self.assertEqual(router.handle(sess_req, b"").status, 200)

            # Invalid token -> 401
            bad_req = router.prepare("GET", "/desktop/launch/wrong-token", [("Host", "127.0.0.1:8765")], scheme="http")
            self.assertEqual(router.handle(bad_req, b"").status, 401)

            # Secure / hosted -> 403
            sec_router = Router(
                origin="https://jarvis.example.com",
                auth=auth,
                settings=settings,
                secure=True,
                desktop_bootstrap_token=boot_tok,
            )
            sec_req = sec_router.prepare("GET", f"/desktop/launch/{boot_tok}", [("Host", "jarvis.example.com")], scheme="https")
            self.assertEqual(sec_router.handle(sec_req, b"").status, 403)

        from personal_dev_agent.web.tray import TrayConfig, TrayController

        shown_calls = []
        ctrl = TrayController(TrayConfig(), on_show_window_fn=lambda: shown_calls.append("show") or True, desktop_mode=True)
        self.assertTrue(ctrl.show_window())
        self.assertEqual(shown_calls, ["show"])

    def test_preserved_v1_and_v2_dom_ids(self):
        html = _resolve_asset_bytes("index.html").decode("utf-8")
        for dom_id in (
            "workspace",
            "messages",
            "chat-form",
            "message",
            "send",
            "jarvis-orb",
            "mic-btn",
            "voice-mute-btn",
            "voice-speak-toggle",
            "model-provider",
            "stream-toggle",
            "tool-activity-panel",
            "action-review",
            "jarvis-splash",
            "jarvis-face-canvas",
            "hud-drawer",
            "desktop-autostart-toggle",
        ):
            self.assertIn(f'id="{dom_id}"', html, f"Missing required DOM ID #{dom_id}")

    def test_stream_chat_with_memory_store_and_local_commands(self):
        from personal_dev_agent.agent.local_commands import handle_local_command
        from personal_dev_agent.agent.service import AgentService
        from personal_dev_agent.memory.store import MemoryStore

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            settings = load_settings({
                "AGENT_WORKSPACE": tmp,
                "JARVIS_DATA_DIR": str(data_dir),
                "AGENT_STATE_PATH": str(data_dir / "agent.sqlite3"),
            })
            memory = MemoryStore(data_dir / "jarvis_memory.sqlite3", workspace=settings.workspace, data_dir=data_dir)
            service = AgentService(settings, memory_store=memory)

            ev1 = list(service.stream_chat("Remember that my favorite color is cyan", request_id="mem-stream-1"))
            self.assertEqual(ev1[0][0], "start")
            self.assertEqual(ev1[-1][0], "done")
            self.assertIn("cyan", ev1[-1][1]["reply"].lower())

            ev2 = list(service.stream_chat("What do you know about me?", request_id="mem-stream-2"))
            self.assertEqual(ev2[-1][0], "done")
            self.assertIn("cyan", ev2[-1][1]["reply"].lower())

            # Regular prompt flows through build_context_messages into MockModel without crashing
            ev3 = list(service.stream_chat("Explain our current color preference", request_id="mem-stream-3"))
            self.assertEqual(ev3[-1][0], "done")
            self.assertIn("[offline mock]", ev3[-1][1]["reply"])

            # Local read-only desktop commands
            briefing = handle_local_command("Run morning briefing", settings)
            self.assertIsNotNone(briefing)
            self.assertIn("Morning Briefing", briefing)
            status = handle_local_command("Check system status", settings)
            self.assertIsNotNone(status)
            self.assertIn("System status report", status)
            now_reply = handle_local_command("What time is it?", settings)
            self.assertIsNotNone(now_reply)
            self.assertIn("local time", now_reply.lower())
            self.assertIsNone(handle_local_command("Tell me a joke about recursion", settings))

            ev4 = list(service.stream_chat("Check system status", request_id="mem-stream-4"))
            self.assertEqual(ev4[-1][0], "done")
            self.assertIn("System status report", ev4[-1][1]["reply"])

    def test_ollama_discovery_and_quit_bridge(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        from personal_dev_agent.desktop.app import DesktopApp, DesktopJSBridge, DesktopWindowConfig
        from personal_dev_agent.desktop.lifecycle import ProcessSupervisor, SupervisorConfig, _discover_ollama_models

        class _FakeTagsHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path == "/api/tags":
                    body = json.dumps({"models": [{"name": "deepseek-v4-pro:latest"}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTagsHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}"
            self.assertEqual(_discover_ollama_models(url), ["deepseek-v4-pro:latest"])
            with tempfile.TemporaryDirectory() as tmp:
                sup = ProcessSupervisor(
                    SupervisorConfig(core_port=0, ollama_url=url, start_ollama=False, start_voice=False, data_root=Path(tmp)),
                    environ={"AGENT_WORKSPACE": tmp},
                )
                resolved = sup._build_settings()
                self.assertEqual(resolved.model_provider, "ollama")
                self.assertEqual(resolved.model_name, "deepseek-v4-pro:latest")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

        # Bridge quit_app delegates to DesktopApp.request_quit
        class _HookList(list):
            def __iadd__(self, fn):
                self.append(fn)
                return self

        class _FakeEvents:
            def __init__(self):
                self.closing = _HookList()

        class _FakeWin:
            def __init__(self):
                self.events = _FakeEvents()
                self.destroyed = 0

            def destroy(self):
                self.destroyed += 1
        class _FakeWebview:
            def __init__(self):
                self.win = _FakeWin()
            def create_window(self, *_a, **_kw):
                return self.win
            def start(self, **_kw):
                pass
        bridge = DesktopJSBridge(bootstrap_token="tok")
        dapp = DesktopApp(DesktopWindowConfig(url="http://127.0.0.1:8765"), bridge=bridge, webview_module=_FakeWebview())
        dapp.create_window()
        self.assertTrue(bridge.quit_app())
        self.assertTrue(dapp._allow_quit)
        self.assertEqual(dapp._window.destroyed, 1)


if __name__ == "__main__":
    unittest.main()
