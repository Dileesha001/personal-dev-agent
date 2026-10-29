"""Disposable Linux Docker workers with no host mounts or container network."""
from dataclasses import dataclass
from contextvars import ContextVar
from fnmatch import fnmatchcase
import json
import io
import ntpath
import os
from pathlib import PureWindowsPath
import re
import subprocess
import threading
import tarfile
import time
import uuid

from personal_dev_agent.policy.workspace import _DENIED_DIRS, _DENIED_NAMES
from personal_dev_agent.state.redaction import SecretRedactor
from .host_process import run_command, start_command, HostCommandError, HostCommandStopped
from .environment import control_environment


LABEL = "personal-dev-agent.worker"
ENTRYPOINT = ["/usr/local/bin/python", "-I", "-B", "/opt/worker/bootstrap.py"]
PROXIES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "FTP_PROXY",
           "http_proxy", "https_proxy", "all_proxy", "no_proxy", "ftp_proxy")
TMPFS = {"/work": "rw,noexec,nosuid,nodev,size=32m,uid=10001,gid=10001,mode=700",
         "/tmp": "rw,noexec,nosuid,nodev,size=8m,uid=10001,gid=10001,mode=700"}
_docker_cancel = ContextVar("docker_control_cancel", default=None)


class WorkerError(ValueError):
    """Fixed safe code. No raw Docker errors or API environment values."""


def _image_environment(entries):
    # Only inert metadata from the pinned Python base image may reach code.
    patterns = {
        "PATH": r"/usr/local/bin:(?:/usr/local/sbin:/usr/local/bin:)?/usr/sbin:/usr/bin:/sbin:/bin|/usr/local/bin:/usr/bin:/bin",
        "LANG": r"C(?:\.UTF-8)?",
        "GPG_KEY": r"[A-F0-9]{40}",
        "PYTHON_VERSION": r"3\.14\.7",
        "PYTHON_SHA256": r"[a-f0-9]{64}",
        "PYTHONUNBUFFERED": r"1",
    }
    if not isinstance(entries, list) or len(entries) > len(patterns):
        raise WorkerError("worker_image_environment_denied")
    result = {}
    for item in entries:
        if not isinstance(item, str) or "=" not in item:
            raise WorkerError("worker_image_environment_denied")
        key, value = item.split("=", 1)
        if key in result or key not in patterns or not re.fullmatch(patterns[key], value):
            raise WorkerError("worker_image_environment_denied")
        result[key] = value
    return result


@dataclass(frozen=True)
class WorkerLimits:
    timeout_seconds: int = 10
    memory_mb: int = 128
    output_bytes: int = 65536

    def __post_init__(self):
        for value, minimum, maximum in ((self.timeout_seconds, 1, 60), (self.memory_mb, 64, 512),
                                        (self.output_bytes, 1, 65536)):
            if type(value) is not int or not minimum <= value <= maximum:
                raise WorkerError("invalid_worker_limits")


@dataclass(frozen=True)
class WorkerResult:
    status: str
    exit_code: int | None
    stdout: str
    stderr: str
    container_name: str
    image_id: str
    cleanup_confirmed: bool
    mode: str = "isolated_local"
    files_json: str | None = None
    artifact_error: str | None = None
    interpreter_version: str | None = None

    @property
    def files(self):
        return None if self.files_json is None else json.loads(self.files_json)


