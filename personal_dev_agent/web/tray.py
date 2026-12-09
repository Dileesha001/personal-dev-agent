"""Zero-dependency Windows system-tray launcher and global hotkey for JARVIS."""
import argparse
from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import sys
import threading
import webbrowser

from personal_dev_agent.adapters.models.ollama import validate_ollama_url
from personal_dev_agent.config import ConfigurationError, _validate_loopback_http_url
from personal_dev_agent.voice.state import VoicePolicyError
from personal_dev_agent.voice.trigger import PushToTalkHotkey, parse_hotkey


WM_APP_SHOW_WINDOW = 0x0400 + 2

MENU_ITEMS = (
    ("open_ui", "Open JARVIS UI"),
    ("toggle_mute", "Toggle Mic Mute"),
    ("trigger_voice", "Push-to-Talk"),
    ("quit", "Quit JARVIS Tray"),
)

DESKTOP_MENU_ITEMS = (
    ("toggle_window", "Show / Hide JARVIS"),
    ("toggle_mute", "Toggle Mic Mute"),
    ("trigger_voice", "Push-to-Talk"),
    ("morning_briefing", "Morning Briefing"),
    ("quit", "Quit JARVIS"),
)


@dataclass(frozen=True)
class TrayConfig:
    web_url: str = "http://127.0.0.1:8765"
    voice_url: str = "http://127.0.0.1:8766"
    hotkey: str = "ctrl+shift+space"
    tooltip: str = "JARVIS Assistant"

    def __post_init__(self):
        _validate_loopback_http_url(
            self.web_url,
            "JARVIS web URL must be a local loopback http://127.0.0.1: or http://localhost: URL",
        )
        _validate_loopback_http_url(
            self.voice_url,
            "JARVIS_VOICE_URL must be a local loopback http://127.0.0.1: or http://localhost: URL",
        )
        try:
            mods, key = parse_hotkey(self.hotkey)
        except VoicePolicyError as error:
            raise ConfigurationError(str(error)) from None
        normalized_hotkey = "+".join((*mods, key.lower()))
        object.__setattr__(self, "hotkey", normalized_hotkey)
        if not isinstance(self.tooltip, str) or not self.tooltip.strip() or len(self.tooltip) > 64:
            raise ConfigurationError("Tray tooltip must be 1-64 characters")


