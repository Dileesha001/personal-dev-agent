"""Local host-subprocess and Docker worker bridge for JARVIS Dev Copilot (never EC2)."""
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import uuid

from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.worker.docker import DockerWorker, WorkerError, WorkerLimits, WorkerResult, _payload
from personal_dev_agent.worker.environment import control_environment
from personal_dev_agent.worker.host_process import HostCommandError, HostCommandStopped, run_command


class CopilotError(ValueError):
    """Raised on invalid Dev Copilot worker mode, scope, or workflow state."""


_HOST_WORKER_DIGEST = "sha256:" + hashlib.sha256(b"jarvis-local-host-worker-v1").hexdigest()


class HostSubprocessWorker:
    """Disposable host-process test runner using isolated temp directories (no shell)."""

    def __init__(
        self,
        *,
        limits: WorkerLimits | None = None,
        redactor: SecretRedactor | None = None,
        python_executable: str | None = None,
    ):
        self.image_id = _HOST_WORKER_DIGEST
        self.context = "local-host"
        self.limits = WorkerLimits() if limits is None else limits
        if type(self.limits) is not WorkerLimits:
            raise WorkerError("invalid_worker_limits")
        self.redactor = SecretRedactor() if redactor is None else redactor
        self.python_executable = sys.executable if python_executable is None else python_executable

    def run_checks(self, files: dict[str, str], *, cancel=None) -> WorkerResult:
        _payload(files, None, "unittest")
        name = "host-worker-" + uuid.uuid4().hex[:12]
        if cancel is not None and cancel.is_set():
            return WorkerResult(
                status="cancelled",
                exit_code=None,
                stdout="",
                stderr="",
                container_name=name,
                image_id=self.image_id,
                cleanup_confirmed=True,
                mode="isolated_local",
                interpreter_version=platform.python_version(),
            )

        work_dir: Path | None = None
        env = control_environment()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"

        try:
            with tempfile.TemporaryDirectory(prefix="jarvis-host-worker-") as tmp_dir:
                work_dir = Path(tmp_dir).resolve()
                for rel_path, content in files.items():
                    dest = (work_dir / rel_path).resolve()
                    if not dest.is_relative_to(work_dir):
                        raise WorkerError("invalid_worker_input")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(content.encode("utf-8"))

                cmd = [
                    self.python_executable,
                    "-I",
                    "-B",
                    "-c",
                    "import os, runpy, sys; sys.path.insert(0, os.getcwd()); "
                    "sys.argv = ['unittest', 'discover', '-s', 'tests', '-v']; "
                    "runpy.run_module('unittest', run_name='__main__')",
                ]
                try:
                    proc = run_command(
                        cmd,
                        cwd=work_dir,
                        env=env,
                        timeout=self.limits.timeout_seconds,
                        cancel=cancel,
                    )
                except HostCommandStopped as stopped:
                    reason = "cancelled" if str(stopped) == "cancelled" else "timeout"
                    return WorkerResult(
                        status=reason,
                        exit_code=None,
                        stdout="",
                        stderr="",
                        container_name=name,
                        image_id=self.image_id,
                        cleanup_confirmed=(work_dir is None or not work_dir.exists()),
                        mode="isolated_local",
                        interpreter_version=platform.python_version(),
                    )
                except (OSError, HostCommandError) as error:
                    raise WorkerError("host_worker_failed") from error

                after_files: dict[str, str] = {}
                for root_dir, dirnames, filenames in os.walk(work_dir, followlinks=False):
                    dirnames[:] = [d for d in dirnames if d != "__pycache__"]
                    for fname in filenames:
                        if fname.endswith(".pyc"):
                            continue
                        fpath = Path(root_dir) / fname
                        rel = fpath.relative_to(work_dir).as_posix()
                        after_files[rel] = fpath.read_bytes().decode("utf-8")

            cleanup_confirmed = work_dir is None or not work_dir.exists()
            max_out = self.limits.output_bytes
            stdout = self.redactor.clean(proc.stdout.decode("utf-8", errors="replace"))[:max_out]
            stderr = self.redactor.clean(proc.stderr.decode("utf-8", errors="replace"))[:max_out]
            status = "completed" if proc.returncode == 0 else "failed"
            return WorkerResult(
                status=status,
                exit_code=int(proc.returncode),
                stdout=stdout,
                stderr=stderr,
                container_name=name,
                image_id=self.image_id,
                cleanup_confirmed=cleanup_confirmed,
                mode="isolated_local",
                files_json=json.dumps(after_files, ensure_ascii=False, allow_nan=False),
                interpreter_version=platform.python_version(),
            )
        except WorkerError:
            raise
        except (OSError, UnicodeError, ValueError) as error:
            raise WorkerError("host_worker_failed") from error


def select_local_worker(
    mode: str = "host",
    *,
    image_id: str | None = None,
    context: str | None = None,
    limits: WorkerLimits | None = None,
    redactor: SecretRedactor | None = None,
):
    """Select local host or Docker worker while keeping EC2 permanently disabled."""
    normalized = (mode or "host").strip().lower()
    if normalized == "ec2" or "ec2" in normalized or normalized == "cloud":
        raise CopilotError("ec2_worker_disabled")
    if normalized == "host":
        return HostSubprocessWorker(limits=limits, redactor=redactor)
    if normalized == "docker":
        if not image_id:
            raise CopilotError("docker_image_digest_required")
        return DockerWorker(image_id, context=context, limits=limits, redactor=redactor)
    raise CopilotError(f"unsupported_worker_mode: {mode}")