def _payload(files, entrypoint, operation="python"):
    if (not isinstance(files, dict) or not 1 <= len(files) <= 100
            or operation not in {"python", "unittest", "stage"}
            or (operation == "python" and not isinstance(entrypoint, str))):
        raise WorkerError("invalid_worker_input")
    try:
        normalized = set()
        for path, content in files.items():
            if (not isinstance(path, str) or not 1 <= len(path) <= 500 or path.startswith("/")
                    or "\\" in path or ":" in path or PureWindowsPath(path).drive
                    or not isinstance(content, str) or len(content.encode("utf-8")) > 65536):
                raise ValueError
            parts = path.split("/")
            if any(part in {"", ".", ".."} or ntpath.isreserved(part) or part.endswith((".", " "))
                   or any(ord(char) < 32 or ord(char) == 127 for char in part) for part in parts):
                raise ValueError
            if any(part.casefold() in _DENIED_DIRS
                   or any(fnmatchcase(part.casefold(), pattern) for pattern in _DENIED_NAMES) for part in parts):
                raise ValueError
            if path.casefold() in normalized:
                raise ValueError
            normalized.add(path.casefold())
        if any("/".join(path.casefold().split("/")[:index]) in normalized
               for path in files for index in range(1, len(path.split("/")))):
            raise ValueError
        if operation == "python" and (entrypoint not in files or not entrypoint.endswith(".py")):
            raise ValueError
        payload = {"files": files, "entrypoint": entrypoint}
        if operation != "python":
            payload["operation"] = operation
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(data) > 1_048_576:
            raise ValueError
        return data
    except (TypeError, ValueError, UnicodeError):
        raise WorkerError("invalid_worker_input") from None


