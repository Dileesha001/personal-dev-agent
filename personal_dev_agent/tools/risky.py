"""Approval-gated risky tools and shell command allow/deny-list policy."""
import os
from pathlib import Path
import re
import stat
import subprocess

from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.tools.files import resolve_workspace_path
from personal_dev_agent.tools.registry import ToolContext, ToolPolicyError, ToolRegistry, ToolSpec

_SAFE_ENV_KEYS = ("SYSTEMROOT", "PATH", "PATHEXT", "TEMP", "TMP", "COMSPEC", "USERPROFILE", "HOME", "LANG", "TERM")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_.-]{0,79}$", re.ASCII)
_REMOTE_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$", re.ASCII)


class ShellPolicy:
    """Allow-list and deny-list policy for non-shell argv commands with output redaction."""

    ALLOWLIST = frozenset({
        "git", "python", "python3", "pytest", "uv", "echo", "rg", "findstr",
        "where", "whoami", "hostname", "dir", "ls",
    })
    DENYLIST = frozenset({
        "rm", "rmdir", "del", "erase", "format", "diskpart", "shutdown", "reboot",
        "restart-computer", "stop-computer", "reg", "regedit", "net", "netsh", "sc",
        "icacls", "takeown", "cacls", "chmod", "chown", "curl", "wget",
        "invoke-webrequest", "iwr", "irm", "powershell", "pwsh", "cmd", "bash", "sh",
        "zsh", "wmic", "mshta", "rundll32", "certutil", "bitsadmin", "ssh", "scp",
        "ftp", "nc", "ncat", "pythonw",
    })
    DENIED_META = ("&&", "||", ";", "|", ">", "<", "`", "$(", "\n", "\r", "\x00")
    _PYTHON_BLOCKED_MODULES = frozenset({
        "pip", "http.server", "webbrowser", "venv", "ensurepip", "shutil", "smtplib",
    })
    _GIT_BLOCKED_FLAGS = ("-c", "--exec-path", "--upload-pack", "--git-dir", "--work-tree")
    _GIT_BLOCKED_SUBCOMMANDS = frozenset({
        "push", "commit", "clean", "reset", "checkout", "rebase", "merge",
        "cherry-pick", "filter-branch", "gc", "config", "credential", "clone",
        "submodule", "archive", "bundle", "init", "remote",
    })
    _UV_BLOCKED_SUBCOMMANDS = frozenset({
        "run", "tool", "publish", "self", "sync", "add", "remove", "init", "venv",
    })

    @classmethod
    def validate(cls, command: list[str]) -> list[str]:
        if not isinstance(command, list) or not 1 <= len(command) <= 20:
            raise ToolPolicyError("invalid_command")
        for arg in command:
            if not isinstance(arg, str) or not arg or len(arg) > 300:
                raise ToolPolicyError("invalid_command_argument")
            if any(meta in arg for meta in cls.DENIED_META):
                raise ToolPolicyError("denied_shell_metacharacter")
        exe_raw = command[0]
        if "/" in exe_raw or "\\" in exe_raw or ":" in exe_raw:
            raise ToolPolicyError("executable_path_not_allowed")
        base = Path(exe_raw).name.lower()
        for suffix in (".exe", ".cmd", ".bat"):
            if base.endswith(suffix):
                base = base[:-len(suffix)]
                break
        if base in cls.DENYLIST:
            raise ToolPolicyError("command_denied")
        if base not in cls.ALLOWLIST:
            raise ToolPolicyError("command_not_allowlisted")

        args = command[1:]
        if base in {"python", "python3"}:
            for index, arg in enumerate(args):
                if arg in {"-c", "-e", "--command", "-i"} or arg.startswith(("-c", "-e")):
                    raise ToolPolicyError("python_inline_code_denied")
                if arg == "-m" and index + 1 < len(args):
                    if args[index + 1].lower() in cls._PYTHON_BLOCKED_MODULES:
                        raise ToolPolicyError("python_module_denied")
                elif arg.startswith("-m") and len(arg) > 2:
                    if arg[2:].lower() in cls._PYTHON_BLOCKED_MODULES:
                        raise ToolPolicyError("python_module_denied")
        elif base == "git":
            subcommand = None
            for arg in args:
                if any(arg == flag or arg.startswith(flag + "=") for flag in cls._GIT_BLOCKED_FLAGS):
                    raise ToolPolicyError("git_flag_denied")
                if subcommand is None and not arg.startswith("-"):
                    subcommand = arg.lower()
            if subcommand in cls._GIT_BLOCKED_SUBCOMMANDS:
                raise ToolPolicyError("git_subcommand_denied")
        elif base == "uv":
            subcommand = next((arg.lower() for arg in args if not arg.startswith("-")), None)
            if subcommand in cls._UV_BLOCKED_SUBCOMMANDS:
                raise ToolPolicyError("uv_subcommand_denied")
        return list(command)

    @staticmethod
    def sanitized_env() -> dict[str, str]:
        return {key: os.environ[key] for key in _SAFE_ENV_KEYS if key in os.environ}

    @staticmethod
    def redact_output(text: str, redactor: SecretRedactor, *, max_bytes: int = 8192) -> str:
        cleaned = redactor.clean(text or "")
        encoded = cleaned.encode("utf-8")
        if len(encoded) <= max_bytes:
            return cleaned
        suffix = "\n[output truncated]"
        limit = max(0, max_bytes - len(suffix.encode("utf-8")))
        return encoded[:limit].decode("utf-8", errors="ignore") + suffix


