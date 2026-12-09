"""Desktop runtime supervision: single-instance mutex, Win32 Job Object, and loopback processes."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from http.server import ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading

from personal_dev_agent.adapters.models.contract import ProviderError
from personal_dev_agent.adapters.models.ollama import validate_ollama_url
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import ConfigurationError, Settings, _validate_loopback_http_url, load_settings
from personal_dev_agent.desktop import bundle_root, ensure_desktop_dirs, is_frozen, resolve_desktop_paths
from personal_dev_agent.memory.store import MemoryStore
from personal_dev_agent.state.store import StateStore
from personal_dev_agent.web.api import _probe_loopback_http
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler


MUTEX_NAME = r"Local\JARVIS_Desktop_v2"
ERROR_ALREADY_EXISTS = 183
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
SW_SHOW = 5
SW_RESTORE = 9
WM_APP_SHOW_WINDOW = 0x0400 + 2
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001
_TRUTHY = {"1", "true", "yes", "on"}


def _kernel32_and_user32():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    return ctypes, wintypes, kernel32, user32


def _make_job_extended_limit_struct():
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    return ctypes, JOBOBJECT_EXTENDED_LIMIT_INFORMATION


class SingleInstanceGuard:
    """Enforce a single desktop instance using a named Win32 mutex."""

    def __init__(
        self,
        mutex_name: str = MUTEX_NAME,
        window_title: str = "J.A.R.V.I.S",
        *,
        create_mutex_fn=None,
        get_last_error_fn=None,
        close_handle_fn=None,
        find_window_fn=None,
        show_window_fn=None,
        set_foreground_fn=None,
        is_windows: bool | None = None,
    ):
        self.mutex_name = mutex_name
        self.window_title = window_title
        self._is_windows = (os.name == "nt") if is_windows is None else bool(is_windows)
        self._create_mutex_fn = create_mutex_fn
        self._get_last_error_fn = get_last_error_fn
        self._close_handle_fn = close_handle_fn
        self._find_window_fn = find_window_fn
        self._show_window_fn = show_window_fn
        self._set_foreground_fn = set_foreground_fn
        self._handle = None
        self.already_running = False

    def acquire(self) -> bool:
        if not self._is_windows and self._create_mutex_fn is None:
            self.already_running = False
            return True
        if self._create_mutex_fn is not None:
            handle = self._create_mutex_fn(None, False, self.mutex_name)
            last_error = int(self._get_last_error_fn()) if self._get_last_error_fn is not None else 0
            close_fn = self._close_handle_fn
        else:
            ctypes, _wt, kernel32, _u32 = _kernel32_and_user32()
            ctypes.set_last_error(0)
            handle = kernel32.CreateMutexW(None, False, self.mutex_name)
            last_error = ctypes.get_last_error()
            close_fn = kernel32.CloseHandle
        if not handle:
            raise OSError(f"CreateMutexW failed for {self.mutex_name} (error {last_error})")
        if last_error == ERROR_ALREADY_EXISTS:
            if close_fn is not None:
                close_fn(handle)
            self.already_running = True
            self._handle = None
            return False
        self._handle = handle
        self.already_running = False
        return True

    def focus_existing_window(self) -> bool:
        if not self._is_windows and self._find_window_fn is None:
            return False
        if self._find_window_fn is not None:
            hwnd = self._find_window_fn(None, self.window_title)
            if not hwnd:
                return False
            if self._show_window_fn is not None:
                self._show_window_fn(hwnd, SW_RESTORE)
            if self._set_foreground_fn is not None:
                self._set_foreground_fn(hwnd)
            return True
        _ctypes, _wt, _k32, user32 = _kernel32_and_user32()
        notified = False
        tray_hwnd = user32.FindWindowW("JarvisTrayWindow", "JARVIS Tray")
        if tray_hwnd:
            user32.PostMessageW(tray_hwnd, WM_APP_SHOW_WINDOW, 0, 0)
            notified = True
        hwnd = user32.FindWindowW(None, self.window_title)
        if hwnd:
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            notified = True
        return notified

    def release(self) -> None:
        if not self._handle:
            return
        handle = self._handle
        self._handle = None
        if self._close_handle_fn is not None:
            self._close_handle_fn(handle)
        elif self._is_windows:
            _ctypes, _wt, kernel32, _u32 = _kernel32_and_user32()
            kernel32.CloseHandle(handle)

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_args):
        self.release()


class Win32JobObject:
    """Win32 Job Object with KILL_ON_JOB_CLOSE so no child survives exit or crash."""

    def __init__(
        self,
        *,
        create_job_fn=None,
        set_info_fn=None,
        assign_fn=None,
        close_handle_fn=None,
        open_process_fn=None,
        is_windows: bool | None = None,
    ):
        self._is_windows = (os.name == "nt") if is_windows is None else bool(is_windows)
        self._create_job_fn = create_job_fn
        self._set_info_fn = set_info_fn
        self._assign_fn = assign_fn
        self._close_handle_fn = close_handle_fn
        self._open_process_fn = open_process_fn
        self._handle = None
        self.assigned_pids: list[int] = []

    def create(self) -> bool:
        if self._handle is not None:
            return True
        if not self._is_windows and self._create_job_fn is None:
            return False
        if self._create_job_fn is not None:
            handle = self._create_job_fn(None, None)
            if not handle:
                raise OSError("CreateJobObjectW failed")
            if self._set_info_fn is not None:
                ok = self._set_info_fn(
                    handle,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    {"LimitFlags": JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE},
                )
                if not ok:
                    if self._close_handle_fn is not None:
                        self._close_handle_fn(handle)
                    raise OSError("SetInformationJobObject failed")
            self._handle = handle
            return True

        ctypes, _wt, kernel32, _u32 = _kernel32_and_user32()
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise OSError(f"CreateJobObjectW failed (error {ctypes.get_last_error()})")
        _ct, JOBOBJECT_EXTENDED_LIMIT_INFORMATION = _make_job_extended_limit_struct()
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            handle,
            JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            err = ctypes.get_last_error()
            kernel32.CloseHandle(handle)
            raise OSError(f"SetInformationJobObject failed (error {err})")
        self._handle = handle
        return True

    def assign_process(self, proc_or_handle) -> bool:
        if self._handle is None:
            return False
        pid = getattr(proc_or_handle, "pid", None)
        raw_handle = getattr(proc_or_handle, "_handle", None)
        target = int(raw_handle) if raw_handle is not None else int(proc_or_handle) if isinstance(proc_or_handle, int) else None
        if self._assign_fn is not None:
            assign_target = target if target is not None else pid
            ok = bool(self._assign_fn(self._handle, assign_target))
            if ok and pid is not None:
                self.assigned_pids.append(int(pid))
            return ok
        if not self._is_windows:
            return False
        _ctypes, _wt, kernel32, _u32 = _kernel32_and_user32()
        opened = None
        try:
            proc_handle = target
            if proc_handle is None and pid is not None:
                opened = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, int(pid))
                proc_handle = opened
            if not proc_handle:
                return False
            ok = bool(kernel32.AssignProcessToJobObject(self._handle, proc_handle))
            if ok and pid is not None:
                self.assigned_pids.append(int(pid))
            return ok
        finally:
            if opened:
                kernel32.CloseHandle(opened)

    def close(self) -> None:
        if self._handle is None:
            return
        handle = self._handle
        self._handle = None
        if self._close_handle_fn is not None:
            self._close_handle_fn(handle)
        elif self._is_windows:
            _ctypes, _wt, kernel32, _u32 = _kernel32_and_user32()
            kernel32.CloseHandle(handle)


@dataclass(frozen=True)
class SupervisorConfig:
    core_port: int = 8765
    voice_port: int = 8766
    ollama_url: str = "http://127.0.0.1:11434"
    start_ollama: bool = True
    start_voice: bool = True
    model_provider: str | None = None
    data_root: Path | None = None

    def __post_init__(self):
        if not isinstance(self.core_port, int) or isinstance(self.core_port, bool) or not 0 <= self.core_port <= 65535:
            raise ConfigurationError("Desktop core port must be 0-65535")
        if not isinstance(self.voice_port, int) or isinstance(self.voice_port, bool) or not 1 <= self.voice_port <= 65535:
            raise ConfigurationError("Desktop voice port must be 1-65535")
        validate_ollama_url(self.ollama_url)
        voice_url = f"http://127.0.0.1:{self.voice_port}"
        _validate_loopback_http_url(voice_url, "Voice port must bind on loopback")
        if self.model_provider is not None and self.model_provider not in {"mock", "ollama"}:
            raise ConfigurationError("Model provider must be mock or ollama")


def _assert_zero_cost_gates(environ: Mapping[str, str]) -> None:
    if environ.get("OPENAI_ALLOW_PAID", "").strip().lower() in _TRUTHY:
        raise ConfigurationError("Desktop mode blocks OPENAI_ALLOW_PAID to preserve the zero-cost invariant")
    if environ.get("AGENT_ENABLE_LIVE_MODEL", "").strip().lower() in _TRUTHY:
        raise ConfigurationError("Desktop mode blocks AGENT_ENABLE_LIVE_MODEL to preserve local-only execution")
    if environ.get("OPENAI_API_KEY", "").strip():
        raise ConfigurationError("Desktop mode blocks OPENAI_API_KEY; use local Ollama or offline mock")


def _discover_voice_python(base_root: Path, *, exe_dir: Path | None = None) -> Path | None:
    resolved_exe_dir = exe_dir
    if resolved_exe_dir is None and is_frozen():
        resolved_exe_dir = Path(sys.executable).resolve().parent
    candidates: list[Path] = []
    if resolved_exe_dir is not None:
        candidates.extend([
            resolved_exe_dir / "voice-runtime" / "python.exe",
            resolved_exe_dir / "voice-runtime" / "Scripts" / "python.exe",
        ])
    candidates.extend([
        base_root / "voice-runtime" / "python.exe",
        base_root / "voice-runtime" / "Scripts" / "python.exe",
        base_root / ".venv-voice" / "Scripts" / "python.exe",
        base_root / ".venv-voice" / "bin" / "python",
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _resolve_voice_pythonpath(voice_python: Path, base_root: Path) -> str:
    roots: list[str] = []
    for candidate in (voice_python.parent / "app", voice_python.parent.parent / "app", base_root):
        if candidate.is_dir():
            text = str(candidate)
            if text not in roots:
                roots.append(text)
    return os.pathsep.join(roots) if roots else str(base_root)


def _discover_ollama_models(ollama_url: str, *, timeout: float = 0.5) -> list[str]:
    """Return locally installed Ollama model names from GET /api/tags, or [] if unavailable."""
    try:
        host, port, normalized = validate_ollama_url(ollama_url)
    except ProviderError:
        return []
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", "/api/tags", headers={"Host": f"{host}:{port}", "Origin": normalized, "Accept": "application/json"})
        resp = conn.getresponse()
        raw = resp.read(262_144)
        if resp.status != 200 or not raw:
            return []
        data = json.loads(raw.decode("utf-8"))
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            return []
        names: list[str] = []
        for entry in models:
            if isinstance(entry, dict):
                name = entry.get("name")
                if isinstance(name, str) and name.strip():
                    names.append(name.strip())
        return names
    except (OSError, TimeoutError, ValueError, http.client.HTTPException):
        return []
    finally:
        conn.close()


class ProcessSupervisor:
    """Supervise the in-process Core HTTP server plus optional Ollama and voice sidecars."""

    def __init__(
        self,
        config: SupervisorConfig | None = None,
        *,
        settings: Settings | None = None,
        environ: Mapping[str, str] | None = None,
        job_object: Win32JobObject | None = None,
        popen_fn=None,
        probe_fn=None,
        which_fn=None,
    ):
        self.config = SupervisorConfig() if config is None else config
        self._environ = dict(os.environ if environ is None else environ)
        _assert_zero_cost_gates(self._environ)
        self._job = Win32JobObject() if job_object is None else job_object
        self._popen = subprocess.Popen if popen_fn is None else popen_fn
        self._probe = _probe_loopback_http if probe_fn is None else probe_fn
        self._which = shutil.which if which_fn is None else which_fn
        self._lock = threading.Lock()
        self._started = False
        self._owner_secret = secrets.token_urlsafe(32)
        self._desktop_bootstrap_token = secrets.token_urlsafe(32)
        self._settings = settings
        self._paths = None
        self._server: ThreadingHTTPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._children: dict[str, subprocess.Popen] = {}
        self.core_url = f"http://127.0.0.1:{self.config.core_port}"
        self.voice_url = f"http://127.0.0.1:{self.config.voice_port}"

    @property
    def desktop_bootstrap_token(self) -> str:
        return self._desktop_bootstrap_token

    @property
    def voice_available(self) -> bool:
        return bool(self._probe(self.voice_url, "/voice/status", timeout=0.3))

    def _build_settings(self) -> Settings:
        paths = ensure_desktop_dirs(
            resolve_desktop_paths(environ=self._environ, override_root=self.config.data_root)
        )
        self._paths = paths
        if self._settings is not None:
            resolved = self._settings
        else:
            env_copy = dict(self._environ)
            env_copy.setdefault("JARVIS_DATA_DIR", str(paths.data_dir))
            resolved = load_settings(env_copy)
        provider = self.config.model_provider or resolved.model_provider
        ollama_model = resolved.jarvis_ollama_model
        if (
            self.config.model_provider is None
            and self._settings is None
            and "MODEL_PROVIDER" not in self._environ
            and self._probe is _probe_loopback_http
        ):
            installed = _discover_ollama_models(self.config.ollama_url)
            if installed:
                provider = "ollama"
                if ollama_model not in installed:
                    ollama_model = installed[0]
        model_name = ollama_model if provider == "ollama" else "offline-mock"
        state_path = resolved.state_path
        if (
            self._settings is None
            and "AGENT_STATE_PATH" not in self._environ
            and state_path is not None
            and not state_path.is_relative_to(paths.data_dir)
        ):
            state_path = paths.data_dir / "agent.sqlite3"
        return replace(
            resolved,
            state_path=state_path,
            data_dir=paths.data_dir,
            jarvis_ollama_url=self.config.ollama_url,
            jarvis_ollama_model=ollama_model,
            jarvis_voice_url=self.voice_url,
            model_provider=provider,
            model_name=model_name,
        )

    def _spawn_child(self, name: str, cmd: list[str], *, env: dict[str, str] | None = None) -> bool:
        kwargs: dict = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if env is not None:
            kwargs["env"] = env
        if os.name == "nt" and self._popen is subprocess.Popen:
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = self._popen(cmd, **kwargs)
        except OSError:
            return False
        self._children[name] = proc
        self._job.assign_process(proc)
        return True

    def _maybe_start_ollama(self) -> None:
        if not self.config.start_ollama:
            return
        if self._probe(self.config.ollama_url, "/api/tags", timeout=0.3):
            return
        ollama_bin = self._which("ollama")
        if not ollama_bin:
            return
        host, port, _normalized = validate_ollama_url(self.config.ollama_url)
        child_env = dict(self._environ)
        child_env["OLLAMA_HOST"] = f"{host}:{port}"
        self._spawn_child("ollama", [ollama_bin, "serve"], env=child_env)

    def _maybe_start_voice(self, settings: Settings) -> None:
        if not self.config.start_voice:
            return
        root = bundle_root()
        voice_python = _discover_voice_python(root)
        if voice_python is None:
            return
        if self._probe(self.voice_url, "/voice/status", timeout=0.3):
            return
        child_env = dict(self._environ)
        child_env["AGENT_OWNER_SECRET"] = self._owner_secret
        if self._paths is not None:
            child_env.setdefault("JARVIS_DATA_DIR", str(self._paths.root))
        child_env.setdefault("PYTHONPATH", _resolve_voice_pythonpath(voice_python, root))
        self._spawn_child(
            "voice",
            [
                str(voice_python),
                "-m",
                "personal_dev_agent.voice",
                "--port",
                str(self.config.voice_port),
                "--core-url",
                self.core_url,
            ],
            env=child_env,
        )

    def start(self) -> str:
        with self._lock:
            if self._started:
                return self.core_url
            _assert_zero_cost_gates(self._environ)
            self._job.create()
            self._maybe_start_ollama()
            settings = self._build_settings()
            auth = OwnerAuth(self._owner_secret)
            store = StateStore(settings.state_path)
            memory_root = settings.data_dir if settings.data_dir is not None else (settings.workspace / "data")
            memory_store = MemoryStore(
                memory_root / "jarvis_memory.sqlite3",
                workspace=settings.workspace,
                owner_id=store.owner_id,
                data_dir=settings.data_dir,
            )
            service = AgentService(settings, store=store, memory_store=memory_store)
            try:
                httpd = ThreadingHTTPServer(("127.0.0.1", self.config.core_port), Handler)
            except OSError:
                if self.config.core_port == 0:
                    raise
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            httpd.daemon_threads = True
            httpd.settings = settings
            httpd.auth = auth
            httpd.service = service
            httpd.desktop_bootstrap_token = self._desktop_bootstrap_token
            self._server = httpd
            self.core_url = f"http://127.0.0.1:{httpd.server_port}"
            thread = threading.Thread(target=httpd.serve_forever, name="jarvis-core-http", daemon=True)
            thread.start()
            self._server_thread = thread
            self._maybe_start_voice(settings)
            self._started = True
            return self.core_url

    def boot_status(self) -> dict:
        if self._server is not None and hasattr(self._server, "router"):
            return self._server.router._boot_health()
        settings = self._settings or self._build_settings()
        ollama_ok = bool(self._probe(self.config.ollama_url, "/api/tags", timeout=0.3))
        voice_ok = bool(self._probe(self.voice_url, "/voice/status", timeout=0.3))
        from personal_dev_agent.tools import build_default_registry
        tool_count = len(build_default_registry().list_specs())
        return {
            "ok": True,
            "ready": True,
            "percent": 100,
            "stage": "ready",
            "label": "SYSTEM ONLINE",
            "mode": "local" if settings.model_provider == "ollama" else "offline",
            "cost": "INR 0 / $0",
            "tool_count": tool_count,
            "ollama_available": ollama_ok,
            "voice_available": voice_ok,
            "steps": [
                {"id": "kernel", "label": "KERNEL INIT", "percent": 15, "status": "done"},
                {"id": "server", "label": "CALIBRATING", "percent": 33, "status": "done"},
                {"id": "ollama", "label": "NEURAL CORE", "percent": 52, "status": "done" if ollama_ok else "fallback"},
                {"id": "tools", "label": "TOOL MATRIX", "percent": 72, "status": "done" if tool_count > 0 else "error"},
                {"id": "voice", "label": "VOICE LINK", "percent": 88, "status": "done" if voice_ok else "optional"},
                {"id": "ready", "label": "SYSTEM ONLINE", "percent": 100, "status": "done"},
            ],
        }

    def status_snapshot(self) -> dict:
        return {
            "started": self._started,
            "frozen": is_frozen(),
            "core_url": self.core_url,
            "voice_url": self.voice_url,
            "ollama_url": self.config.ollama_url,
            "children": sorted(self._children),
            "assigned_pids": list(self._job.assigned_pids),
        }

    def shutdown(self) -> None:
        with self._lock:
            server = self._server
            thread = self._server_thread
            children = list(self._children.items())
            self._server = None
            self._server_thread = None
            self._children.clear()
            self._started = False

        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                if hasattr(server, "router"):
                    server.router.close()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

        for _name, proc in children:
            try:
                if getattr(proc, "poll", lambda: 0)() is None:
                    proc.terminate()
            except OSError:
                pass
        for _name, proc in children:
            try:
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except OSError:
                    pass
        self._job.close()


__all__ = [
    "ERROR_ALREADY_EXISTS",
    "JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS",
    "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE",
    "MUTEX_NAME",
    "ProcessSupervisor",
    "SingleInstanceGuard",
    "SupervisorConfig",
    "Win32JobObject",
]