def _default_voice_request(voice_url: str, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    host, port, normalized = validate_ollama_url(voice_url)
    body = b"" if payload is None else json.dumps(payload, allow_nan=False).encode("utf-8")
    headers = {"Host": f"{host}:{port}", "Origin": normalized, "Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(body))
    conn = http.client.HTTPConnection(host, port, timeout=2.0)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(65_536)
        return resp.status, (json.loads(raw.decode("utf-8")) if raw else {})
    finally:
        conn.close()


class TrayController:
    """Coordinates tray menu actions, loopback voice controls, browser launch, and hotkey."""

    def __init__(
        self,
        config: TrayConfig | None = None,
        *,
        browser_open_fn=None,
        voice_request_fn=None,
        on_hotkey_fn=None,
        on_quit_fn=None,
        on_toggle_window_fn=None,
        on_show_window_fn=None,
        on_briefing_fn=None,
        desktop_mode: bool = False,
    ):
        self.config = TrayConfig() if config is None else config
        self._browser_open = webbrowser.open if browser_open_fn is None else browser_open_fn
        self._voice_request = _default_voice_request if voice_request_fn is None else voice_request_fn
        self._on_hotkey_fn = on_hotkey_fn
        self._on_quit_fn = on_quit_fn
        self._on_toggle_window_fn = on_toggle_window_fn
        self._on_show_window_fn = on_show_window_fn
        self._on_briefing_fn = on_briefing_fn
        self.desktop_mode = bool(desktop_mode)
        self._lock = threading.Lock()
        self._muted = False
        self._running = False
        self._hotkey_events = 0
        self._last_action = ""
        self._on_stop_loop_fn = None
        self._ptt = PushToTalkHotkey(self.config.hotkey, on_trigger=self._handle_hotkey)

    @property
    def active_menu_items(self) -> tuple[tuple[str, str], ...]:
        return DESKTOP_MENU_ITEMS if self.desktop_mode else MENU_ITEMS

    def _handle_hotkey(self) -> None:
        with self._lock:
            self._hotkey_events += 1
            self._last_action = "hotkey"
        if self._on_hotkey_fn is not None:
            self._on_hotkey_fn()
            return
        self.trigger_voice()

    def open_ui(self) -> bool:
        with self._lock:
            self._last_action = "open_ui"
        if self._on_toggle_window_fn is not None:
            return bool(self._on_toggle_window_fn())
        return bool(self._browser_open(self.config.web_url))

    def toggle_window(self) -> bool:
        with self._lock:
            self._last_action = "toggle_window"
        if self._on_toggle_window_fn is not None:
            return bool(self._on_toggle_window_fn())
        return bool(self._browser_open(self.config.web_url))

    def show_window(self) -> bool:
        with self._lock:
            self._last_action = "show_window"
        if self._on_show_window_fn is not None:
            return bool(self._on_show_window_fn())
        return self.toggle_window()

    def trigger_briefing(self) -> dict:
        with self._lock:
            self._last_action = "morning_briefing"
        if self._on_briefing_fn is not None:
            res = self._on_briefing_fn()
            return {"ok": True, "summary": res} if not isinstance(res, dict) else {"ok": True, **res}
        return {"ok": self.toggle_window()}

    def voice_status(self) -> dict:
        try:
            status, data = self._voice_request(self.config.voice_url, "GET", "/voice/status", None)
            if status == 200 and isinstance(data, dict):
                with self._lock:
                    self._muted = bool(data.get("muted", False))
                return {"available": True, **data}
        except (OSError, TimeoutError, ValueError, http.client.HTTPException):
            pass
        with self._lock:
            muted = self._muted
        return {"available": False, "state": "muted" if muted else "idle", "muted": muted}

    def toggle_mute(self) -> dict:
        status = self.voice_status()
        target_mute = not bool(status.get("muted", False))
        path = "/voice/mute" if target_mute else "/voice/unmute"
        with self._lock:
            self._muted = target_mute
            self._last_action = "mute" if target_mute else "unmute"
        try:
            code, data = self._voice_request(self.config.voice_url, "POST", path, {})
            if code == 200 and isinstance(data, dict):
                with self._lock:
                    self._muted = bool(data.get("muted", target_mute))
                return {"available": True, **data}
        except (OSError, TimeoutError, ValueError, http.client.HTTPException):
            pass
        return {"available": False, "muted": target_mute, "state": "muted" if target_mute else "idle"}

    def trigger_voice(self) -> dict:
        with self._lock:
            self._last_action = "trigger_voice"
        try:
            status, data = self._voice_request(self.config.voice_url, "POST", "/voice/barge-in", {})
            if status == 200 and isinstance(data, dict):
                return {"available": True, "action": "barge_in", **data}
        except (OSError, TimeoutError, ValueError, http.client.HTTPException):
            pass
        self.open_ui()
        return {"available": False, "action": "open_ui"}

    def dispatch_menu_action(self, action_id: str) -> dict:
        if action_id == "open_ui":
            return {"action": "open_ui", "ok": self.open_ui()}
        if action_id == "toggle_window":
            return {"action": "toggle_window", "visible": self.toggle_window()}
        if action_id == "toggle_mute":
            return {"action": "toggle_mute", **self.toggle_mute()}
        if action_id == "trigger_voice":
            return {"action": "trigger_voice", **self.trigger_voice()}
        if action_id == "morning_briefing":
            return {"action": "morning_briefing", **self.trigger_briefing()}
        if action_id == "quit":
            self.stop()
            if self._on_quit_fn is not None:
                self._on_quit_fn()
            return {"action": "quit", "ok": True}
        raise ValueError(f"Unknown tray action: {action_id}")

    def start_hotkey(self, key_state_fn=None) -> None:
        with self._lock:
            self._running = True
        self._ptt.start(key_state_fn=key_state_fn)

    def poll_hotkey_once(self, key_state_fn=None) -> bool:
        return self._ptt.poll_once(key_state_fn=key_state_fn)

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._last_action = "quit"
            stop_loop = self._on_stop_loop_fn
        self._ptt.stop()
        if stop_loop is not None:
            try:
                stop_loop()
            except Exception:
                pass

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "web_url": self.config.web_url,
                "voice_url": self.config.voice_url,
                "hotkey": self.config.hotkey,
                "tooltip": self.config.tooltip,
                "desktop_mode": self.desktop_mode,
                "muted": self._muted,
                "running": self._running,
                "hotkey_events": self._hotkey_events,
                "last_action": self._last_action,
                "menu_items": [{"id": item_id, "label": label} for item_id, label in self.active_menu_items],
            }


def run_tray(
    config: TrayConfig | None = None,
    *,
    controller: TrayController | None = None,
    icon_path: Path | str | None = None,
) -> int:
    """Launch the Windows system-tray icon and global hotkey loop."""
    if controller is not None:
        resolved = controller.config
    else:
        resolved = TrayConfig() if config is None else config
        controller = TrayController(resolved)
    if os.name != "nt":
        print(f"JARVIS tray is Windows-only; open {resolved.web_url} in your browser.", flush=True)
        return 0

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadIconW.restype = wintypes.HICON
    user32.DestroyIcon.argtypes = [wintypes.HICON]
    user32.DestroyIcon.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.RegisterClassW.argtypes = [wintypes.LPVOID]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.AppendMenuW.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.LPVOID,
    ]
    user32.TrackPopupMenu.restype = wintypes.BOOL
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.DestroyMenu.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, wintypes.LPVOID]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    WM_COMMAND = 0x0111
    WM_USER = 0x0400
    WM_TRAYICON = WM_USER + 1
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    NIM_ADD = 0x00000000
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004
    TPM_RIGHTBUTTON = 0x0002
    IDI_APPLICATION = 32512
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    LR_DEFAULTSIZE = 0x0040
    MF_STRING = 0x0000

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
        ]

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    menu_items = controller.active_menu_items
    action_by_cmd = {1000 + idx: item_id for idx, (item_id, _label) in enumerate(menu_items)}

    def wnd_proc(hwnd, msg, wparam, lparam):
        if msg == WM_TRAYICON:
            if lparam == WM_LBUTTONDBLCLK:
                if controller.desktop_mode:
                    controller.toggle_window()
                else:
                    controller.open_ui()
                return 0
            if lparam == WM_RBUTTONUP:
                hmenu = user32.CreatePopupMenu()
                try:
                    for idx, (_item_id, label) in enumerate(menu_items):
                        user32.AppendMenuW(hmenu, MF_STRING, 1000 + idx, label)
                    pt = wintypes.POINT()
                    user32.GetCursorPos(ctypes.byref(pt))
                    user32.SetForegroundWindow(hwnd)
                    user32.TrackPopupMenu(hmenu, TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd, None)
                finally:
                    user32.DestroyMenu(hmenu)
                return 0
        elif msg == WM_COMMAND:
            cmd_id = wparam & 0xFFFF
            action_id = action_by_cmd.get(cmd_id)
            if action_id == "quit":
                controller.dispatch_menu_action("quit")
                user32.DestroyWindow(hwnd)
                return 0
            if action_id is not None:
                controller.dispatch_menu_action(action_id)
                return 0
        elif msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_APP_SHOW_WINDOW:
            controller.show_window()
            return 0
        elif msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    hinstance = kernel32.GetModuleHandleW(None)
    proc = WNDPROC(wnd_proc)
    class_name = "JarvisTrayWindow"
    wc = WNDCLASSW(lpfnWndProc=proc, hInstance=hinstance, lpszClassName=class_name)
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, class_name, "JARVIS Tray", 0, 0, 0, 0, 0, None, None, hinstance, None)
    controller._on_stop_loop_fn = lambda: user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    loaded_icon = None
    if icon_path is not None:
        resolved_icon = Path(icon_path)
        if resolved_icon.is_file():
            loaded_icon = user32.LoadImageW(
                None,
                str(resolved_icon),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = loaded_icon or user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR))
    nid.szTip = resolved.tooltip[:127]

    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
    controller.start_hotkey()
    print(f"JARVIS tray active ({resolved.hotkey}) -> {resolved.web_url}", flush=True)
    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    except KeyboardInterrupt:
        pass
    finally:
        controller._on_stop_loop_fn = None
        controller.stop()
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        if loaded_icon:
            user32.DestroyIcon(loaded_icon)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS system-tray launcher and global hotkey")
    parser.add_argument("--url", default="http://127.0.0.1:8765", help="Loopback JARVIS web UI URL")
    parser.add_argument("--voice-url", default="http://127.0.0.1:8766", help="Loopback JARVIS voice service URL")
    parser.add_argument("--hotkey", default="ctrl+shift+space", help="Global push-to-talk hotkey")
    parser.add_argument("--check", action="store_true", help="Validate tray configuration and print status JSON")
    args = parser.parse_args(argv)
    try:
        config = TrayConfig(web_url=args.url, voice_url=args.voice_url, hotkey=args.hotkey)
    except ConfigurationError as error:
        print(f"Tray configuration error: {error}", file=sys.stderr)
        return 2
    if args.check:
        print(json.dumps(TrayController(config).snapshot(), indent=2))
        return 0
    return run_tray(config)


if __name__ == "__main__":
    raise SystemExit(main())