def _validate_write_file(args: dict, context: ToolContext) -> dict:
    resolve_workspace_path(context, args["path"], allow_root=False, must_exist=False)
    return args


def _write_file(args: dict, context: ToolContext) -> dict:
    rel = args["path"]
    content = args["content"]
    overwrite = args.get("overwrite", False)
    target = resolve_workspace_path(context, rel, allow_root=False, must_exist=False)
    if target.exists():
        meta = target.lstat()
        if stat.S_ISDIR(meta.st_mode):
            raise ToolPolicyError("target_is_directory")
        if not overwrite:
            raise ToolPolicyError("file_already_exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Re-verify ancestors after creating any parent directories.
    target = resolve_workspace_path(context, rel, allow_root=False, must_exist=False)
    target.write_text(content, encoding="utf-8")
    size = len(content.encode("utf-8"))
    return {
        "ok": True,
        "path": rel,
        "bytes_written": size,
        "evidence": f"LOCAL: wrote {size} bytes to {rel}",
    }


def _validate_delete_file(args: dict, context: ToolContext) -> dict:
    target = resolve_workspace_path(context, args["path"], allow_root=False, must_exist=True)
    meta = target.lstat()
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
        raise ToolPolicyError("unsupported_delete_target")
    return args


def _delete_file(args: dict, context: ToolContext) -> dict:
    rel = args["path"]
    target = resolve_workspace_path(context, rel, allow_root=False, must_exist=True)
    meta = target.lstat()
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
        raise ToolPolicyError("unsupported_delete_target")
    target.unlink()
    return {
        "ok": True,
        "path": rel,
        "evidence": f"LOCAL: deleted file {rel}",
    }


def _validate_run_shell(args: dict, _context: ToolContext) -> dict:
    ShellPolicy.validate(args["command"])
    return args


def _run_shell(args: dict, context: ToolContext) -> dict:
    command = ShellPolicy.validate(args["command"])
    timeout = args.get("timeout_seconds", 10)
    try:
        completed = subprocess.run(
            command,
            shell=False,
            cwd=context.workspace,
            env=ShellPolicy.sanitized_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "evidence": f"LOCAL: command timed out after {timeout}s"}
    except OSError:
        return {"ok": False, "evidence": "LOCAL: command failed to start"}
    stdout = ShellPolicy.redact_output(completed.stdout, context.redactor)
    stderr = ShellPolicy.redact_output(completed.stderr, context.redactor)
    combined = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part) or "(no output)"
    return {
        "ok": completed.returncode == 0,
        "returncode": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "evidence": f"LOCAL: command exit={completed.returncode}\n{combined}",
    }


def _validate_git_commit(args: dict, context: ToolContext) -> dict:
    message = args["message"]
    if not message.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in message):
        raise ToolPolicyError("invalid_commit_message")
    for rel in args["paths"]:
        resolve_workspace_path(context, rel, allow_root=False, must_exist=False)
    return args


