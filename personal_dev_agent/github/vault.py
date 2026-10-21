"""Windows current-user DPAPI vault, outside the selected source workspace."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from .auth import AppCredential, GitHubError, _json


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def protect(data, *, decrypt=False):
    if os.name != "nt":
        raise GitHubError("github_windows_user_vault_required")
    source_buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), source_buffer)
    entropy_bytes = b"personal-dev-agent.github.v1.key"
    entropy_buffer = (ctypes.c_ubyte * len(entropy_bytes)).from_buffer_copy(entropy_bytes)
    entropy = Blob(len(entropy_bytes), entropy_buffer)
    result = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = (ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p,
                         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob))
    kernel.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel.LocalFree.restype = ctypes.c_void_p
    # CRYPTPROTECT_UI_FORBIDDEN; deliberately never LOCAL_MACHINE.
    if not function(ctypes.byref(source), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(result)):
        raise GitHubError("github_vault_decryption_failed" if decrypt else "github_vault_encryption_failed")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


class CredentialVault:
    def __init__(self, workspace, root=None):
        self.workspace = Path(workspace).resolve(strict=True)
        if os.name != "nt":
            raise GitHubError("github_windows_user_vault_required")
        self.root = Path(root) if root is not None else Path(os.environ["LOCALAPPDATA"]) / "PersonalDevAgent" / "github"
        self.path = self.root / "app.dpapi"
        self._check_path()

    def _check_path(self):
        absolute = self.root.absolute()
        if absolute.resolve().is_relative_to(self.workspace):
            raise GitHubError("github_vault_must_be_outside_workspace")
        for path in (self.path, *self.path.parents):
            if path.is_symlink() or path.is_junction() or (path.exists() and
                    getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise GitHubError("github_vault_link_refused")
        if self.path.exists() and self.path.stat().st_nlink != 1:
            raise GitHubError("github_vault_link_refused")

    def _secure_root(self):
        self._check_path()
        self.root.mkdir(parents=True, exist_ok=True)
        system = Path(os.environ["SystemRoot"]) / "System32"
        sid_result = subprocess.run([str(system / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
            capture_output=True, timeout=10, check=False)
        sid = re.search(rb"S-1-[0-9-]+", sid_result.stdout)
        if sid_result.returncode or sid is None:
            raise GitHubError("github_vault_owner_unconfirmed")
        security = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        descriptor = ctypes.c_void_p()
        security.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)
        security.SetFileSecurityW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p)
        kernel.LocalFree.argtypes = (ctypes.c_void_p,)
        kernel.LocalFree.restype = ctypes.c_void_p
        if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                "D:P(A;OICI;FA;;;" + sid[0].decode() + ")", 1, ctypes.byref(descriptor), None):
            raise GitHubError("github_vault_acl_failed")
        try:
            if not security.SetFileSecurityW(str(self.root), 4 | 0x80000000, descriptor):
                raise GitHubError("github_vault_acl_failed")
        finally:
            kernel.LocalFree(descriptor)

    def save(self, credential):
        self._secure_root()
        if self.path.exists():
            raise GitHubError("github_vault_already_configured")
        encrypted = protect(_json({"app_id": credential.app_id, "client_id": credential.client_id,
                                   "pem": credential.pem}).encode())
        try:
            with self.path.open("xb") as stream:
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            raise GitHubError("github_vault_save_failed") from None

    def load(self):
        self._check_path()
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError
            value = json.loads(protect(raw, decrypt=True))
            return AppCredential(**value)
        except (OSError, ValueError, TypeError):
            raise GitHubError("github_vault_unavailable_or_invalid") from None
