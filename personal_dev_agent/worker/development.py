"""Scoped local Git jobs. Generated code is executed only by DockerWorker."""
from dataclasses import asdict, dataclass
from contextvars import ContextVar
from datetime import datetime, timezone
import math
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
import uuid

from personal_dev_agent.config import Settings
from personal_dev_agent.state.redaction import SecretRedactor
from .docker import CHECK_COMMAND, DockerWorker, WorkerError, _payload
from .host_process import run_command, HostCommandError, HostCommandStopped


class DevelopmentError(ValueError):
    """Fixed error code without source paths, Git stderr or source contents."""


_git_deadline = ContextVar("development_git_deadline", default=None)
_git_cancel = ContextVar("development_git_cancel", default=None)
_git_observer = ContextVar("development_git_observer", default=None)


def content_digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class FileEdit:
    path: str
    expected_sha256: str | None
    content: str | None


@dataclass(frozen=True)
class DevelopmentResult:
    report_json: str

    @property
    def report(self):
        return json.loads(self.report_json)


def _git(directory, hooks, *args, data=None):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1",
                       GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="file",
                       GIT_AUTHOR_NAME="Personal Dev Agent", GIT_AUTHOR_EMAIL="agent@localhost",
                       GIT_COMMITTER_NAME="Personal Dev Agent", GIT_COMMITTER_EMAIL="agent@localhost")
    try:
        deadline = _git_deadline.get()
        timeout = 20 if deadline is None else min(20, deadline - time.monotonic())
        if timeout <= 0:
            raise DevelopmentError("job_timeout")
        observer = _git_observer.get()
        if observer is not None:
            observer.command_started(args[0])
        result = run_command(["git", "-c", "core.hooksPath=" + str(hooks), "-c", "core.fsmonitor=false",
                                 "-c", "core.autocrlf=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false",
                                 "-c", "commit.gpgsign=false", "-C", str(directory), *args], input_data=data,
                                cwd=directory, env=environment, timeout=timeout, cancel=_git_cancel.get())
        if observer is not None:
            observer.command_finished(args[0], result.returncode)
        if result.returncode or len(result.stdout) > 2_097_152:
            raise DevelopmentError("git_operation_failed")
        return result.stdout
    except HostCommandStopped as error:
        raise DevelopmentError("cancelled" if str(error) == "cancelled" else "job_timeout") from None
    except (OSError, subprocess.SubprocessError, HostCommandError):
        raise DevelopmentError("git_unavailable") from None