def _git_commit(args: dict, context: ToolContext) -> dict:
    _validate_git_commit(args, context)
    env = ShellPolicy.sanitized_env()
    paths = args["paths"]
    add_res = subprocess.run(
        ["git", "add", "--", *paths],
        shell=False,
        cwd=context.workspace,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if add_res.returncode != 0:
        err = ShellPolicy.redact_output(add_res.stderr or add_res.stdout, context.redactor)
        return {"ok": False, "evidence": f"LOCAL: git add failed\n{err}"}
    commit_res = subprocess.run(
        ["git", "commit", "-m", args["message"].strip()],
        shell=False,
        cwd=context.workspace,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    output = ShellPolicy.redact_output(
        "\n".join(part for part in (commit_res.stdout, commit_res.stderr) if part),
        context.redactor,
    )
    return {
        "ok": commit_res.returncode == 0,
        "returncode": commit_res.returncode,
        "evidence": f"LOCAL: git commit exit={commit_res.returncode}\n{output}",
    }


def _validate_git_push(args: dict, _context: ToolContext) -> dict:
    branch = args["branch"]
    remote = args.get("remote", "origin")
    if (not _BRANCH_RE.fullmatch(branch) or ".." in branch
            or branch.startswith(("-", "+")) or branch.lower() in {"main", "master"}):
        raise ToolPolicyError("invalid_push_branch")
    if not _REMOTE_RE.fullmatch(remote):
        raise ToolPolicyError("invalid_push_remote")
    return args


def _git_push(args: dict, context: ToolContext) -> dict:
    _validate_git_push(args, context)
    remote = args.get("remote", "origin")
    branch = args["branch"]
    push_res = subprocess.run(
        ["git", "push", "--", remote, branch],
        shell=False,
        cwd=context.workspace,
        env=ShellPolicy.sanitized_env(),
        capture_output=True,
        text=True,
        timeout=15,
    )
    output = ShellPolicy.redact_output(
        "\n".join(part for part in (push_res.stdout, push_res.stderr) if part),
        context.redactor,
    )
    return {
        "ok": push_res.returncode == 0,
        "returncode": push_res.returncode,
        "evidence": f"LOCAL: git push {remote} {branch} exit={push_res.returncode}\n{output}",
    }


def register_risky_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="write_file",
        description="Write or overwrite a bounded UTF-8 file in the workspace (approval required).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
                "content": {"type": "string", "minLength": 0, "maxLength": 65536},
                "overwrite": {"type": "boolean"},
            },
            "required": ["path", "content"],
            "additionalProperties": False,
        },
        risk="risky",
        approval_mode="approve_exact",
        timeout=10.0,
        handler=_write_file,
        validator=_validate_write_file,
    ))
    registry.register(ToolSpec(
        name="delete_file",
        description="Delete a regular non-sensitive file in the workspace (approval required).",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        risk="risky",
        approval_mode="approve_exact",
        timeout=10.0,
        handler=_delete_file,
        validator=_validate_delete_file,
    ))
    registry.register(ToolSpec(
        name="run_shell",
        description="Run one allow-listed command without a shell (approval required).",
        parameters={
            "type": "object",
            "properties": {
                "command": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1, "maxLength": 300},
                    "minItems": 1,
                    "maxItems": 20,
                },
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 30},
            },
            "required": ["command"],
            "additionalProperties": False,
        },
        risk="risky",
        approval_mode="approve_exact",
        timeout=15.0,
        handler=_run_shell,
        validator=_validate_run_shell,
    ))
    registry.register(ToolSpec(
        name="git_commit",
        description="Stage workspace paths and create a git commit (approval required).",
        parameters={
            "type": "object",
            "properties": {
                "message": {"type": "string", "minLength": 1, "maxLength": 200},
                "paths": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1, "maxLength": 500},
                    "minItems": 1,
                    "maxItems": 20,
                },
            },
            "required": ["message", "paths"],
            "additionalProperties": False,
        },
        risk="risky",
        approval_mode="approve_exact",
        timeout=15.0,
        handler=_git_commit,
        validator=_validate_git_commit,
    ))
    registry.register(ToolSpec(
        name="git_push",
        description="Push a non-default branch to a git remote (approval required).",
        parameters={
            "type": "object",
            "properties": {
                "branch": {"type": "string", "minLength": 1, "maxLength": 80},
                "remote": {"type": "string", "minLength": 1, "maxLength": 40},
            },
            "required": ["branch"],
            "additionalProperties": False,
        },
        risk="risky",
        approval_mode="approve_exact",
        timeout=15.0,
        handler=_git_push,
        validator=_validate_git_push,
    ))
