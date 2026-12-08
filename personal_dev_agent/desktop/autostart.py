"""Windows per-user Run-key startup management (HKCU, no admin rights required)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Protocol

from personal_dev_agent.desktop import is_frozen


RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "JARVIS"
MAX_COMMAND_LENGTH = 2048


def _validate_command(command: str) -> str:
    if not isinstance(command, str):
        raise ValueError("Autostart command must be a string")
    cleaned = command.strip()
    if not cleaned or len(cleaned) > MAX_COMMAND_LENGTH:
        raise ValueError("Autostart command must be 1-2048 characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("Autostart command contains invalid control characters")
    return cleaned


def default_launch_command(
    *,
    executable: str | None = None,
    frozen: bool | None = None,
) -> str:
    """Build the command registered in HKCU Run when Start with Windows is enabled."""
    exe = Path(executable if executable is not None else sys.executable).resolve()
    is_exe = is_frozen() if frozen is None else bool(frozen)
    if is_exe:
        return _validate_command(f'"{exe}"')
    return _validate_command(f'"{exe}" -m personal_dev_agent --desktop')


class RegistryBackend(Protocol):
    def is_supported(self) -> bool: ...
    def get_value(self, key_path: str, name: str) -> str | None: ...
    def set_value(self, key_path: str, name: str, value: str) -> None: ...
    def delete_value(self, key_path: str, name: str) -> bool: ...


class _WinRegBackend:
    """Lazy HKCU winreg wrapper so tests and non-Windows hosts never touch real registry."""

    def is_supported(self) -> bool:
        return os.name == "nt"

    def _winreg(self):
        if os.name != "nt":
            raise OSError("Windows registry is unavailable on this platform")
        import winreg

        return winreg

    def get_value(self, key_path: str, name: str) -> str | None:
        winreg = self._winreg()
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                value, _reg_type = winreg.QueryValueEx(key, name)
                return str(value)
        except FileNotFoundError:
            return None

    def set_value(self, key_path: str, name: str, value: str) -> None:
        winreg = self._winreg()
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def delete_value(self, key_path: str, name: str) -> bool:
        winreg = self._winreg()
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
                return True
        except FileNotFoundError:
            return False


class AutostartManager:
    """Manage the optional Start-JARVIS-with-Windows setting (off by default)."""

    def __init__(
        self,
        *,
        value_name: str = VALUE_NAME,
        key_path: str = RUN_KEY_PATH,
        backend: RegistryBackend | None = None,
    ):
        self.value_name = value_name
        self.key_path = key_path
        self._backend = _WinRegBackend() if backend is None else backend

    def is_supported(self) -> bool:
        return bool(self._backend.is_supported())

    def current_command(self) -> str | None:
        if not self.is_supported():
            return None
        return self._backend.get_value(self.key_path, self.value_name)

    def is_enabled(self) -> bool:
        return bool(self.current_command())

    def status(self) -> dict:
        supported = self.is_supported()
        command = self._backend.get_value(self.key_path, self.value_name) if supported else None
        return {
            "supported": supported,
            "enabled": bool(command),
            "command": command or "",
            "value_name": self.value_name,
            "registry_path": f"HKCU\\{self.key_path}",
        }

    def enable(self, command: str | None = None) -> dict:
        if not self.is_supported():
            raise OSError("Start-with-Windows is only supported on Windows")
        resolved_cmd = default_launch_command() if command is None else _validate_command(command)
        self._backend.set_value(self.key_path, self.value_name, resolved_cmd)
        return self.status()

    def disable(self) -> dict:
        if not self.is_supported():
            raise OSError("Start-with-Windows is only supported on Windows")
        self._backend.delete_value(self.key_path, self.value_name)
        return self.status()

    def set_enabled(self, enabled: bool, *, command: str | None = None) -> dict:
        return self.enable(command=command) if enabled else self.disable()


def get_autostart_status(*, backend: RegistryBackend | None = None) -> dict:
    """Return the current Start-with-Windows status dictionary."""
    return AutostartManager(backend=backend).status()


def set_autostart_enabled(
    enabled: bool,
    *,
    command: str | None = None,
    backend: RegistryBackend | None = None,
) -> dict:
    """Enable or disable Start-with-Windows in HKCU Run."""
    return AutostartManager(backend=backend).set_enabled(bool(enabled), command=command)


__all__ = [
    "AutostartManager",
    "MAX_COMMAND_LENGTH",
    "RUN_KEY_PATH",
    "RegistryBackend",
    "VALUE_NAME",
    "default_launch_command",
    "get_autostart_status",
    "set_autostart_enabled",
]