class DockerWorker:
    def __init__(self, image_id, *, context=None, limits=None, redactor=None):
        if not isinstance(image_id, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
            raise WorkerError("immutable_worker_image_required")
        self.context = context or ("desktop-linux" if os.name == "nt" else "default")
        if not isinstance(self.context, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", self.context):
            raise WorkerError("invalid_docker_context")
        self.image_id = image_id
        self.limits = WorkerLimits() if limits is None else limits
        if type(self.limits) is not WorkerLimits:
            raise WorkerError("invalid_worker_limits")
        self.redactor = SecretRedactor() if redactor is None else redactor

    def _command(self, *args, timeout=15, input_data=None, ignore_cancel=False):
        try:
            result = run_command(["docker", "--context", self.context, *args], input_data=input_data,
                                 cwd=os.getcwd(), env=control_environment(), timeout=timeout,
                                 cancel=None if ignore_cancel else _docker_cancel.get())
            if result.returncode or len(result.stdout) > 1_048_576:
                raise WorkerError("docker_control_failed")
            return result.stdout
        except HostCommandStopped as error:
            raise WorkerError("cancelled" if str(error) == "cancelled" else "docker_control_timeout") from None
        except (OSError, subprocess.SubprocessError, HostCommandError):
            raise WorkerError("docker_unavailable") from None

    def _json(self, *args, **options):
        raw = self._command(*args, **options)
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError):
            raise WorkerError("invalid_docker_response") from None

    def _preflight(self):
        try:
            return self._preflight_checked()
        except (KeyError, TypeError, IndexError, AttributeError):
            raise WorkerError("invalid_docker_response") from None

    def _preflight_checked(self):
        endpoint = self._json("context", "inspect", self.context)[0]["Endpoints"]["docker"]["Host"]
        if not isinstance(endpoint, str) or not endpoint.replace("\\", "/").startswith(("npipe:////./pipe/", "unix:///")):
            raise WorkerError("local_docker_required")
        info = self._json("info", "--format", "{{json .}}")
        if (info.get("OSType") != "linux" or info.get("CgroupVersion") != "2"
                or info.get("CgroupDriver") not in {"cgroupfs", "systemd"}
                or any(info.get(key) is not True for key in ("MemoryLimit", "SwapLimit", "CpuCfsQuota", "PidsLimit"))
                or not any("seccomp" in item for item in info.get("SecurityOptions", []))):
            raise WorkerError("isolation_unavailable")
        image = self._json("image", "inspect", self.image_id)[0]
        config = image["Config"]
        _image_environment(config.get("Env", []))
        if (image["Id"] != self.image_id or image["Os"] != "linux" or config.get("Volumes")
                or config.get("Entrypoint") != ENTRYPOINT or config.get("Cmd")
                or config.get("User") != "10001:10001" or config.get("WorkingDir") != "/work"
                or config.get("Labels", {}).get("personal-dev-agent.worker.version") not in {"1", "2"}):
            raise WorkerError("invalid_worker_image")
        if not isinstance(info.get("ID"), str) or not info["ID"]:
            raise WorkerError("runtime_identity_unavailable")
        return {**config, "_runtime_id": info["ID"], "_runtime_endpoint": endpoint}

    def _create_args(self, name):
        memory = str(self.limits.memory_mb * 1024 * 1024)
        args = ["create", "--pull=never", "--name", name, "--label", LABEL + "=" + name,
                "--interactive", "--network=none", "--read-only", "--user=10001:10001", "--workdir=/work",
                "--cap-drop=ALL", "--security-opt=no-new-privileges=true", "--cgroupns=private",
                "--ipc=private", "--shm-size=8m", "--pids-limit=32", "--memory=" + memory,
                "--memory-swap=" + memory, "--cpus=0.5", "--ulimit=nofile=64:64", "--ulimit=core=0:0",
                "--stop-timeout=1", "--restart=no", "--log-driver=none"]
        for path, options in TMPFS.items():
            args.extend(("--tmpfs", path + ":" + options))
        for key in PROXIES:
            args.extend(("--env", key + "="))
        return [*args, self.image_id]

    def _verify(self, container, name, image_config, *, idle=False):
        config, host = container["Config"], container["HostConfig"]
        memory = self.limits.memory_mb * 1024 * 1024
        expected_env = _image_environment(image_config.get("Env", []))
        expected_env.update({key: "" for key in PROXIES})
        actual_env = dict(item.split("=", 1) for item in config.get("Env", []))
        if (container["Image"] != self.image_id or config.get("Labels", {}).get(LABEL) != name
                or config.get("Entrypoint") != ENTRYPOINT or config.get("Cmd") != (["idle"] if idle else None)
                or config.get("User") != "10001:10001" or config.get("WorkingDir") != "/work"
                or actual_env != expected_env or len(actual_env) != len(config.get("Env", []))
                or host.get("NetworkMode") != "none"
                or host.get("ReadonlyRootfs") is not True or host.get("Privileged") is not False
                or host.get("CapDrop") != ["ALL"] or host.get("CapAdd")
                or host.get("SecurityOpt") != ["no-new-privileges=true"]
                or host.get("Binds") or host.get("Mounts") or container.get("Mounts")
                or host.get("Devices") or host.get("DeviceRequests") or host.get("PortBindings")
                or host.get("PidMode") or host.get("IpcMode") != "private" or host.get("CgroupnsMode") != "private"
                or host.get("Memory") != memory or host.get("MemorySwap") != memory
                or host.get("NanoCpus") != 500_000_000 or host.get("PidsLimit") != 32
                or host.get("Tmpfs") != TMPFS or host.get("LogConfig", {}).get("Type") != "none"):
            raise WorkerError("worker_policy_mismatch")

    def run(self, files, *, entrypoint="main.py", cancel=None):
        return self._run(files, entrypoint=entrypoint, cancel=cancel)

    def run_checks(self, files, *, cancel=None, observer=None):
        """Only the fixed Python unittest command, with validated file collection."""
        return self._run(files, entrypoint=None, operation="unittest", collect=True, cancel=cancel, observer=observer)

    def _collect(self, name):
        """Consume bounded tar DATA from the trusted image collector; never extract it."""
        process = start_command(["docker", "--context", self.context, "exec", name,
                                    "/usr/local/bin/python", "-I", "-B", "/opt/worker/collect.py"],
                                   cwd=os.getcwd(), env=control_environment())
        process.stdin.close()
        raw = bytearray()
        overflow = threading.Event()
        def drain():
            try:
                while chunk := process.stdout.read(8192):
                    remaining = 2_097_152 - len(raw)
                    raw.extend(chunk[:max(0, remaining)])
                    if len(chunk) > remaining:
                        overflow.set()
            except (OSError, ValueError):
                pass
        thread = threading.Thread(target=drain, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        try:
            while process.poll() is None:
                cancel = _docker_cancel.get()
                if cancel is not None and cancel.is_set():
                    raise WorkerError("artifact_collection_cancelled")
                if overflow.is_set() or time.monotonic() >= deadline:
                    process.kill()
                    raise WorkerError("artifact_limit")
                time.sleep(0.02)
            thread.join(timeout=5)
            if process.returncode or thread.is_alive() or overflow.is_set():
                raise WorkerError("artifact_collection_failed")
            return _archive_files(bytes(raw))
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            thread.join(timeout=5)
            process.stdout.close()
            process.stderr.close()
            process.close()

    def _run(self, files, *, cancel=None, **options):
        token = _docker_cancel.set(cancel)
        try:
            return self._execute(files, cancel=cancel, **options)
        finally:
            _docker_cancel.reset(token)

    def _execute(self, files, *, entrypoint, operation="python", collect=False, cancel=None, observer=None):
        data = _payload(files, entrypoint, operation)
        if cancel is not None and cancel.is_set():
            raise WorkerError("cancelled_before_dispatch")
        image_config = self._preflight()
        if collect and image_config.get("Labels", {}).get("personal-dev-agent.worker.version") != "2":
            raise WorkerError("worker_image_upgrade_required")
        name = "pda-worker-" + uuid.uuid4().hex
        process = None
        result = None
        create_attempted = False
        labels = None
        try:
            if observer is not None:
                labels = observer.container_intent(name, self.image_id, self.context,
                    runtime_id=image_config["_runtime_id"], endpoint=image_config["_runtime_endpoint"])
            create_attempted = True
            create_args = self._create_args(name)
            if labels:
                create_args = create_args[:-1] + [value for key, value in labels.items() for value in ("--label", key + "=" + value)] + create_args[-1:]
            self._command(*create_args, *(["idle"] if collect else []))
            container = self._json("container", "inspect", name)[0]
            if collect:
                self._verify(container, name, image_config, idle=True)
            else:
                self._verify(container, name, image_config)
            if labels and any(container["Config"].get("Labels", {}).get(key) != value for key, value in labels.items()):
                raise WorkerError("worker_ownership_mismatch")
            if cancel is not None and cancel.is_set():
                raise WorkerError("cancelled_before_dispatch")
            if collect:
                self._command("start", name)
                self._command("exec", "--interactive", name, *ENTRYPOINT,
                              input_data=_payload(files, None, "stage"))
                interpreter_version = self._command("exec", name, "/usr/local/bin/python", "--version").decode("ascii").strip()
                command = ["exec", name, "/usr/local/bin/python", "-I", "-B", "-c", CHECK_LAUNCHER]
                data = b""
            else:
                interpreter_version = None
                command = ["start", "--attach", "--interactive", name]
            process = start_command(["docker", "--context", self.context, *command], cwd=os.getcwd(), env=control_environment())
            buffers = [bytearray(), bytearray()]
            lock = threading.Lock()
            overflow = threading.Event()
            def drain(stream, index):
                try:
                    while chunk := stream.read(4096):
                        with lock:
                            remaining = self.limits.output_bytes - sum(map(len, buffers))
                            buffers[index].extend(chunk[:max(0, remaining)])
                            if len(chunk) > remaining:
                                overflow.set()
                except (OSError, ValueError):
                    pass
            def send():
                try:
                    process.stdin.write(data)
                    process.stdin.close()
                except (OSError, ValueError):
                    pass
            threads = [threading.Thread(target=drain, args=(process.stdout, 0), daemon=True),
                       threading.Thread(target=drain, args=(process.stderr, 1), daemon=True),
                       threading.Thread(target=send, daemon=True)]
            for thread in threads:
                thread.start()
            deadline = time.monotonic() + self.limits.timeout_seconds
            status = None
            last_stream, last_size = 0, -1
            while process.poll() is None:
                if observer is not None and time.monotonic() - last_stream >= 0.2:
                    with lock:
                        size = sum(map(len, buffers))
                        if size != last_size:
                            observer.output(*(bytes(buffer).decode("utf-8", errors="replace") for buffer in buffers))
                            last_size = size
                    last_stream = time.monotonic()
                if cancel is not None and cancel.is_set():
                    status = "cancelled"
                elif overflow.is_set():
                    status = "output_limit"
                elif time.monotonic() >= deadline:
                    status = "timeout"
                if status:
                    try:
                        self._command("kill", name, ignore_cancel=True)
                    except WorkerError:
                        if self._json("container", "inspect", name, ignore_cancel=True)[0]["State"].get("Running"):
                            raise
                    break
                time.sleep(0.02)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            for thread in threads:
                thread.join(timeout=5)
            state = self._json("container", "inspect", name, ignore_cancel=True)[0]["State"]
            if (state.get("Error") or (not collect and (state.get("Running") or state.get("Status") != "exited"))
                    or (collect and status is None and not state.get("Running"))):
                raise WorkerError("worker_execution_unconfirmed")
            exit_code = process.returncode if collect else state.get("ExitCode")
            if status is None:
                status = ("output_limit" if overflow.is_set() else "oom_killed" if state.get("OOMKilled") else
                          "completed" if exit_code == 0 else "failed")
            output = [self.redactor.clean(bytes(buffer).decode("utf-8", errors="replace")) for buffer in buffers]
            if observer is not None:
                observer.output(*output)
            # Redaction can increase length. Bound the returned combined text too.
            remaining = self.limits.output_bytes
            for index, value in enumerate(output):
                encoded = value.encode("utf-8")[:remaining]
                output[index] = encoded.decode("utf-8", errors="ignore")
                remaining -= len(encoded)
            collected, artifact_error = None, None
            if collect and state.get("Running"):
                try:
                    collected = json.dumps(self._collect(name), ensure_ascii=True, allow_nan=False)
                except WorkerError as error:
                    artifact_error = str(error)
            elif collect:
                artifact_error = "check_interrupted"
            result = WorkerResult(status, exit_code, *output, name, self.image_id, False,
                                  files_json=collected, artifact_error=artifact_error, interpreter_version=interpreter_version)
        except (OSError, subprocess.SubprocessError, HostCommandError, KeyError, TypeError, IndexError):
            raise WorkerError("worker_transport_failed") from None
        finally:
            cleanup_failed = False
            if create_attempted:
                # Name is application-generated. Remove only our exact container;
                # never prune volumes/images or recursively delete a host path.
                try:
                    self._command("container", "rm", "--force", name, ignore_cancel=True)
                except WorkerError:
                    cleanup_failed = True
            if process is not None:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                for stream in (process.stdin, process.stdout, process.stderr):
                    stream.close()
                process.close()
            if cleanup_failed:
                raise WorkerError("worker_cleanup_unconfirmed") from None
            if create_attempted and observer is not None:
                observer.container_cleaned(name)
        from dataclasses import replace
        return replace(result, cleanup_confirmed=True)


def _archive_files(raw):
    files = {}
    total = 0
    try:
        if len(raw) > 2_097_152:
            raise ValueError
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            for count, member in enumerate(archive):
                if count >= 250 or not (member.isdir() or member.isreg()):
                    raise ValueError
                name = member.name.removeprefix("./").rstrip("/")
                if name in {"", "."} and member.isdir():
                    continue
                # Validate directory names too; no links, traversal, special files
                # or secret paths can be smuggled into a returned artifact.
                _payload({name: ""}, None, "unittest")
                if member.isdir():
                    continue
                if name in files or len(files) >= 100 or not 0 <= member.size <= 65536:
                    raise ValueError
                total += member.size
                if total > 1_048_576:
                    raise ValueError
                content = archive.extractfile(member).read(65537)
                if len(content) != member.size:
                    raise ValueError
                files[name] = content.decode("utf-8")
        if files:
            _payload(files, None, "unittest")
        return files
    except (ValueError, TypeError, OSError, tarfile.TarError, UnicodeError):
        raise WorkerError("invalid_worker_artifact") from None


CHECK_COMMAND = ("python", "-m", "unittest", "discover", "-s", "tests", "-v")
CHECK_LAUNCHER = "import os,sys,unittest; os.environ.clear(); os.environ.update(PATH='/usr/local/bin:/usr/bin:/bin',HOME='/tmp',LANG='C.UTF-8',PYTHONUNBUFFERED='1'); sys.path.insert(0, '/work'); unittest.main(module=None,argv=['unittest','discover','-s','tests','-v'])"