def _check_store(root):
    """Bound the local-only clone; reject external object stores and reparse paths."""
    metadata = root / ".git"
    if not metadata.is_dir() or metadata.resolve() != metadata:
        raise DevelopmentError("ordinary_local_repository_required")
    if (metadata / "objects/info/alternates").exists() or (metadata / "commondir").exists():
        raise DevelopmentError("external_git_store_denied")
    size = count = 0
    for directory, directories, files in os.walk(metadata, followlinks=False):
        for name in [*directories, *files]:
            item = Path(directory) / name
            info = item.lstat()
            if (stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise DevelopmentError("linked_git_store_denied")
            size += info.st_size
            count += 1
            if size > 268_435_456 or count > 10000:
                raise DevelopmentError("repository_too_large")


def _snapshot(checkout, hooks, base, paths):
    records = _git(checkout, hooks, "ls-tree", "-r", "-l", "-z", base, "--", *paths)
    files, modes = {}, {}
    for record in records.split(b"\0"):
        if not record:
            continue
        header, name = record.split(b"\t", 1)
        mode, kind, object_id, size = header.split()
        path = name.decode("utf-8")
        if path not in paths or mode not in {b"100644", b"100755"} or kind != b"blob":
            raise DevelopmentError("unsupported_checkout_entry")
        if not 0 <= int(size) <= 65536:
            raise DevelopmentError("source_file_too_large")
        raw = _git(checkout, hooks, "cat-file", "blob", object_id.decode())
        if len(raw) != int(size):
            raise DevelopmentError("source_changed")
        files[path] = raw.decode("utf-8")
        modes[path] = mode.decode()
    if set(files) != set(paths):
        raise DevelopmentError("selected_source_missing")
    _payload(files, None, "stage")
    return files, modes


def _apply(files, edits, writes, redactor, *, tests_only=False):
    if not isinstance(edits, tuple) or len(edits) > 30 or len({edit.path for edit in edits if type(edit) is FileEdit}) != len(edits):
        raise DevelopmentError("invalid_edits")
    updated = dict(files)
    for edit in edits:
        if type(edit) is not FileEdit or edit.path not in writes:
            raise DevelopmentError("edit_outside_scope")
        old = updated.get(edit.path)
        expected = None if old is None else content_digest(old)
        if edit.expected_sha256 != expected:
            raise DevelopmentError("stale_edit")
        if edit.content is not None and not isinstance(edit.content, str):
            raise DevelopmentError("sensitive_or_invalid_edit")
        is_test = edit.path.startswith("tests/") or Path(edit.path).name.startswith("test_")
        if tests_only and not is_test:
            raise DevelopmentError("regression_must_only_add_tests")
        if is_test and (edit.content is None or (old is not None and not edit.content.startswith(old))):
            raise DevelopmentError("existing_tests_must_be_preserved")
        if edit.content is None:
            if old is None:
                raise DevelopmentError("missing_edit_target")
            del updated[edit.path]
        elif isinstance(edit.content, str) and redactor.clean(edit.content) == edit.content:
            updated[edit.path] = edit.content
        else:
            raise DevelopmentError("sensitive_or_invalid_edit")
    _payload(updated, None, "stage")
    return updated


class DevelopmentService:
    """Trusted local interface: exact repository/base/file policy, no shell tool."""
    def __init__(self, settings: Settings, worker: DockerWorker, *, redactor=None):
        self.settings = settings
        self.worker = worker
        self.redactor = SecretRedactor() if redactor is None else redactor

    def run(self, *, repository, base_sha, read_paths, write_paths, edits, regression_edits=(), cancel=None,
            job_id=None, observer=None):
        if not isinstance(repository, str) or repository not in self.settings.repositories:
            raise DevelopmentError("repository_outside_scope")
        if not isinstance(base_sha, str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", base_sha):
            raise DevelopmentError("exact_base_commit_required")
        if (not isinstance(read_paths, tuple) or not 1 <= len(read_paths) <= 90
                or any(not isinstance(path, str) for path in read_paths)
                or len(set(read_paths)) != len(read_paths) or not isinstance(write_paths, frozenset)
                or not 1 <= len(write_paths) <= 30):
            raise DevelopmentError("invalid_file_scope")
        try:
            _payload({path: "" for path in (*read_paths, *write_paths)}, None, "stage")
        except WorkerError:
            raise DevelopmentError("invalid_file_scope") from None
        if cancel is not None and cancel.is_set():
            raise DevelopmentError("cancelled_before_dispatch")
        started = time.monotonic()
        deadline_token = _git_deadline.set(started + self.settings.job_timeout_seconds)
        cancel_token = _git_cancel.set(cancel)
        observer_token = _git_observer.set(observer)
        root = self.settings.workspace
        job_id = uuid.uuid4().hex if job_id is None else job_id
        if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id):
            _git_deadline.reset(deadline_token)
            _git_cancel.reset(cancel_token)
            _git_observer.reset(observer_token)
            raise DevelopmentError("invalid_development_id")
        branch = "agent/local-" + job_id
        report = {"version": 1, "job_id": job_id, "mode": "isolated_local", "repository": repository,
                  "started_at": datetime.now(timezone.utc).isoformat(),
                  "base_sha": base_sha, "branch": branch, "status": "running", "reason": None,
                  "checks": [], "changed_files": [], "diff": "", "commit_sha": None, "tree_sha": None,
                  "publication": "not_published", "source_untouched": True, "checkout_cleaned": False,
                  "read_paths": list(read_paths), "write_paths": sorted(write_paths), "evidence": []}
        job_root = None
        try:
            if observer is not None:
                observer.checkpoint(report)
            _check_store(root)
            with (observer.checkout() if observer is not None else
                  tempfile.TemporaryDirectory(prefix="pda-development-" + job_id + "-")) as temporary:
                job_root = Path(temporary).resolve()
                if observer is None and not job_root.is_relative_to(Path(tempfile.gettempdir()).resolve()):
                    raise DevelopmentError("invalid_temporary_checkout")
                hooks, checkout = job_root / "empty-hooks", job_root / "checkout"
                hooks.mkdir()
                if Path(_git(root, hooks, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root:
                    raise DevelopmentError("workspace_must_be_repository_root")
                if _git(root, hooks, "cat-file", "-t", base_sha).strip() != b"commit":
                    raise DevelopmentError("base_is_not_commit")
                _git(job_root, hooks, "clone", "--local", "--no-hardlinks", "--no-checkout", "--no-tags",
                     "--template=" + str(hooks), "--", str(root), str(checkout))
                _git(checkout, hooks, "symbolic-ref", "HEAD", "refs/heads/" + branch)
                _git(checkout, hooks, "update-ref", "refs/heads/" + branch, base_sha)
                _git(checkout, hooks, "read-tree", base_sha)
                original, modes = _snapshot(checkout, hooks, base_sha, read_paths)
                writable_tree = _git(checkout, hooks, "ls-tree", "-r", "-z", base_sha, "--", *sorted(write_paths))
                existing_writes = {record.split(b"\t", 1)[1].decode("utf-8") for record in writable_tree.split(b"\0") if record}
                if not existing_writes <= set(read_paths):
                    raise DevelopmentError("existing_edit_targets_must_be_selected")
                if any(self.redactor.clean(text) != text for text in original.values()):
                    raise DevelopmentError("sensitive_source_denied")
                # Validate the entire patch sequence before executing any tests.
                regression = _apply(original, regression_edits, write_paths, self.redactor, tests_only=True)
                final = _apply(regression, edits, write_paths, self.redactor)
                if not any(path.startswith("tests/") and path.endswith(".py") for path in original):
                    raise DevelopmentError("tests_directory_required")
                phases = [("baseline", original)]
                if regression_edits:
                    phases.append(("regression", regression))
                phases.append(("final", final))
                minimum_test_count = 1
                for phase, files in phases:
                    if cancel is not None and cancel.is_set():
                        raise DevelopmentError("cancelled")
                    if time.monotonic() - started >= self.settings.job_timeout_seconds:
                        raise DevelopmentError("job_timeout")
                    if observer is not None:
                        observer.phase_started(phase, content_digest(_json(files)))
                    phase_worker = self.worker
                    if type(self.worker) is DockerWorker:
                        remaining = math.floor(started + self.settings.job_timeout_seconds - time.monotonic())
                        if remaining < 1:
                            raise DevelopmentError("job_timeout")
                        from dataclasses import replace
                        phase_worker = DockerWorker(self.worker.image_id, context=self.worker.context,
                            limits=replace(self.worker.limits, timeout_seconds=min(self.worker.limits.timeout_seconds, remaining)),
                            redactor=self.worker.redactor)
                    receipt = phase_worker.run_checks(files, cancel=cancel, **({"observer": observer}
                        if observer is not None and type(phase_worker) is DockerWorker else {}))
                    check = {key: value for key, value in asdict(receipt).items() if key != "files_json"}
                    check.update(phase=phase, command=list(CHECK_COMMAND),
                                 source_digest=content_digest(_json(files)))
                    counts = re.findall(r"(?m)^Ran ([0-9]+) tests? in ", receipt.stderr)
                    check["reported_test_count"] = int(counts[-1]) if counts else 0
                    check = self.redactor.clean(check)
                    check["id"] = content_digest(_json(check))
                    report["checks"].append(check)
                    report["evidence"].append({"id": check["id"], "kind": "local_check", "phase": phase})
                    if observer is not None:
                        observer.checkpoint(report)
                    if receipt.status not in {"completed", "failed"}:
                        raise DevelopmentError(phase + "_checks_failed")
                    if receipt.artifact_error or receipt.files != files:
                        raise DevelopmentError("check_workspace_changed_or_artifacts_rejected")
                    if check["reported_test_count"] < minimum_test_count:
                        raise DevelopmentError("missing_or_reduced_test_coverage")
                    minimum_test_count = check["reported_test_count"]
                    if phase == "regression":
                        if receipt.status != "failed" or receipt.exit_code != 1:
                            raise DevelopmentError("regression_not_observed")
                    elif receipt.status != "completed" or receipt.exit_code != 0:
                        raise DevelopmentError(phase + "_checks_failed")
                # Stage only the validated in-memory patch, never execute Git
                # hooks/filters or write an untrusted archive onto the host.
                changed = [path for path in sorted(set(original) | set(final)) if original.get(path) != final.get(path)]
                if not changed or any(path not in write_paths for path in changed):
                    raise DevelopmentError("empty_or_outside_scope_patch")
                for path in changed:
                    content = final.get(path)
                    mode = modes.get(path, "100644")
                    if content is None:
                        index_record = f"0 {'0' * len(base_sha)}\t{path}\n"
                    else:
                        target = checkout / path
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(content.encode("utf-8"))
                        object_id = _git(checkout, hooks, "hash-object", "-w", "--no-filters", "--stdin",
                                         data=content.encode("utf-8")).decode().strip()
                        index_record = f"{mode} {object_id}\t{path}\n"
                    _git(checkout, hooks, "update-index", "--index-info", data=index_record.encode())
                    report["changed_files"].append({"path": path, "change": "deleted" if content is None else
                        "added" if path not in original else "modified", "before_sha256": None if path not in original else content_digest(original[path]),
                        "after_sha256": None if content is None else content_digest(content), "content": content})
                staged = _git(checkout, hooks, "diff", "--cached", "--name-only", "-z", base_sha).decode().split("\0")
                if set(filter(None, staged)) != set(changed):
                    raise DevelopmentError("index_outside_scope")
                report["diff"] = _git(checkout, hooks, "diff", "--cached", "--no-ext-diff", "--no-textconv",
                                      "--no-renames", base_sha, "--").decode("utf-8")
                if len(report["diff"].encode()) > 262144:
                    raise DevelopmentError("diff_too_large")
                if observer is not None:
                    observer.checkpoint(report)
                report["tree_sha"] = _git(checkout, hooks, "write-tree").decode().strip()
                report["commit_sha"] = _git(checkout, hooks, "commit-tree", report["tree_sha"], "-p", base_sha,
                                            "-m", "Local development job " + job_id).decode().strip()
                _git(checkout, hooks, "update-ref", "refs/heads/" + branch, report["commit_sha"], base_sha)
                report["patch_digest"] = content_digest(report["diff"])
                report["evidence"].append({"id": report["patch_digest"], "kind": "local_patch",
                                           "paths": changed, "check_ids": [check["id"] for check in report["checks"]]})
                report["status"] = "completed"
                if observer is not None:
                    observer.checkpoint(report)
        except (DevelopmentError, WorkerError) as error:
            failed_check = str(error).endswith("_checks_failed") or str(error) == "regression_not_observed"
            report.update(status="cancelled" if str(error) == "cancelled" else
                          "failed" if failed_check or isinstance(error, WorkerError) else "blocked", reason=str(error))
        except (OSError, UnicodeError, ValueError, TypeError):
            report.update(status="failed", reason="development_operation_failed")
        finally:
            _git_deadline.reset(deadline_token)
            _git_cancel.reset(cancel_token)
            _git_observer.reset(observer_token)
        # TemporaryDirectory has exited: the host checkout and its local branch
        # are disposed. Only review artifacts and identity records are retained.
        report["checkout_cleaned"] = job_root is None or not job_root.exists()
        if not report["checkout_cleaned"]:
            report.update(status="failed", reason="checkout_cleanup_unconfirmed")
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        return DevelopmentResult(_json(self.redactor.clean(report)))
