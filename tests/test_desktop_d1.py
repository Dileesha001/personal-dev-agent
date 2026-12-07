"""Offline tests for JARVIS v2.0 Phase D1 (animated splash & boot loading screen)."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import re
import tempfile
import threading
import unittest

from personal_dev_agent.config import Settings
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler


class DesktopD1Tests(unittest.TestCase):
    def test_index_contains_csp_clean_splash_markup_and_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.settings = Settings(workspace=Path(tmp))
            server.auth = OwnerAuth("d1-splash-secret-" * 3)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                conn.request("GET", "/")
                resp = conn.getresponse()
                html = resp.read().decode("utf-8")
                headers = {k.lower(): v for k, v in resp.getheaders()}
                conn.close()

                self.assertEqual(resp.status, 200)
                self.assertIn("default-src 'self'", headers["content-security-policy"])
                self.assertIn("style-src 'self'", headers["content-security-policy"])

                # Strict CSP: zero inline scripts or inline style="" attributes in index.html
                self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE))
                self.assertIsNone(re.search(r'\sstyle\s*=', html, re.IGNORECASE))

                for required in (
                    'href="/jarvis-splash.css"',
                    'href="/jarvis-icon.svg"',
                    'id="jarvis-splash"',
                    'id="jarvis-splash-logo"',
                    'J.A.R.V.I.S',
                    'JUST A RATHER VERY INTELLIGENT SYSTEM',
                    'class="splash-reactor"',
                    'id="jarvis-splash-stage"',
                    'id="jarvis-splash-bar"',
                    'id="jarvis-splash-percent"',
                    'data-step="kernel"',
                    'data-step="server"',
                    'data-step="ollama"',
                    'data-step="tools"',
                    'data-step="voice"',
                    'data-step="ready"',
                    # Existing v1.0 DOM IDs remain intact
                    'id="workspace"',
                    'id="jarvis-orb"',
                    'id="tool-activity-panel"',
                ):
                    self.assertIn(required, html)

                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                conn.request("GET", "/jarvis-splash.css")
                css_resp = conn.getresponse()
                css = css_resp.read().decode("utf-8")
                conn.close()
                self.assertEqual(css_resp.status, 200)
                for css_token in (
                    "#070B12",
                    "#00F0FF",
                    "#2998FF",
                    "350ms",
                    ".is-exiting",
                    "@keyframes jarvis-reactor-spin",
                    "@keyframes jarvis-logo-glow",
                    "@media (prefers-reduced-motion: reduce)",
                ):
                    self.assertIn(css_token, css)

                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                conn.request("GET", "/jarvis-ui.js")
                js_resp = conn.getresponse()
                js = js_resp.read().decode("utf-8")
                conn.close()
                self.assertEqual(js_resp.status, 200)
                for js_token in (
                    "/api/health/boot",
                    "window.pywebview",
                    "jarvis:boot",
                    "prefers-reduced-motion",
                    "jarvis-splash",
                ):
                    self.assertIn(js_token, js)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
