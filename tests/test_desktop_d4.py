"""Offline tests for JARVIS v2.0 Phase D4 (WebView shell, single-instance, Job Object, tray, autostart)."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from personal_dev_agent.config import ConfigurationError, Settings
from personal_dev_agent.desktop.app import DesktopApp, DesktopJSBridge, DesktopWindowConfig
from personal_dev_agent.desktop.autostart import AutostartManager, default_launch_command
from personal_dev_agent.desktop.launcher import build_check_snapshot, main as launcher_main
from personal_dev_agent.desktop.lifecycle import (
    ERROR_ALREADY_EXISTS,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    MUTEX_NAME,
    ProcessSupervisor,
    SingleInstanceGuard,
    SupervisorConfig,
    Win32JobObject,
)
from personal_dev_agent.web.api import Router
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.tray import DESKTOP_MENU_ITEMS, MENU_ITEMS, TrayConfig, TrayController


class _FakeHookList:
    def __init__(self):
        self.closing_handlers = []

    def __iadd__(self, fn):
        self.closing_handlers.append(fn)
        return self


class _FakeEvents:
    def __init__(self):
        self.closing = _FakeHookList()

    @property
    def closing_handlers(self):
        return self.closing.closing_handlers


class _FakeWebviewWindow:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.events = _FakeEvents()
        self.hidden = 0
        self.shown = 0
        self.minimized = 0
        self.maximized = 0
        self.restored = 0
        self.destroyed = 0
        self.evaluated_js: list[str] = []

    def hide(self):
        self.hidden += 1

    def show(self):
        self.shown += 1

    def minimize(self):
        self.minimized += 1

    def maximize(self):
        self.maximized += 1

    def restore(self):
        self.restored += 1

    def destroy(self):
        self.destroyed += 1

    def evaluate_js(self, script: str):
        self.evaluated_js.append(script)


class _FakeWebviewModule:
    def __init__(self):
        self.created_window = None
        self.start_calls: list[dict] = []

    def create_window(self, title, **kwargs):
        self.created_window = _FakeWebviewWindow(title=title, **kwargs)
        return self.created_window

    def start(self, **kwargs):
        self.start_calls.append(kwargs)


class _FakeRegistryBackend:
    def __init__(self, *, supported: bool = True):
        self.supported = supported
        self.values: dict[tuple[str, str], str] = {}

    def is_supported(self) -> bool:
        return self.supported

    def get_value(self, key_path: str, name: str) -> str | None:
        return self.values.get((key_path, name))

    def set_value(self, key_path: str, name: str, value: str) -> None:
        self.values[(key_path, name)] = value

    def delete_value(self, key_path: str, name: str) -> bool:
        return self.values.pop((key_path, name), None) is not None


class _FakePopen:
    def __init__(self, cmd, **kwargs):
        self.cmd = cmd
        self.kwargs = kwargs
        self.pid = 42000 + len(cmd)
        self._handle = 9001
        self.terminated = False
        self.killed = False

    def poll(self):
        return 0 if (self.terminated or self.killed) else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        self.terminated = True
        return 0

    def kill(self):
        self.killed = True


class DesktopD4Tests(unittest.TestCase):
    def test_window_config_and_js_bridge_hide_to_tray(self):
        with self.assertRaises(ConfigurationError):
            DesktopWindowConfig(url="https://remote.example.com")
        with self.assertRaises(ConfigurationError):
            DesktopWindowConfig(width=800, min_width=960)

        fake_reg = _FakeRegistryBackend(supported=True)
        autostart = AutostartManager(backend=fake_reg)
        cfg = DesktopWindowConfig(url="http://127.0.0.1:8765")
        self.assertEqual(cfg.width, 1280)
        self.assertEqual(cfg.height, 800)
        self.assertEqual((cfg.min_width, cfg.min_height), (960, 640))
        self.assertTrue(cfg.frameless)
        self.assertFalse(cfg.debug)

        fake_webview = _FakeWebviewModule()
        bridge = DesktopJSBridge(
            bootstrap_token="boot-tok-123",
            boot_status_fn=lambda: {"ok": True, "ready": True, "percent": 100},
            autostart_manager=autostart,
        )
        app = DesktopApp(cfg, bridge=bridge, webview_module=fake_webview)
        win = app.create_window()
        self.assertEqual(win.kwargs["min_size"], (960, 640))
        self.assertTrue(win.kwargs["frameless"])
        self.assertIs(win.kwargs["js_api"], bridge)

        # Clicking [X] while _allow_quit is False cancels close and hides to tray
        self.assertEqual(len(win.events.closing_handlers), 1)
        allow_close = win.events.closing_handlers[0]()
        self.assertFalse(allow_close)
        self.assertEqual(win.hidden, 1)
        self.assertTrue(any('"hidden": true' in js for js in win.evaluated_js))

        # Toggle back visible
        visible = app.toggle_window()
        self.assertTrue(visible)
        self.assertEqual(win.shown, 1)
        self.assertTrue(any('"hidden": false' in js for js in win.evaluated_js))

        # Bridge actions & autostart
        self.assertEqual(bridge.get_desktop_token(), "boot-tok-123")
        self.assertEqual(bridge.get_boot_status()["percent"], 100)
        self.assertTrue(bridge.close_to_tray())
        self.assertTrue(bridge.toggle_maximize())
        self.assertFalse(bridge.get_autostart()["enabled"])
        enabled = bridge.set_autostart(True)
        self.assertTrue(enabled["enabled"])
        self.assertEqual(bridge.set_autostart(False)["enabled"], False)

        # Start disables DevTools in release (debug=False)
        app.start()
        self.assertEqual(len(fake_webview.start_calls), 1)
        self.assertFalse(fake_webview.start_calls[0]["debug"])
        if os.name == "nt":
            self.assertEqual(fake_webview.start_calls[0]["gui"], "edgechromium")

        # Quit permits closing and destroys window
        app.request_quit()
        self.assertTrue(win.events.closing_handlers[0]())
        self.assertEqual(win.destroyed, 1)

    def test_single_instance_mutex_and_focus_existing(self):
        closed_handles: list[int] = []
        shown: list[tuple[int, int]] = []
        focused: list[int] = []

        first = SingleInstanceGuard(
            create_mutex_fn=lambda _sa, _own, name: 111 if name == MUTEX_NAME else 0,
            get_last_error_fn=lambda: 0,
            close_handle_fn=closed_handles.append,
            is_windows=True,
        )
        self.assertTrue(first.acquire())
        self.assertFalse(first.already_running)
        first.release()
        self.assertEqual(closed_handles, [111])

        second = SingleInstanceGuard(
            create_mutex_fn=lambda _sa, _own, _name: 222,
            get_last_error_fn=lambda: ERROR_ALREADY_EXISTS,
            close_handle_fn=closed_handles.append,
            find_window_fn=lambda _cls, title: 555 if title == "J.A.R.V.I.S" else 0,
            show_window_fn=lambda hwnd, cmd: shown.append((hwnd, cmd)),
            set_foreground_fn=focused.append,
            is_windows=True,
        )
        self.assertFalse(second.acquire())
        self.assertTrue(second.already_running)
        self.assertEqual(closed_handles, [111, 222])
        self.assertTrue(second.focus_existing_window())
        self.assertEqual(shown, [(555, 9)])
        self.assertEqual(focused, [555])

    def test_win32_job_object_kill_on_close(self):
        set_calls: list[tuple] = []
        assigned: list[tuple] = []
        closed: list[int] = []
        job = Win32JobObject(
            create_job_fn=lambda _sa, _name: 777,
            set_info_fn=lambda handle, cls, info: set_calls.append((handle, cls, info)) or True,
            assign_fn=lambda jh, ph: assigned.append((jh, ph)) or True,
            close_handle_fn=closed.append,
            is_windows=True,
        )
        self.assertTrue(job.create())
        self.assertEqual(set_calls[0][2]["LimitFlags"], JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
        proc = _FakePopen(["ollama", "serve"])
        self.assertTrue(job.assign_process(proc))
        self.assertEqual(assigned, [(777, 9001)])
        self.assertEqual(job.assigned_pids, [proc.pid])
        job.close()
        self.assertEqual(closed, [777])

        if os.name == "nt":
            # Real Win32 Job Object smoke without attaching long-lived processes
            real_job = Win32JobObject()
            self.assertTrue(real_job.create())
            real_job.close()

    def test_process_supervisor_loopback_auto_auth_and_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ConfigurationError):
                ProcessSupervisor(
                    SupervisorConfig(core_port=0, data_root=root),
                    environ={"OPENAI_ALLOW_PAID": "1"},
                )

            spawned: list[_FakePopen] = []

            def fake_popen(cmd, **kwargs):
                proc = _FakePopen(cmd, **kwargs)
                spawned.append(proc)
                return proc

            job = Win32JobObject(
                create_job_fn=lambda _sa, _name: 888,
                set_info_fn=lambda *_args: True,
                assign_fn=lambda *_args: True,
                close_handle_fn=lambda *_args: None,
                is_windows=True,
            )
            supervisor = ProcessSupervisor(
                SupervisorConfig(core_port=0, start_ollama=True, start_voice=False, data_root=root),
                settings=Settings(workspace=root, model_provider="mock", model_name="offline-mock"),
                environ={},
                job_object=job,
                popen_fn=fake_popen,
                probe_fn=lambda _url, _path, **_kw: False,
                which_fn=lambda exe: r"C:\Ollama\ollama.exe" if exe == "ollama" else None,
            )
            try:
                core_url = supervisor.start()
                self.assertTrue(core_url.startswith("http://127.0.0.1:"))
                self.assertEqual(len(spawned), 1)
                self.assertEqual(spawned[0].cmd, [r"C:\Ollama\ollama.exe", "serve"])
                self.assertEqual(job.assigned_pids, [spawned[0].pid])

                # Check real loopback auto-login handoff using server.desktop_bootstrap_token
                host_port = core_url.removeprefix("http://")
                host, port_s = host_port.split(":")
                conn = HTTPConnection(host, int(port_s), timeout=5)
                try:
                    body = json.dumps({"token": supervisor.desktop_bootstrap_token}).encode("utf-8")
                    conn.request(
                        "POST",
                        "/api/desktop/auto-login",
                        body=body,
                        headers={
                            "Host": host_port,
                            "Origin": core_url,
                            "Content-Type": "application/json",
                            "Content-Length": str(len(body)),
                        },
                    )
                    resp = conn.getresponse()
                    raw = resp.read()
                    self.assertEqual(resp.status, 200)
                    cookie_header = resp.getheader("Set-Cookie") or ""
                    self.assertIn("HttpOnly", cookie_header)
                    self.assertIn("SameSite=Strict", cookie_header)
                    self.assertTrue(json.loads(raw.decode("utf-8"))["authenticated"])
                finally:
                    conn.close()

                boot = supervisor.boot_status()
                self.assertTrue(boot["ok"])
                self.assertEqual(boot["cost"], "INR 0 / $0")
            finally:
                supervisor.shutdown()

            self.assertTrue(spawned[0].terminated)
            snap = supervisor.status_snapshot()
            self.assertFalse(snap["started"])
            self.assertNotIn("secret", json.dumps(snap).lower())

    def test_process_supervisor_default_settings_isolated_from_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            local_app_data = Path(tmp) / "LocalAppData"
            outside_cwd = Path(tmp) / "ReadOnlyInstallDir"
            outside_cwd.mkdir(parents=True)
            old_cwd = os.getcwd()
            os.chdir(outside_cwd)
            try:
                supervisor = ProcessSupervisor(
                    SupervisorConfig(core_port=0, start_ollama=False, start_voice=False),
                    environ={"LOCALAPPDATA": str(local_app_data)},
                    job_object=Win32JobObject(
                        create_job_fn=lambda _sa, _n: 333,
                        set_info_fn=lambda *_a: True,
                        assign_fn=lambda *_a: True,
                        close_handle_fn=lambda *_a: None,
                        is_windows=True,
                    ),
                )
                try:
                    core_url = supervisor.start()
                    self.assertTrue(core_url.startswith("http://127.0.0.1:"))
                    self.assertEqual(
                        supervisor._server.settings.state_path,
                        (local_app_data / "JARVIS" / "data" / "agent.sqlite3").resolve(),
                    )
                finally:
                    supervisor.shutdown()
            finally:
                os.chdir(old_cwd)

    def test_tray_desktop_mode_preserves_legacy_menu_items(self):
        self.assertEqual(len(MENU_ITEMS), 4)
        self.assertEqual(len(DESKTOP_MENU_ITEMS), 5)

        toggled: list[str] = []
        briefings: list[str] = []
        quit_calls: list[str] = []
        ctrl = TrayController(
            TrayConfig(),
            on_toggle_window_fn=lambda: toggled.append("toggle") or True,
            on_briefing_fn=lambda: briefings.append("brief") or {"ok": True},
            on_quit_fn=lambda: quit_calls.append("quit"),
            desktop_mode=True,
        )
        snap = ctrl.snapshot()
        self.assertTrue(snap["desktop_mode"])
        self.assertEqual([m["id"] for m in snap["menu_items"]], [m[0] for m in DESKTOP_MENU_ITEMS])

        self.assertTrue(ctrl.dispatch_menu_action("toggle_window")["visible"])
        self.assertEqual(toggled, ["toggle"])
        self.assertTrue(ctrl.dispatch_menu_action("morning_briefing")["ok"])
        self.assertEqual(briefings, ["brief"])
        self.assertTrue(ctrl.dispatch_menu_action("quit")["ok"])
        self.assertEqual(quit_calls, ["quit"])

    def test_autostart_manager_and_router_endpoints(self):
        fake_reg = _FakeRegistryBackend(supported=True)
        manager = AutostartManager(backend=fake_reg)
        self.assertFalse(manager.is_enabled())
        cmd = default_launch_command(executable=r"C:\Apps\JARVIS\JARVIS.exe", frozen=True)
        self.assertEqual(cmd, f'"{Path(r"C:/Apps/JARVIS/JARVIS.exe").resolve()}"')

        dev_cmd = default_launch_command(executable=sys.executable, frozen=False)
        self.assertIn("-m personal_dev_agent --desktop", dev_cmd)

        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(workspace=Path(tmp))
            auth = OwnerAuth("d4-autostart-secret-" * 2)
            router = Router(
                origin="http://127.0.0.1:8765",
                auth=auth,
                settings=settings,
                secure=False,
                autostart_manager=manager,
            )
            session = auth.login("d4-autostart-secret-" * 2)

            # GET status
            req = router.prepare(
                "GET",
                "/api/settings/autostart",
                [("Host", "127.0.0.1:8765"), ("Cookie", f"agent_session={session}")],
                scheme="http",
            )
            resp = router.handle(req, b"")
            self.assertEqual(resp.status, 200)
            self.assertFalse(json.loads(resp.body)["enabled"])

            # POST enable
            body = json.dumps({"enabled": True}).encode("utf-8")
            req = router.prepare(
                "POST",
                "/api/settings/autostart",
                [
                    ("Host", "127.0.0.1:8765"),
                    ("Cookie", f"agent_session={session}"),
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(body))),
                ],
                scheme="http",
            )
            resp = router.handle(req, body)
            self.assertEqual(resp.status, 200)
            self.assertTrue(json.loads(resp.body)["enabled"])
            self.assertTrue(manager.is_enabled())

            # POST disable
            body_off = json.dumps({"enabled": False}).encode("utf-8")
            req = router.prepare(
                "POST",
                "/api/settings/autostart",
                [
                    ("Host", "127.0.0.1:8765"),
                    ("Cookie", f"agent_session={session}"),
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(body_off))),
                ],
                scheme="http",
            )
            resp = router.handle(req, body_off)
            self.assertEqual(resp.status, 200)
            self.assertFalse(json.loads(resp.body)["enabled"])
            self.assertFalse(manager.is_enabled())

            # Invalid method -> 405 Allow: GET, POST
            req = router.prepare(
                "DELETE",
                "/api/settings/autostart",
                [("Host", "127.0.0.1:8765"), ("Cookie", f"agent_session={session}")],
                scheme="http",
            )
            resp = router.handle(req, b"")
            self.assertEqual(resp.status, 405)
            self.assertEqual(dict(resp.headers).get("allow"), "GET, POST")

    def test_launcher_check_and_cli_desktop_stream_rejection(self):
        snap = build_check_snapshot(port=8770, voice_port=8771)
        self.assertTrue(snap["ok"])
        self.assertEqual(snap["cost"], "INR 0 / $0")
        self.assertEqual(snap["window"]["url"], "http://127.0.0.1:8770")

        proc = subprocess.run(
            [sys.executable, "-m", "personal_dev_agent.desktop.launcher", "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        parsed = json.loads(proc.stdout)
        self.assertTrue(parsed["ok"])

        bad = subprocess.run(
            [sys.executable, "-m", "personal_dev_agent", "--desktop", "--stream"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad.returncode, 2)
        self.assertIn("--stream", bad.stderr)


if __name__ == "__main__":
    unittest.main()
