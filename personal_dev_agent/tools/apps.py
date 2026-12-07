"""Desktop app launch, URL opening, volume, media keys, and clipboard tools."""
import os
import subprocess
import urllib.parse
import webbrowser

from personal_dev_agent.tools.registry import ToolContext, ToolPolicyError, ToolRegistry, ToolSpec

ALLOWED_APPS: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "terminal": ["wt.exe"],
    "vscode": ["code.cmd"],
}

_VOLUME_KEYS = {
    "mute": 0xAD,
    "down": 0xAE,
    "up": 0xAF,
}

_MEDIA_KEYS = {
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
    "play_pause": 0xB3,
}

_MAX_CLIPBOARD_BYTES = 8192


def _win_send_key(vk_code: int, steps: int = 1) -> None:
    if os.name != "nt":
        raise ToolPolicyError("media_keys_unsupported_platform")
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    keyeventf_keyup = 0x0002
    for _ in range(steps):
        user32.keybd_event(vk_code, 0, 0, 0)
        user32.keybd_event(vk_code, 0, keyeventf_keyup, 0)


def _win_clipboard_get() -> str:
    if os.name != "nt":
        raise ToolPolicyError("clipboard_unsupported_platform")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.GetClipboardData.restype = wintypes.HGLOBAL
    cf_unicodetext = 13

    if not user32.OpenClipboard(None):
        raise ToolPolicyError("clipboard_unavailable")
    try:
        if not user32.IsClipboardFormatAvailable(cf_unicodetext):
            return ""
        handle = user32.GetClipboardData(cf_unicodetext)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _win_clipboard_set(text: str) -> None:
    if os.name != "nt":
        raise ToolPolicyError("clipboard_unsupported_platform")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    cf_unicodetext = 13
    gmem_moveable = 0x0002

    encoded = text.encode("utf-16-le") + b"\x00\x00"
    handle = kernel32.GlobalAlloc(gmem_moveable, len(encoded))
    if not handle:
        raise ToolPolicyError("clipboard_unavailable")
    ptr = kernel32.GlobalLock(handle)
    if not ptr:
        raise ToolPolicyError("clipboard_unavailable")
    try:
        ctypes.memmove(ptr, encoded, len(encoded))
    finally:
        kernel32.GlobalUnlock(handle)
    if not user32.OpenClipboard(None):
        raise ToolPolicyError("clipboard_unavailable")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(cf_unicodetext, handle):
            raise ToolPolicyError("clipboard_unavailable")
    finally:
        user32.CloseClipboard()


def _validate_browser_url(url: str) -> str:
    if (not isinstance(url, str) or not url or len(url) > 500
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url)):
        raise ToolPolicyError("invalid_url")
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        raise ToolPolicyError("invalid_url") from None
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None):
        raise ToolPolicyError("invalid_url")
    return url


def _clipboard_read(_args: dict, context: ToolContext) -> dict:
    raw = context.clipboard_get() if context.clipboard_get is not None else _win_clipboard_get()
    if not isinstance(raw, str):
        raise ToolPolicyError("clipboard_unavailable")
    clipped = raw.encode("utf-8")[:_MAX_CLIPBOARD_BYTES].decode("utf-8", errors="ignore")
    cleaned = context.redactor.clean(clipped)
    return {
        "ok": True,
        "text": cleaned,
        "evidence": f"LOCAL: clipboard ({len(cleaned)} chars)\n{cleaned}",
    }


def _clipboard_write(args: dict, context: ToolContext) -> dict:
    text = args["text"]
    if context.clipboard_set is not None:
        context.clipboard_set(text)
    else:
        _win_clipboard_set(text)
    return {
        "ok": True,
        "length": len(text),
        "evidence": f"LOCAL [logged]: wrote {len(text)} characters to clipboard",
    }


def _open_app(args: dict, context: ToolContext) -> dict:
    app = args["app"]
    cmd = ALLOWED_APPS[app]
    if context.app_launcher is not None:
        context.app_launcher(list(cmd))
    else:
        subprocess.Popen(cmd, shell=False)
    return {
        "ok": True,
        "app": app,
        "evidence": f"LOCAL [logged]: launched allow-listed app {app}",
    }


def _open_url(args: dict, context: ToolContext) -> dict:
    url = _validate_browser_url(args["url"])
    opened = context.url_opener(url) if context.url_opener is not None else webbrowser.open(url)
    return {
        "ok": bool(opened),
        "url": url,
        "evidence": f"LOCAL [logged]: opened URL {url}",
    }


def _set_volume(args: dict, context: ToolContext) -> dict:
    action = args["action"]
    steps = 1 if action == "mute" else args.get("steps", 2)
    vk_code = _VOLUME_KEYS[action]
    if context.key_sender is not None:
        context.key_sender(vk_code, steps)
    else:
        _win_send_key(vk_code, steps)
    return {
        "ok": True,
        "action": action,
        "steps": steps,
        "evidence": f"LOCAL [logged]: sent volume {action} ({steps} step(s))",
    }


def _media_control(args: dict, context: ToolContext) -> dict:
    action = args["action"]
    vk_code = _MEDIA_KEYS[action]
    if context.key_sender is not None:
        context.key_sender(vk_code, 1)
    else:
        _win_send_key(vk_code, 1)
    return {
        "ok": True,
        "action": action,
        "evidence": f"LOCAL [logged]: sent media {action}",
    }


def register_app_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="clipboard_read",
        description="Read text from the system clipboard with secret redaction.",
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=3.0,
        handler=_clipboard_read,
    ))
    registry.register(ToolSpec(
        name="clipboard_write",
        description="Write bounded text to the system clipboard.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 4000},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=3.0,
        handler=_clipboard_write,
    ))
    registry.register(ToolSpec(
        name="open_app",
        description="Launch one allow-listed local desktop application.",
        parameters={
            "type": "object",
            "properties": {
                "app": {"type": "string", "enum": sorted(ALLOWED_APPS)},
            },
            "required": ["app"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=5.0,
        handler=_open_app,
    ))
    registry.register(ToolSpec(
        name="open_url",
        description="Open an HTTP or HTTPS URL in the default web browser.",
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=5.0,
        handler=_open_url,
    ))
    registry.register(ToolSpec(
        name="set_volume",
        description="Mute or step system audio volume up or down.",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["mute", "up", "down"]},
                "steps": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=3.0,
        handler=_set_volume,
    ))
    registry.register(ToolSpec(
        name="media_control",
        description="Control media playback (play/pause, next, previous, stop).",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=3.0,
        handler=_media_control,
    ))
