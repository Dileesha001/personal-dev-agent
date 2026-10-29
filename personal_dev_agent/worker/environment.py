"""Minimal environment for trusted local Git/Docker control processes.

This does not provide a sandbox: generated code still requires Docker isolation.
Paths for OS/CLI configuration remain host-side; their files are never mounted.
"""
import os


_CONTROL_KEYS = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE",
    "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "LANG", "LC_ALL", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "DOCKER_CONFIG",
})


def control_environment(source=None):
    source = os.environ if source is None else source
    return {key: value for key, value in source.items() if key.upper() in _CONTROL_KEYS}
