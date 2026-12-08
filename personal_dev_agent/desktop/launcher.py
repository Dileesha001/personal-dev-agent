"""Unified Windows desktop launcher coordinating single-instance mutex, supervisor, WebView2, and tray."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import threading
import traceback

from personal_dev_agent.config import ConfigurationError, Settings
from personal_dev_agent.desktop import bundle_root, ensure_desktop_dirs, is_frozen, resolve_desktop_paths
from personal_dev_agent.desktop.app import DesktopApp, DesktopJSBridge, DesktopWindowConfig
from personal_dev_agent.desktop.autostart import AutostartManager
from personal_dev_agent.desktop.lifecycle import ProcessSupervisor, SingleInstanceGuard, SupervisorConfig
from personal_dev_agent.web.tray import TrayConfig, TrayController, run_tray


def _resolve_icon_path() -> Path | None:
    candidate = bundle_root() / "packaging" / "assets" / "jarvis.ico"
    return candidate if candidate.is_file() else None


def launch_desktop(
    *,
    port: int = 8765,
    voice_port: int = 8766,
    hotkey: str = "ctrl+shift+space",
    settings: Settings | None = None,
    model_provider: str | None = None,
    start_ollama: bool = True,
    start_voice: bool = True,
    enable_tray: bool = True,
    debug: bool = False,
) -> int:
    """Start the native JARVIS desktop experience and guarantee zero orphan processes on quit."""
    guard = SingleInstanceGuard()
    if not guard.acquire():
        guard.focus_existing_window()
        return 0

    sup_cfg = SupervisorConfig(
        core_port=port,
        voice_port=voice_port,
        start_ollama=start_ollama,
        start_voice=start_voice,
        model_provider=model_provider,
    )
    supervisor = ProcessSupervisor(sup_cfg, settings=settings)
    tray_controller: TrayController | None = None
    tray_thread: threading.Thread | None = None
    app: DesktopApp | None = None

    try:
        core_url = supervisor.start()
        autostart = AutostartManager()
        bridge = DesktopJSBridge(
            bootstrap_token=supervisor.desktop_bootstrap_token,
            boot_status_fn=supervisor.boot_status,
            autostart_manager=autostart,
        )
        win_cfg = DesktopWindowConfig(
            url=core_url,
            launch_path=f"/desktop/launch/{supervisor.desktop_bootstrap_token}",
            debug=debug,
        )
        app = DesktopApp(win_cfg, bridge=bridge)

        if enable_tray:
            tray_cfg = TrayConfig(
                web_url=core_url,
                voice_url=supervisor.voice_url,
                hotkey=hotkey,
                tooltip="J.A.R.V.I.S Assistant",
            )

            def _trigger_briefing() -> dict:
                app.show_window()
                return supervisor.boot_status()

            tray_controller = TrayController(
                tray_cfg,
                on_toggle_window_fn=app.toggle_window,
                on_show_window_fn=app.show_window,
                on_briefing_fn=_trigger_briefing,
                on_quit_fn=app.request_quit,
                desktop_mode=True,
            )
            icon_path = _resolve_icon_path()
            tray_thread = threading.Thread(
                target=run_tray,
                kwargs={"controller": tray_controller, "icon_path": icon_path},
                name="jarvis-desktop-tray",
                daemon=True,
            )
            tray_thread.start()

        app.start()
    finally:
        if tray_controller is not None:
            tray_controller.stop()
        if tray_thread is not None and tray_thread.is_alive():
            tray_thread.join(timeout=2.0)
        supervisor.shutdown()
        guard.release()
    return 0


def build_check_snapshot(
    *,
    port: int = 8765,
    voice_port: int = 8766,
    hotkey: str = "ctrl+shift+space",
) -> dict:
    """Validate desktop configuration offline without spawning processes, GUI, or registry writes."""
    paths = resolve_desktop_paths()
    tray_cfg = TrayConfig(web_url=f"http://127.0.0.1:{port}", voice_url=f"http://127.0.0.1:{voice_port}", hotkey=hotkey)
    win_cfg = DesktopWindowConfig(url=f"http://127.0.0.1:{port}")
    sup_cfg = SupervisorConfig(core_port=port, voice_port=voice_port)
    autostart = AutostartManager()
    tray_snap = TrayController(tray_cfg, desktop_mode=True).snapshot()
    return {
        "ok": True,
        "frozen": is_frozen(),
        "bundle_root": str(bundle_root()),
        "data_dir": str(paths.data_dir),
        "window": asdict(win_cfg),
        "supervisor": {
            "core_port": sup_cfg.core_port,
            "voice_port": sup_cfg.voice_port,
            "ollama_url": sup_cfg.ollama_url,
            "start_ollama": sup_cfg.start_ollama,
            "start_voice": sup_cfg.start_voice,
        },
        "tray": tray_snap,
        "autostart": autostart.status(),
        "cost": "INR 0 / $0",
    }


def _report_frozen_startup_error(title: str, detail: str) -> None:
    print(detail, file=sys.stderr)
    if not is_frozen():
        return
    try:
        paths = ensure_desktop_dirs(resolve_desktop_paths())
        (paths.logs_dir / "desktop-error.log").write_text(detail + "\n", encoding="utf-8")
    except OSError:
        pass
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, detail, title, 0x00000010)
        except Exception:
            pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS v2.0 Windows Desktop Launcher")
    parser.add_argument("--port", type=int, default=8765, help="Loopback Core HTTP port")
    parser.add_argument("--voice-port", type=int, default=8766, help="Loopback Voice service port")
    parser.add_argument("--hotkey", default="ctrl+shift+space", help="Global push-to-talk hotkey")
    parser.add_argument("--model", choices=("mock", "ollama"), help="Local model provider")
    parser.add_argument("--no-ollama", action="store_true", help="Do not auto-spawn ollama serve")
    parser.add_argument("--no-voice", action="store_true", help="Do not auto-spawn voice sidecar")
    parser.add_argument("--no-tray", action="store_true", help="Disable system-tray icon")
    parser.add_argument("--debug", action="store_true", help="Enable WebView DevTools for local debugging")
    parser.add_argument("--autostart", choices=("status", "on", "off"), help="Inspect or configure Windows autostart")
    parser.add_argument("--check", action="store_true", help="Validate desktop configuration JSON and exit")
    args = parser.parse_args(argv)

    if args.autostart is not None:
        manager = AutostartManager()
        if args.autostart == "status":
            print(json.dumps(manager.status(), indent=2))
            return 0
        try:
            res = manager.set_enabled(args.autostart == "on")
        except OSError as error:
            print(f"Autostart error: {error}", file=sys.stderr)
            return 2
        print(json.dumps(res, indent=2))
        return 0

    try:
        if args.check:
            print(json.dumps(build_check_snapshot(port=args.port, voice_port=args.voice_port, hotkey=args.hotkey), indent=2))
            return 0
        return launch_desktop(
            port=args.port,
            voice_port=args.voice_port,
            hotkey=args.hotkey,
            model_provider=args.model,
            start_ollama=not args.no_ollama,
            start_voice=not args.no_voice,
            enable_tray=not args.no_tray,
            debug=args.debug,
        )
    except ConfigurationError as error:
        _report_frozen_startup_error("J.A.R.V.I.S Startup Error", f"Desktop configuration error: {error}")
        return 2
    except Exception as error:
        _report_frozen_startup_error(
            "J.A.R.V.I.S Fatal Error",
            f"Unexpected desktop launch error: {error}\n\n{traceback.format_exc()}",
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
