"""Native pywebview Edge WebView2 desktop window and JS API bridge."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import threading

from personal_dev_agent.config import ConfigurationError, _validate_loopback_http_url
from personal_dev_agent.desktop.autostart import AutostartManager


@dataclass(frozen=True)
class DesktopWindowConfig:
    title: str = "J.A.R.V.I.S"
    url: str = "http://127.0.0.1:8765"
    launch_path: str = ""
    width: int = 1280
    height: int = 800
    min_width: int = 960
    min_height: int = 640
    frameless: bool = True
    easy_drag: bool = False
    debug: bool = False
    background_color: str = "#070B12"

    def __post_init__(self):
        if not isinstance(self.title, str) or not self.title.strip() or len(self.title) > 64:
            raise ConfigurationError("Desktop window title must be 1-64 characters")
        _validate_loopback_http_url(
            self.url,
            "Desktop WebView URL must be a local loopback http://127.0.0.1: or http://localhost: URL",
        )
        if not isinstance(self.launch_path, str) or len(self.launch_path) > 256:
            raise ConfigurationError("Desktop launch path must be a valid path string")
        if self.launch_path and (
            not self.launch_path.startswith("/") or "?" in self.launch_path or "#" in self.launch_path
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in self.launch_path)
        ):
            raise ConfigurationError("Desktop launch path must be a clean canonical path")
        for field_name in ("width", "height", "min_width", "min_height"):
            val = getattr(self, field_name)
            if not isinstance(val, int) or isinstance(val, bool) or val <= 0:
                raise ConfigurationError(f"Desktop window {field_name} must be a positive integer")
        if self.width < self.min_width or self.height < self.min_height:
            raise ConfigurationError("Desktop window width/height must be >= min_width/min_height")


class DesktopJSBridge:
    """Methods exposed to the HUD via window.pywebview.api."""

    def __init__(
        self,
        *,
        bootstrap_token: str = "",
        boot_status_fn=None,
        app: DesktopApp | None = None,
        autostart_manager: AutostartManager | None = None,
    ):
        self._bootstrap_token = bootstrap_token
        self._boot_status_fn = boot_status_fn
        self._app = app
        self._autostart = AutostartManager() if autostart_manager is None else autostart_manager

    def bind_app(self, app: DesktopApp) -> None:
        self._app = app

    def get_desktop_token(self) -> str:
        return self._bootstrap_token

    def get_boot_status(self) -> dict:
        if self._boot_status_fn is not None:
            return dict(self._boot_status_fn())
        return {
            "ok": True,
            "ready": True,
            "percent": 100,
            "stage": "ready",
            "label": "SYSTEM ONLINE",
        }

    def minimize_window(self) -> bool:
        if self._app is None:
            return False
        return self._app.minimize_window()

    def toggle_maximize(self) -> bool:
        if self._app is None:
            return False
        return self._app.toggle_maximize()

    def close_to_tray(self) -> bool:
        if self._app is None:
            return False
        return self._app.hide_window()

    def quit_app(self) -> bool:
        if self._app is None:
            return False
        self._app.request_quit()
        return True

    def get_autostart(self) -> dict:
        return self._autostart.status()

    def set_autostart(self, enabled: bool) -> dict:
        if not self._autostart.is_supported():
            return {**self._autostart.status(), "error": "Start-with-Windows is only supported on Windows"}
        return self._autostart.set_enabled(bool(enabled))


class DesktopApp:
    """Hosts the pywebview Edge WebView2 window with hide-to-tray close behavior."""

    def __init__(
        self,
        config: DesktopWindowConfig | None = None,
        *,
        bridge: DesktopJSBridge | None = None,
        webview_module=None,
    ):
        self.config = DesktopWindowConfig() if config is None else config
        self.bridge = DesktopJSBridge(app=self) if bridge is None else bridge
        self.bridge.bind_app(self)
        self._webview = webview_module
        self._window = None
        self._lock = threading.Lock()
        self._visible = True
        self._maximized = False
        self._allow_quit = False

    def _import_webview(self):
        if self._webview is not None:
            return self._webview
        import webview

        self._webview = webview
        return webview

    def _notify_visibility(self, *, hidden: bool) -> None:
        win = self._window
        if win is None or not hasattr(win, "evaluate_js"):
            return
        payload = json.dumps({"hidden": bool(hidden)})
        try:
            win.evaluate_js(f"window.dispatchEvent(new CustomEvent('jarvis:visibility', {{detail: {payload}}}));")
        except Exception:
            pass

    def _on_closing(self) -> bool:
        with self._lock:
            allow_quit = self._allow_quit
        if allow_quit:
            return True
        self.hide_window()
        return False

    def create_window(self):
        webview = self._import_webview()
        target_url = (
            f"{self.config.url.rstrip('/')}{self.config.launch_path}"
            if self.config.launch_path
            else self.config.url
        )
        window = webview.create_window(
            self.config.title,
            url=target_url,
            js_api=self.bridge,
            width=self.config.width,
            height=self.config.height,
            min_size=(self.config.min_width, self.config.min_height),
            frameless=self.config.frameless,
            easy_drag=self.config.easy_drag,
            background_color=self.config.background_color,
        )
        self._window = window
        self._visible = True
        events = getattr(window, "events", None)
        closing = getattr(events, "closing", None)
        if closing is not None:
            window.events.closing += self._on_closing
        return window

    def hide_window(self) -> bool:
        win = self._window
        if win is None:
            return False
        if hasattr(win, "hide"):
            win.hide()
        with self._lock:
            self._visible = False
        self._notify_visibility(hidden=True)
        return True

    def show_window(self) -> bool:
        win = self._window
        if win is None:
            return False
        if hasattr(win, "show"):
            win.show()
        if hasattr(win, "restore"):
            try:
                win.restore()
            except Exception:
                pass
        if os.name == "nt" and getattr(self._webview, "__name__", "") == "webview":
            try:
                import ctypes
                from ctypes import wintypes

                u32 = ctypes.WinDLL("user32", use_last_error=True)
                u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
                u32.FindWindowW.restype = wintypes.HWND
                u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                u32.ShowWindow.restype = wintypes.BOOL
                u32.SetForegroundWindow.argtypes = [wintypes.HWND]
                u32.SetForegroundWindow.restype = wintypes.BOOL
                hwnd = u32.FindWindowW(None, self.config.title)
                if hwnd:
                    u32.ShowWindow(hwnd, 5)
                    u32.ShowWindow(hwnd, 9)
                    u32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        with self._lock:
            self._visible = True
        self._notify_visibility(hidden=False)
        return True

    def toggle_window(self) -> bool:
        with self._lock:
            visible = self._visible
        if visible:
            self.hide_window()
            return False
        self.show_window()
        return True

    def minimize_window(self) -> bool:
        win = self._window
        if win is None or not hasattr(win, "minimize"):
            return False
        win.minimize()
        with self._lock:
            self._visible = False
        self._notify_visibility(hidden=True)
        return True

    def toggle_maximize(self) -> bool:
        win = self._window
        if win is None:
            return False
        with self._lock:
            currently_max = self._maximized
            self._maximized = not currently_max
        if currently_max and hasattr(win, "restore"):
            win.restore()
        elif not currently_max and hasattr(win, "maximize"):
            win.maximize()
        return self._maximized

    def request_quit(self) -> None:
        with self._lock:
            self._allow_quit = True
        win = self._window
        if win is not None and hasattr(win, "destroy"):
            try:
                win.destroy()
            except Exception:
                pass

    def start(self) -> None:
        webview = self._import_webview()
        if self._window is None:
            self.create_window()
        gui_backend = "edgechromium" if os.name == "nt" else None
        kwargs = {"debug": bool(self.config.debug)}
        if gui_backend is not None:
            kwargs["gui"] = gui_backend
        webview.start(**kwargs)


__all__ = [
    "DesktopApp",
    "DesktopJSBridge",
    "DesktopWindowConfig",
]
