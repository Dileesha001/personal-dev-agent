"""Windows desktop runtime helpers: frozen bundle paths and writable user-data directories."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import sys


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller or frozen executable bundle."""
    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    """Return the read-only application bundle root (sys._MEIPASS when frozen, repo root otherwise)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
    return Path(__file__).resolve().parents[2]


def web_assets_dir() -> Path:
    """Return the directory containing static web UI assets, supporting frozen bundles."""
    pkg_web = Path(__file__).resolve().parents[1] / "web"
    if is_frozen():
        bundled = bundle_root() / "personal_dev_agent" / "web"
        if bundled.is_dir():
            return bundled
    return pkg_web


@dataclass(frozen=True)
class DesktopPaths:
    """Resolved writable user-data layout for the JARVIS desktop application."""

    root: Path
    data_dir: Path
    backups_dir: Path
    config_dir: Path
    logs_dir: Path


def _validate_dir_string(raw: str, name: str) -> str:
    if not isinstance(raw, str) or len(raw) > 4096:
        raise ValueError(f"{name} must be a valid directory path")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError(f"{name} must be a valid directory path")
    return raw.strip()


def resolve_desktop_paths(
    *,
    environ: Mapping[str, str] | None = None,
    override_root: Path | None = None,
) -> DesktopPaths:
    """Compute writable desktop data paths without creating directories on disk."""
    env = os.environ if environ is None else environ
    if override_root is not None:
        root = Path(override_root).resolve()
    else:
        raw_override = env.get("JARVIS_DATA_DIR", "")
        cleaned = _validate_dir_string(raw_override, "JARVIS_DATA_DIR") if raw_override else ""
        if cleaned:
            root = Path(cleaned).expanduser().resolve()
        elif os.name == "nt":
            local_app_data = env.get("LOCALAPPDATA", "")
            base = Path(local_app_data).expanduser() if local_app_data else (Path.home() / "AppData" / "Local")
            root = (base / "JARVIS").resolve()
        else:
            root = (Path.home() / ".local" / "share" / "jarvis").resolve()

    data_dir = root / "data"
    return DesktopPaths(
        root=root,
        data_dir=data_dir,
        backups_dir=data_dir / "backups",
        config_dir=root / "config",
        logs_dir=root / "logs",
    )


def ensure_desktop_dirs(paths: DesktopPaths | None = None) -> DesktopPaths:
    """Create the writable desktop data, backups, config, and logs directories if missing."""
    resolved = resolve_desktop_paths() if paths is None else paths
    for directory in (resolved.data_dir, resolved.backups_dir, resolved.config_dir, resolved.logs_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return resolved


__all__ = [
    "DesktopPaths",
    "bundle_root",
    "ensure_desktop_dirs",
    "is_frozen",
    "resolve_desktop_paths",
    "web_assets_dir",
]
