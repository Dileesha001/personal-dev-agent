"""Instant, read-only, zero-cost local desktop command handlers."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

from personal_dev_agent.config import Settings


_WAKE_RE = re.compile(
    r"^(?:hey\s+|ok\s+|okay\s+)?jarvis[,:\s]+(.+)$",
    re.IGNORECASE,
)

_BRIEFING_COMMANDS = {
    "run morning briefing",
    "morning briefing",
    "daily briefing",
    "briefing",
    "give me my morning briefing",
    "give me a morning briefing",
}

_STATUS_COMMANDS = {
    "check system status",
    "system status",
    "what is my system status",
    "whats my system status",
    "pc status",
    "cpu status",
    "memory status",
    "ram status",
    "check status",
}

_TIME_COMMANDS = {
    "what time is it",
    "whats the time",
    "what is the time",
    "current time",
    "time now",
    "what date is it",
    "whats the date",
    "what is the date",
    "what day is it",
    "current date",
}

_DIFF_COMMANDS = {
    "summarise the diff",
    "summarize the diff",
    "git diff",
    "git status",
    "workspace diff",
}

_REPO_COMMANDS = {
    "inspect repository",
    "inspect repo",
    "workspace status",
    "check workspace",
}


def _normalize_command(message: str, assistant_name: str = "JARVIS") -> str:
    text = (message or "").strip()
    cleaned_name = (assistant_name or "JARVIS").strip()
    if cleaned_name and cleaned_name.lower() != "jarvis":
        custom_wake = re.compile(
            rf"^(?:hey\s+|ok\s+|okay\s+)?(?:{re.escape(cleaned_name)}|jarvis)[,:\s]+(.+)$",
            re.IGNORECASE,
        )
        match = custom_wake.fullmatch(text)
    else:
        match = _WAKE_RE.fullmatch(text)
    if match:
        text = match.group(1).strip()
    text = text.rstrip(".!?").strip()
    text = re.sub(r"\s+", " ", text).lower()
    return text


def _run_morning_briefing(settings: Settings) -> str:
    from personal_dev_agent.proactive import build_morning_briefing, create_proactive_runtime

    runtime = create_proactive_runtime(settings, weather_fn=lambda _loc: None)
    briefing = build_morning_briefing(
        workspace=settings.workspace,
        notes_store=runtime.notes_store,
        proactive_store=runtime.store,
        location=settings.jarvis_briefing_location,
        weather_fn=lambda _loc: None,
        assistant_name=settings.jarvis_assistant_name,
        user_title=settings.jarvis_user_title,
    )
    return str(briefing.get("summary_text") or "").strip()


def _format_uptime(seconds: int | None) -> str:
    if seconds is None or seconds < 0:
        return "unknown"
    hours, rem = divmod(int(seconds), 3600)
    minutes, _sec = divmod(rem, 60)
    if hours >= 24:
        days, rem_hours = divmod(hours, 24)
        return f"{days}d {rem_hours}h {minutes}m"
    return f"{hours}h {minutes}m"


def _run_system_status(settings: Settings) -> str:
    from personal_dev_agent.tools import ToolContext, build_default_registry

    registry = build_default_registry()
    ctx = ToolContext(workspace=settings.workspace, state_path=settings.state_path)

    def safe_call(name: str, args: dict | None = None) -> dict:
        tool = registry.get(name)
        if tool is None:
            return {"ok": False}
        try:
            res = tool.handler(args or {}, ctx)
            return res if isinstance(res, dict) else {"ok": False}
        except Exception:
            return {"ok": False}

    t_res = safe_call("get_time")
    sys_res = safe_call("get_system_status")
    disk_res = safe_call("get_disk_usage", {"path": "."})
    bat_res = safe_call("get_battery")

    title = (settings.jarvis_user_title or "").strip()
    salutation = f"System status report, {title}:" if title else "System status report:"
    lines = [salutation]

    if t_res.get("ok"):
        lines.append(f"- Local Time: {t_res.get('weekday', '')} {t_res.get('local_iso', '')} ({t_res.get('timezone', '')})")
    if sys_res.get("ok"):
        cpu_pct = sys_res.get("cpu_percent")
        cpu_str = f"{cpu_pct}% across {sys_res.get('cpu_count', '?')} cores" if cpu_pct is not None else f"{sys_res.get('cpu_count', '?')} cores"
        lines.append(f"- OS & CPU: {sys_res.get('os', 'unknown')} · CPU {cpu_str}")
        if sys_res.get("ram_total_mb"):
            lines.append(
                f"- Memory: {sys_res.get('ram_used_mb')}/{sys_res.get('ram_total_mb')} MB used "
                f"({sys_res.get('ram_percent', '?')}%, {sys_res.get('ram_available_mb')} MB free)"
            )
        if sys_res.get("uptime_seconds") is not None:
            lines.append(f"- Uptime: {_format_uptime(sys_res.get('uptime_seconds'))}")
    if disk_res.get("ok"):
        pct = disk_res.get("percent_used")
        pct_str = f"{pct}% used" if pct is not None else "unknown"
        lines.append(
            f"- Workspace Disk: {disk_res.get('free_gb', '?')} GB free of {disk_res.get('total_gb', '?')} GB "
            f"({pct_str})"
        )
    if bat_res.get("ok") and bat_res.get("supported") and bat_res.get("status") != "no_battery":
        pct = bat_res.get("percent")
        pct_text = f"{pct}%" if pct is not None else "AC"
        lines.append(
            f"- Battery: {pct_text} ({bat_res.get('status', 'unknown')})"
        )
    lines.append(f"- Model Mode: {settings.model_provider} ({settings.model_name}) · Cost: INR 0 / $0")
    return "\n".join(lines)


def _run_time_query(settings: Settings) -> str:
    from personal_dev_agent.tools import ToolContext, build_default_registry

    registry = build_default_registry()
    ctx = ToolContext(workspace=settings.workspace, state_path=settings.state_path)
    tool = registry.get("get_time")
    if tool is None:
        return ""
    res = tool.handler({}, ctx)
    title = (settings.jarvis_user_title or "").strip()
    prefix = f"The current local time is " if not title else f"{title}, the current local time is "
    return f"{prefix}{res.get('local_iso', '')} ({res.get('weekday', '')}, {res.get('timezone', '')})."


def _run_git_inspect(settings: Settings, *, show_diff: bool) -> str:
    workspace = Path(settings.workspace)
    title = (settings.jarvis_user_title or "").strip()
    addr = f", {title}" if title else ""
    repos = ", ".join(sorted(settings.repositories)) if settings.repositories else "none configured"

    def git_out(args: list[str]) -> tuple[int, str]:
        kwargs: dict = {
            "cwd": str(workspace),
            "capture_output": True,
            "text": True,
            "timeout": 5,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(["git", *args], **kwargs)
            return proc.returncode, (proc.stdout or "").strip()
        except (OSError, subprocess.TimeoutExpired):
            return 1, ""

    rc, inside = git_out(["rev-parse", "--is-inside-work-tree"])
    if rc != 0 or inside.lower() != "true":
        return (
            f"Workspace inspection{addr}:\n"
            f"- Workspace directory: {workspace}\n"
            f"- Configured repositories: {repos}\n"
            f"- Git status: not inside a Git working tree."
        )

    _rc_b, branch = git_out(["rev-parse", "--abbrev-ref", "HEAD"])
    _rc_s, status_out = git_out(["status", "--short"])
    lines = [
        f"Workspace inspection{addr}:",
        f"- Workspace: {workspace} (branch: {branch or 'unknown'})",
        f"- Configured repositories: {repos}",
    ]
    if show_diff:
        _rc_d, diff_stat = git_out(["diff", "--stat"])
        lines.append(f"- Unstaged diff summary:\n{diff_stat or 'Clean working tree (no unstaged diff).'}")
    else:
        changed = [ln for ln in status_out.splitlines() if ln.strip()]
        if changed:
            preview = "\n".join(changed[:15])
            extra = f"\n… and {len(changed) - 15} more" if len(changed) > 15 else ""
            lines.append(f"- Modified/untracked files ({len(changed)}):\n{preview}{extra}")
        else:
            lines.append("- Working tree is clean.")
    return "\n".join(lines)


def handle_local_command(message: str, settings: Settings) -> str | None:
    """Handle common read-only desktop status queries deterministically in-process."""
    if not isinstance(message, str) or not message.strip():
        return None
    normalized = _normalize_command(message, getattr(settings, "jarvis_assistant_name", "JARVIS"))
    try:
        if normalized in _BRIEFING_COMMANDS:
            text = _run_morning_briefing(settings)
            return text or None
        if normalized in _STATUS_COMMANDS:
            return _run_system_status(settings)
        if normalized in _TIME_COMMANDS:
            text = _run_time_query(settings)
            return text or None
        if normalized in _DIFF_COMMANDS:
            return _run_git_inspect(settings, show_diff=True)
        if normalized in _REPO_COMMANDS:
            return _run_git_inspect(settings, show_diff=False)
    except Exception:
        return None
    return None


__all__ = ["handle_local_command"]
