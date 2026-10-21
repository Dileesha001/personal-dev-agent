"""Bounded local text reads; this is not a generated-code security sandbox."""
from dataclasses import dataclass
from fnmatch import fnmatchcase
import os
import ntpath
from pathlib import Path, PureWindowsPath
import stat

from personal_dev_agent.state.redaction import SecretRedactor


class WorkspaceReadError(ValueError):
    """Safe error codes without host paths or file contents."""


_DENIED_DIRS = frozenset({
    ".git", ".aws", ".ssh", ".agents", ".codex", ".gnupg", ".azure", ".kube",
    ".docker", ".config", ".npm", ".pki", ".idea", ".vscode",
    "secrets", "data", "logs", ".setup-temp", ".venv", "venv", "env",
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".cache", ".uv-cache", ".terraform", "build", "dist", "htmlcov",
})
_DENIED_NAMES = (
    ".env*", ".netrc", "_netrc", ".npmrc", ".pypirc", ".gitconfig", ".git-credentials",
    "credentials", "credentials.*", "secrets.*", "id_rsa*", "id_ed25519*", "id_ecdsa*",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.p8", "*.jks", "*.dpapi", "*token*.txt",
    "*.tfstate*", "*.tfvars*", "*.sqlite*", "*.db", "*.db-*", "*.log", ".coverage*",
)


@dataclass(frozen=True)
class WorkspaceText:
    path: str
    text: str
    bytes_read: int
    redacted: bool


def _opened_path(fd):
    """Resolve the opened object, not merely its mutable pathname."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt
        function = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        function.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
        function.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = function(msvcrt.get_osfhandle(fd), buffer, len(buffer), 0)
        if not 0 < length < len(buffer):
            raise OSError
        value = buffer.value
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
        return Path(value)
    # Fail closed on systems without a supported opened-handle resolver.
    return Path(os.readlink(f"/proc/self/fd/{fd}"))


class WorkspaceReader:
    """Read explicitly selected UTF-8 files under one configured workspace.

    Reject all links/reparse points, even those targeting the same workspace.
    Callers supply a trusted root and optional runtime path, never model-selected
    policy. T12 must isolate hostile code from the host and credential process.
    """

    def __init__(self, workspace: Path, *, state_path: Path | None = None,
                 max_file_bytes=65536, max_output_bytes=16384, redactor=None):
        try:
            self.root = Path(workspace).resolve(strict=True)
            if not self.root.is_dir():
                raise ValueError
            self._root_identity = self.root.stat()
            if (type(max_file_bytes) is not int or not 1 <= max_file_bytes <= 65536
                    or type(max_output_bytes) is not int or not 1 <= max_output_bytes <= 16384):
                raise ValueError
            self._runtime = None if state_path is None else (self.root / state_path).resolve()
            if self._runtime is not None and not self._runtime.is_relative_to(self.root):
                raise ValueError
        except (OSError, ValueError, TypeError, RuntimeError):
            raise WorkspaceReadError("invalid_reader_configuration") from None
        self.max_file_bytes = max_file_bytes
        self.max_output_bytes = max_output_bytes
        self.redactor = SecretRedactor() if redactor is None else redactor

    @classmethod
    def from_settings(cls, settings):
        return cls(settings.workspace, state_path=settings.state_path)

    def _target(self, relative_path):
        if (not isinstance(relative_path, str) or not 1 <= len(relative_path) <= 500
                or "\\" in relative_path or ":" in relative_path
                or any(ord(char) < 32 or ord(char) == 127 for char in relative_path)
                or PureWindowsPath(relative_path).drive or relative_path.startswith("/")):
            raise WorkspaceReadError("invalid_path")
        parts = relative_path.split("/")
        if any(part in {"", ".", ".."} or part.endswith((".", " "))
               or ntpath.isreserved(part) for part in parts):
            raise WorkspaceReadError("invalid_path")
        if any(part.casefold() in _DENIED_DIRS
               or any(fnmatchcase(part.casefold(), pattern) for pattern in _DENIED_NAMES)
               for part in parts):
            raise WorkspaceReadError("excluded_path")
        target = self.root.joinpath(*parts)
        if self._runtime is not None:
            runtime_parent = self._runtime.parent
            if ((runtime_parent != self.root and target.is_relative_to(runtime_parent))
                    or target == self._runtime
                    or (target.parent == runtime_parent and target.name.startswith(self._runtime.name + "-"))):
                raise WorkspaceReadError("excluded_path")
        if not os.path.samestat(self.root.stat(), self._root_identity):
            raise WorkspaceReadError("workspace_changed")
        current = self.root
        for part in parts:
            current = current / part
            metadata = current.lstat()
            if (stat.S_ISLNK(metadata.st_mode)
                    or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise WorkspaceReadError("linked_path")
        resolved = target.resolve(strict=True)
        if not resolved.is_relative_to(self.root) or resolved != target:
            raise WorkspaceReadError("outside_workspace")
        return target, metadata

    def read_text(self, relative_path: str) -> WorkspaceText:
        """No partial file reads, recursion, writes, or arbitrary host paths."""
        fd = None
        try:
            target, before = self._target(relative_path)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise WorkspaceReadError("unsupported_file")
            if before.st_size > self.max_file_bytes:
                raise WorkspaceReadError("file_too_large")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(target, flags)
            opened = os.fstat(fd)
            if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or not os.path.samestat(before, opened) or _opened_path(fd) != target):
                raise WorkspaceReadError("file_changed")
            # Recheck ancestors and exclusions after opening, before reading data.
            self._target(relative_path)
            chunks, size = [], 0
            while size <= self.max_file_bytes:
                chunk = os.read(fd, min(8192, self.max_file_bytes + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            if size > self.max_file_bytes:
                raise WorkspaceReadError("file_too_large")
            after = os.fstat(fd)
            if (after.st_size != size or after.st_mtime_ns != opened.st_mtime_ns
                    or after.st_ctime_ns != opened.st_ctime_ns or after.st_nlink != 1):
                raise WorkspaceReadError("file_changed")
            text = b"".join(chunks).decode("utf-8-sig")
            if any(ord(char) < 32 and char not in "\t\r\n" for char in text):
                raise WorkspaceReadError("unsupported_encoding")
            cleaned = self.redactor.clean(text)
            if len(cleaned.encode("utf-8")) > self.max_output_bytes:
                raise WorkspaceReadError("output_too_large")
            return WorkspaceText(relative_path, cleaned, size, cleaned != text)
        except WorkspaceReadError:
            raise
        except UnicodeError:
            raise WorkspaceReadError("unsupported_encoding") from None
        except (OSError, ValueError, RuntimeError):
            raise WorkspaceReadError("file_unavailable") from None
        finally:
            if fd is not None:
                os.close(fd)
