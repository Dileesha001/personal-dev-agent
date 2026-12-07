"""Offline tests for JARVIS v2.0 Phase D0 (desktop foundation, paths, icons, boot health)."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import tomllib
import unittest
from unittest.mock import patch

from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.cost_audit import run_cost_audit
from personal_dev_agent.desktop import (
    DesktopPaths,
    bundle_root,
    ensure_desktop_dirs,
    is_frozen,
    resolve_desktop_paths,
    web_assets_dir,
)
from personal_dev_agent.memory.store import MemoryError, MemoryStore
from personal_dev_agent.proactive import create_proactive_runtime
from personal_dev_agent.proactive.store import ProactivePolicyError, ProactiveStore
from personal_dev_agent.tools.notes import NotesTodoStore
from personal_dev_agent.tools.registry import ToolPolicyError
from personal_dev_agent.web.api import ASSETS, Router
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler


class DesktopD0Tests(unittest.TestCase):
    def test_pyproject_desktop_extra_and_zero_core_deps(self):
        repo_root = Path(__file__).resolve().parents[1]
        parsed = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(parsed["project"]["dependencies"], [])
        desktop_deps = parsed["project"]["optional-dependencies"]["desktop"]
        joined = " ".join(desktop_deps)
        self.assertIn("pywebview", joined)
        self.assertIn("pyinstaller", joined)
        audit = run_cost_audit(repo_root, environ={})
        self.assertTrue(audit["ok"])
        self.assertEqual(audit["cost"], "INR 0 / $0")

    def test_desktop_paths_and_frozen_asset_resolution(self):
        self.assertFalse(is_frozen())
        self.assertEqual(bundle_root(), Path(__file__).resolve().parents[1])
        self.assertEqual(web_assets_dir(), Path(__file__).resolve().parents[1] / "personal_dev_agent" / "web")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frozen_web = root / "personal_dev_agent" / "web"
            frozen_web.mkdir(parents=True)
            (frozen_web / "jarvis-face.js").write_text("// frozen", encoding="utf-8")

            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "_MEIPASS", str(root), create=True
            ):
                self.assertTrue(is_frozen())
                self.assertEqual(bundle_root(), root.resolve())
                self.assertEqual(web_assets_dir(), frozen_web.resolve())

            custom_dir = root / "custom-jarvis"
            paths = resolve_desktop_paths(environ={"JARVIS_DATA_DIR": str(custom_dir)})
            self.assertIsInstance(paths, DesktopPaths)
            self.assertEqual(paths.root, custom_dir.resolve())
            self.assertEqual(paths.data_dir, custom_dir.resolve() / "data")
            self.assertEqual(paths.backups_dir, custom_dir.resolve() / "data" / "backups")
            # resolve_desktop_paths must stay pure without creating directories.
            self.assertFalse(paths.data_dir.exists())

            ensure_desktop_dirs(paths)
            self.assertTrue(paths.data_dir.is_dir())
            self.assertTrue(paths.backups_dir.is_dir())
            self.assertTrue(paths.config_dir.is_dir())
            self.assertTrue(paths.logs_dir.is_dir())

            override = resolve_desktop_paths(override_root=root / "explicit")
            self.assertEqual(override.root, (root / "explicit").resolve())

            with self.assertRaises(ValueError):
                resolve_desktop_paths(environ={"JARVIS_DATA_DIR": "bad\x00path"})

    def test_config_and_stores_honor_jarvis_data_dir_and_frozen_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            workspace = tmp_path / "app"
            workspace.mkdir()
            data_dir = tmp_path / "userdata"

            settings = load_settings(
                {"AGENT_WORKSPACE": str(workspace), "JARVIS_DATA_DIR": str(data_dir)},
                base_directory=tmp_path,
            )
            self.assertEqual(settings.workspace, workspace.resolve())
            self.assertEqual(settings.data_dir, data_dir.resolve())
            self.assertEqual(settings.state_path, (data_dir / "agent.sqlite3").resolve())
            # Loading settings must not touch the filesystem.
            self.assertFalse(data_dir.exists())

            # File as JARVIS_DATA_DIR or control characters must fail closed.
            bad_file = tmp_path / "not-a-dir"
            bad_file.write_text("x", encoding="utf-8")
            for bad_env in (
                {"JARVIS_DATA_DIR": str(bad_file)},
                {"JARVIS_DATA_DIR": "bad\x00dir"},
            ):
                with self.assertRaises(ConfigurationError):
                    load_settings(bad_env, base_directory=tmp_path)

            # Frozen executable without explicit AGENT_STATE_PATH defaults to LOCALAPPDATA/JARVIS/data.
            local_app = tmp_path / "LocalAppData"
            with patch("personal_dev_agent.config.is_frozen", return_value=True):
                frozen_settings = load_settings(
                    {"LOCALAPPDATA": str(local_app)} if os.name == "nt" else {"JARVIS_DATA_DIR": str(local_app / "JARVIS")},
                )
                expected_data = (local_app / "JARVIS" / "data").resolve()
                self.assertEqual(frozen_settings.data_dir, expected_data)
                self.assertEqual(frozen_settings.state_path, (expected_data / "agent.sqlite3").resolve())

            # MemoryStore, ProactiveStore, NotesTodoStore, and create_proactive_runtime honor data_dir.
            mem = MemoryStore(Path("jarvis_memory.sqlite3"), workspace=workspace, data_dir=data_dir)
            self.assertEqual(mem.path, (data_dir / "jarvis_memory.sqlite3").resolve())
            with self.assertRaises(MemoryError):
                MemoryStore(tmp_path / "outside.sqlite3", workspace=workspace, data_dir=data_dir)

            pro_store = ProactiveStore(Path("proactive.sqlite3"), workspace=workspace, data_dir=data_dir)
            self.assertEqual(pro_store.path, (data_dir / "proactive.sqlite3").resolve())
            with self.assertRaises(ProactivePolicyError):
                ProactiveStore(tmp_path / "outside.sqlite3", workspace=workspace, data_dir=data_dir)

            notes_store = NotesTodoStore(Path("notes.sqlite3"), workspace=workspace, data_dir=data_dir)
            self.assertEqual(notes_store.path, (data_dir / "notes.sqlite3").resolve())
            with self.assertRaises(ToolPolicyError):
                NotesTodoStore(tmp_path / "outside.sqlite3", workspace=workspace, data_dir=data_dir)

            runtime = create_proactive_runtime(settings)
            self.assertEqual(runtime.store.path, (data_dir / "jarvis_proactive.sqlite3").resolve())
            self.assertEqual(runtime.notes_store.path, (data_dir / "jarvis_notes.sqlite3").resolve())

    def test_v2_static_assets_csp_and_frozen_serving(self):
        self.assertIn("/jarvis-face.js", ASSETS)
        self.assertIn("/jarvis-splash.css", ASSETS)
        self.assertIn("/jarvis-icon.svg", ASSETS)

        with tempfile.TemporaryDirectory() as tmp:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.settings = Settings(workspace=Path(tmp))
            server.auth = OwnerAuth("d0-secret-" * 4)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for path, expected_ct, expected_snippet in (
                    ("/jarvis-face.js", "text/javascript", b"jarvisFace"),
                    ("/jarvis-splash.css", "text/css", b"--jarvis-cyan"),
                    ("/jarvis-icon.svg", "image/svg+xml", b"<svg"),
                ):
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    body = resp.read()
                    headers = {k.lower(): v for k, v in resp.getheaders()}
                    conn.close()
                    self.assertEqual(resp.status, 200)
                    self.assertIn(expected_ct, headers["content-type"])
                    self.assertIn("default-src 'self'", headers["content-security-policy"])
                    self.assertIn(expected_snippet, body)

                # Verify Router serves from frozen web_assets_dir when mocked.
                frozen_web = Path(tmp) / "frozen_web"
                frozen_web.mkdir()
                (frozen_web / "jarvis-face.js").write_text("/* frozen-meipass-marker */", encoding="utf-8")
                with patch("personal_dev_agent.web.api.web_assets_dir", return_value=frozen_web):
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    conn.request("GET", "/jarvis-face.js")
                    resp = conn.getresponse()
                    body = resp.read()
                    conn.close()
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"frozen-meipass-marker", body)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_boot_health_endpoint_loopback_and_auth_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(workspace=Path(tmp))
            auth = OwnerAuth("d0-boot-secret-" * 3)

            # Local loopback (secure=False, remote=False): unauthenticated GET succeeds.
            local_router = Router(
                origin="http://127.0.0.1:8765",
                auth=auth,
                settings=settings,
                secure=False,
                boot_probe_fn=lambda url, path: path == "/api/tags",
            )
            req = local_router.prepare(
                "GET",
                "/api/health/boot",
                [("Host", "127.0.0.1:8765")],
                scheme="http",
            )
            resp = local_router.handle(req, b"")
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.body.decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["ready"])
            self.assertEqual(payload["percent"], 100)
            self.assertEqual(payload["cost"], "INR 0 / $0")
            self.assertEqual(payload["tool_count"], 29)
            self.assertTrue(payload["ollama_available"])
            self.assertFalse(payload["voice_available"])
            self.assertEqual([s["id"] for s in payload["steps"]], ["kernel", "server", "ollama", "tools", "voice", "ready"])
            self.assertNotIn(str(tmp), resp.body.decode("utf-8"))

            # Unauthenticated non-GET fails closed (401); authenticated non-GET returns 405 with Allow: GET.
            with self.assertRaises(Exception) as unauth_post:
                local_router.prepare(
                    "POST",
                    "/api/health/boot",
                    [("Host", "127.0.0.1:8765"), ("Content-Length", "0")],
                    scheme="http",
                )
            self.assertEqual(unauth_post.exception.response.status, 401)

            token = auth.login("d0-boot-secret-" * 3)
            post_req = local_router.prepare(
                "POST",
                "/api/health/boot",
                [("Host", "127.0.0.1:8765"), ("Content-Length", "0"), ("Cookie", f"agent_session={token}")],
                scheme="http",
            )
            post_resp = local_router.handle(post_req, b"")
            self.assertEqual(post_resp.status, 405)
            self.assertEqual(dict(post_resp.headers).get("allow"), "GET")

            # Secure / hosted or remote tunnel requests must require owner auth (401).
            secure_router = Router(
                origin="https://jarvis.example.com",
                auth=auth,
                settings=settings,
                secure=True,
                boot_probe_fn=lambda _u, _p: False,
            )
            with self.assertRaises(Exception) as exc:
                secure_router.prepare(
                    "GET",
                    "/api/health/boot",
                    [("Host", "jarvis.example.com")],
                    scheme="https",
                )
            self.assertEqual(exc.exception.response.status, 401)

            remote_router = Router(
                origin="http://127.0.0.1:8765",
                remote_origin="https://phone.example.ts.net",
                auth=auth,
                settings=settings,
                secure=False,
                boot_probe_fn=lambda _u, _p: False,
            )
            with self.assertRaises(Exception) as exc2:
                remote_router.prepare(
                    "GET",
                    "/api/health/boot",
                    [("Host", "phone.example.ts.net")],
                    scheme="http",
                )
            self.assertEqual(exc2.exception.response.status, 401)

    def test_brand_ico_and_svg_assets_exist_and_are_valid(self):
        repo_root = Path(__file__).resolve().parents[1]
        ico_path = repo_root / "packaging" / "assets" / "jarvis.ico"
        svg_path = repo_root / "personal_dev_agent" / "web" / "jarvis-icon.svg"
        self.assertTrue(ico_path.is_file())
        self.assertTrue(svg_path.is_file())

        ico_bytes = ico_path.read_bytes()
        reserved, icon_type, count = struct.unpack("<HHH", ico_bytes[:6])
        self.assertEqual(reserved, 0)
        self.assertEqual(icon_type, 1)
        self.assertGreaterEqual(count, 5)

        svg_text = svg_path.read_text(encoding="utf-8")
        self.assertIn("<svg", svg_text)
        self.assertIn("#25E2FF", svg_text)


if __name__ == "__main__":
    unittest.main()
