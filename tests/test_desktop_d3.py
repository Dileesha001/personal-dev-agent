"""Offline tests for JARVIS v2.0 Phase D3 (Holographic HUD, drawer APIs, desktop auto-auth, CSP)."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import unittest

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.memory.store import MemoryStore
from personal_dev_agent.web.api import Router
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler


class DesktopD3Tests(unittest.TestCase):
    def test_desktop_auto_login_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(workspace=Path(tmp))
            auth = OwnerAuth("d3-auto-secret-" * 3)
            boot_secret = "desktop-bootstrap-token-123456"

            # Disabled when desktop_bootstrap_token is None -> 403
            disabled_router = Router(origin="http://127.0.0.1:8765", auth=auth, settings=settings, secure=False)
            disabled_body = json.dumps({"token": boot_secret}).encode("utf-8")
            req = disabled_router.prepare(
                "POST",
                "/api/desktop/auto-login",
                [("Host", "127.0.0.1:8765"), ("Content-Type", "application/json"),
                 ("Content-Length", str(len(disabled_body)))],
                scheme="http",
            )
            resp = disabled_router.handle(req, disabled_body)
            self.assertEqual(resp.status, 403)

            # Secure / hosted -> 401/403 (never allows auto-login)
            secure_router = Router(
                origin="https://jarvis.example.com",
                auth=auth,
                settings=settings,
                secure=True,
                desktop_bootstrap_token=boot_secret,
            )
            with self.assertRaises(Exception) as exc:
                secure_router.prepare(
                    "POST",
                    "/api/desktop/auto-login",
                    [("Host", "jarvis.example.com"), ("Origin", "https://jarvis.example.com"),
                     ("Content-Type", "application/json"), ("Content-Length", "2")],
                    scheme="https",
                )
            self.assertEqual(exc.exception.response.status, 401)

            # Enabled on loopback: wrong token -> 401, valid token -> 200 + HttpOnly; SameSite=Strict cookie
            local_router = Router(
                origin="http://127.0.0.1:8765",
                auth=auth,
                settings=settings,
                secure=False,
                desktop_bootstrap_token=boot_secret,
            )
            bad_body = json.dumps({"token": "wrong-token"}).encode("utf-8")
            bad_req = local_router.prepare(
                "POST",
                "/api/desktop/auto-login",
                [("Host", "127.0.0.1:8765"), ("Content-Type", "application/json"), ("Content-Length", str(len(bad_body)))],
                scheme="http",
            )
            self.assertEqual(local_router.handle(bad_req, bad_body).status, 401)

            good_body = json.dumps({"token": boot_secret}).encode("utf-8")
            good_req = local_router.prepare(
                "POST",
                "/api/desktop/auto-login",
                [("Host", "127.0.0.1:8765"), ("Content-Type", "application/json"), ("Content-Length", str(len(good_body)))],
                scheme="http",
            )
            good_resp = local_router.handle(good_req, good_body)
            self.assertEqual(good_resp.status, 200)
            self.assertTrue(json.loads(good_resp.body.decode("utf-8"))["desktop"])
            cookie_hdr = dict(good_resp.headers).get("set-cookie", "")
            self.assertIn("HttpOnly", cookie_hdr)
            self.assertIn("SameSite=Strict", cookie_hdr)

            # Issued cookie unlocks /api/session
            cookie_pair = cookie_hdr.split(";", 1)[0]
            sess_req = local_router.prepare(
                "GET",
                "/api/session",
                [("Host", "127.0.0.1:8765"), ("Cookie", cookie_pair)],
                scheme="http",
            )
            self.assertEqual(local_router.handle(sess_req, b"").status, 200)

    def test_memory_proactive_and_copilot_drawer_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem = MemoryStore(root / "data" / "jarvis_memory.sqlite3", workspace=root)
            mem.add_fact("User prefers dark cyan HUD themes.", key="theme")
            mem.set_preference("assistant_tone", "concise")

            settings = Settings(workspace=root, repositories=frozenset({"owner/repo"}), jarvis_quiet_hours="22:00-07:00")
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.settings = settings
            server.service = AgentService(settings, memory_store=mem)
            server.auth = OwnerAuth("d3-drawer-secret-" * 3)
            cookie = "agent_session=" + server.auth.login("d3-drawer-secret-" * 3)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                self.addCleanup(conn.close)

                # All drawer endpoints require auth
                for method, path in (
                    ("GET", "/api/memory/summary"),
                    ("POST", "/api/memory/search"),
                    ("POST", "/api/memory/backup"),
                    ("GET", "/api/proactive/summary"),
                    ("POST", "/api/proactive/briefing"),
                    ("GET", "/api/copilot/status"),
                ):
                    conn.request(method, path)
                    r = conn.getresponse()
                    r.read()
                    self.assertEqual(r.status, 401)

                # Memory summary, search, backup
                conn.request("GET", "/api/memory/summary", headers={"Cookie": cookie})
                r = conn.getresponse()
                mem_summary = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertEqual(mem_summary["counts"]["facts"], 1)
                self.assertEqual(mem_summary["counts"]["preferences"], 1)

                search_body = json.dumps({"query": "cyan"}).encode("utf-8")
                conn.request(
                    "POST",
                    "/api/memory/search",
                    search_body,
                    {"Cookie": cookie, "Content-Type": "application/json"},
                )
                r = conn.getresponse()
                matches = json.loads(r.read().decode("utf-8"))["matches"]
                self.assertEqual(r.status, 200)
                self.assertGreaterEqual(len(matches), 1)

                conn.request(
                    "POST",
                    "/api/memory/backup",
                    b"{}",
                    {"Cookie": cookie, "Content-Type": "application/json"},
                )
                r = conn.getresponse()
                backup = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertTrue(backup["ok"])
                self.assertGreater(backup["bytes"], 0)
                self.assertRegex(backup["sha256"], r"^[a-f0-9]{64}$")
                self.assertEqual(backup["encrypted"], os.name == "nt")

                # Proactive summary & offline morning briefing
                conn.request("GET", "/api/proactive/summary", headers={"Cookie": cookie})
                r = conn.getresponse()
                pro_sum = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertEqual(pro_sum["quiet_hours"], "22:00-07:00")

                conn.request(
                    "POST",
                    "/api/proactive/briefing",
                    b"{}",
                    {"Cookie": cookie, "Content-Type": "application/json"},
                )
                r = conn.getresponse()
                brief = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertTrue(brief["ok"])
                self.assertIn("JARVIS", brief["summary_text"])

                # Copilot status
                conn.request("GET", "/api/copilot/status", headers={"Cookie": cookie})
                r = conn.getresponse()
                cop = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertTrue(cop["ec2_disabled"])
                self.assertEqual(cop["repositories"], ["owner/repo"])

                # Method enforcement (405 + Allow)
                conn.request("POST", "/api/memory/summary", b"", {"Cookie": cookie})
                r = conn.getresponse()
                r.read()
                self.assertEqual(r.status, 405)
                self.assertEqual(r.getheader("Allow"), "GET")
            finally:
                if hasattr(server, "router"):
                    server.router.close()
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_hud_markup_drawer_tabs_and_csp_compliance(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.settings = Settings(workspace=Path(tmp))
            server.auth = OwnerAuth("d3-hud-secret-" * 3)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                self.addCleanup(conn.close)

                conn.request("GET", "/")
                html = conn.getresponse().read().decode("utf-8")
                self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE))
                self.assertIsNone(re.search(r"\sstyle\s*=", html, re.IGNORECASE))

                for required in (
                    "Personal Dev Agent",
                    'id="hud-drawer"',
                    'id="hud-drawer-toggle"',
                    'id="hud-cost-pill"',
                    'id="hud-voice-pill"',
                    'id="tab-btn-tools"',
                    'id="tab-btn-memory"',
                    'id="tab-btn-proactive"',
                    'id="tab-btn-copilot"',
                    'id="memory-search-form"',
                    'id="memory-backup-btn"',
                    'id="proactive-briefing-btn"',
                    'id="tool-activity-panel"',
                    'id="action-review"',
                    'id="jarvis-face-canvas"',
                    'id="jarvis-orb"',
                ):
                    self.assertIn(required, html)

                conn.request("GET", "/jarvis-ui.js")
                ui_js = conn.getresponse().read().decode("utf-8")
                for token in (
                    "createDocumentFragment",
                    "scheduleTokenDomFlush",
                    "/api/desktop/auto-login",
                    "/api/memory/summary",
                    "/api/proactive/briefing",
                    "/api/copilot/status",
                ):
                    self.assertIn(token, ui_js)

                conn.request("GET", "/jarvis-ui.css")
                ui_css = conn.getresponse().read().decode("utf-8")
                for token in (".hud-drawer", ".hud-tabs", "dialog#action-review", "180px"):
                    self.assertIn(token, ui_css)
            finally:
                if hasattr(server, "router"):
                    server.router.close()
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
