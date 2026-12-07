"""Proactive local scheduler, reminders, toasts, morning briefing, alerts, and GitHub digest."""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from personal_dev_agent.config import Settings
from personal_dev_agent.proactive.briefing import build_morning_briefing, schedule_morning_briefing
from personal_dev_agent.proactive.github_digest import fetch_github_digest
from personal_dev_agent.proactive.monitor import AlertThresholds, SystemMonitor
from personal_dev_agent.proactive.notifications import (
    NotificationDispatcher, build_toast_xml, is_in_quiet_hours, parse_quiet_hours_range,
    send_windows_toast,
)
from personal_dev_agent.proactive.scheduler import ProactiveScheduler, compute_next_run
from personal_dev_agent.proactive.store import ProactivePolicyError, ProactiveStore, normalize_utc_iso
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.tools.notes import NotesTodoStore


@dataclass
class ProactiveRuntime:
    store: ProactiveStore
    dispatcher: NotificationDispatcher
    monitor: SystemMonitor
    scheduler: ProactiveScheduler
    notes_store: NotesTodoStore
    settings: Settings


def create_proactive_runtime(
    settings: Settings,
    *,
    workspace: Path | None = None,
    db_path: Path | None = None,
    toast_fn=None,
    weather_fn=None,
    battery_fn=None,
    disk_fn=None,
    status_fn=None,
    github_http_get_fn=None,
    clock=None,
    redactor: SecretRedactor | None = None,
) -> ProactiveRuntime:
    """Create a wired ProactiveStore, dispatcher, SystemMonitor, and scheduler."""
    resolved_workspace = Path(settings.workspace if workspace is None else workspace).resolve()
    cleaner = SecretRedactor() if redactor is None else redactor
    storage_root = settings.data_dir if (workspace is None and settings.data_dir is not None) else None
    if storage_root is not None:
        resolved_db = (storage_root / "jarvis_proactive.sqlite3") if db_path is None else db_path
        notes_db = storage_root / "jarvis_notes.sqlite3"
    else:
        resolved_db = (resolved_workspace / "data" / "jarvis_proactive.sqlite3") if db_path is None else db_path
        notes_db = resolved_workspace / "data" / "jarvis_notes.sqlite3"
    store = ProactiveStore(resolved_db, workspace=resolved_workspace, redactor=cleaner, data_dir=storage_root)
    notes_store = NotesTodoStore(notes_db, workspace=resolved_workspace, redactor=cleaner, data_dir=storage_root)

    if settings.jarvis_quiet_hours:
        q_start, q_end = parse_quiet_hours_range(settings.jarvis_quiet_hours)
        store.update_notification_settings(
            quiet_hours_enabled=True,
            quiet_start=q_start,
            quiet_end=q_end,
        )

    dispatcher = NotificationDispatcher(store, toast_fn=toast_fn, clock=clock)
    monitor = SystemMonitor(
        workspace=resolved_workspace,
        battery_fn=battery_fn,
        disk_fn=disk_fn,
        status_fn=status_fn,
        clock=clock,
    )
    scheduler = ProactiveScheduler(store, dispatcher, clock=clock)

    def _briefing_handler(job: dict, now: datetime) -> dict:
        payload = job.get("payload") or {}
        loc = str(payload.get("location") or settings.jarvis_briefing_location or "")
        result = build_morning_briefing(
            workspace=resolved_workspace,
            notes_store=notes_store,
            proactive_store=store,
            location=loc,
            weather_fn=weather_fn,
            now=now,
            assistant_name=settings.jarvis_assistant_name,
            user_title=settings.jarvis_user_title,
            redactor=cleaner,
        )
        dispatcher.notify(
            "Morning Briefing",
            result["summary_text"],
            category="briefing",
            priority="normal",
            now=now,
        )
        return {"status": "ok", "summary": "Delivered morning briefing", "briefing": result}

    def _monitor_handler(_job: dict, now: datetime) -> dict:
        report = monitor.check(dispatcher, now=now)
        return {
            "status": "ok",
            "summary": f"System check: {len(report['alerts'])} alert(s)",
            "report": report,
        }

    def _github_handler(job: dict, now: datetime) -> dict:
        payload = job.get("payload") or {}
        repos = payload.get("repositories") or sorted(settings.repositories)
        digest = fetch_github_digest(
            repositories=repos,
            http_get_fn=github_http_get_fn,
            redactor=cleaner,
        )
        if digest["ok"] and digest["total_items"] > 0:
            dispatcher.notify(
                "GitHub Digest",
                digest["summary_text"],
                category="github_digest",
                priority="normal",
                now=now,
            )
        return {"status": "ok" if digest["ok"] else "skipped", "summary": digest["code"], "digest": digest}

    scheduler.register_handler("briefing", _briefing_handler)
    scheduler.register_handler("system_monitor", _monitor_handler)
    scheduler.register_handler("github_digest", _github_handler)
    return ProactiveRuntime(
        store=store,
        dispatcher=dispatcher,
        monitor=monitor,
        scheduler=scheduler,
        notes_store=notes_store,
        settings=settings,
    )


__all__ = [
    "AlertThresholds",
    "NotificationDispatcher",
    "ProactivePolicyError",
    "ProactiveRuntime",
    "ProactiveScheduler",
    "ProactiveStore",
    "SystemMonitor",
    "build_morning_briefing",
    "build_toast_xml",
    "compute_next_run",
    "create_proactive_runtime",
    "fetch_github_digest",
    "is_in_quiet_hours",
    "normalize_utc_iso",
    "parse_quiet_hours_range",
    "schedule_morning_briefing",
    "send_windows_toast",
]
