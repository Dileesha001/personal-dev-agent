"""Morning briefing builder combining weather, local todos, and upcoming reminders."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from personal_dev_agent.proactive.scheduler import ProactiveScheduler, compute_next_run
from personal_dev_agent.proactive.store import ProactiveStore
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.tools.notes import NotesTodoStore
from personal_dev_agent.tools.registry import ToolContext
from personal_dev_agent.tools.web import _get_weather


def build_morning_briefing(
    *,
    workspace: Path,
    notes_store: NotesTodoStore | None = None,
    proactive_store: ProactiveStore | None = None,
    location: str = "",
    weather_fn=None,
    now: datetime | None = None,
    assistant_name: str = "JARVIS",
    user_title: str = "Sir",
    redactor: SecretRedactor | None = None,
) -> dict:
    """Assemble a concise morning briefing from local notes, reminders, and optional weather."""
    current = datetime.now().astimezone() if now is None else (now if now.tzinfo else now.astimezone())
    cleaner = SecretRedactor() if redactor is None else redactor
    clean_name = (assistant_name or "JARVIS").strip() or "JARVIS"
    clean_title = (user_title or "").strip()

    weather_info = None
    weather_status = "skipped"
    clean_loc = location.strip() if isinstance(location, str) else ""
    if clean_loc:
        try:
            if weather_fn is not None:
                res = weather_fn(clean_loc)
            else:
                res = _get_weather({"location": clean_loc}, ToolContext(workspace=workspace, redactor=cleaner))
            if isinstance(res, dict) and res.get("ok"):
                weather_info = res
                weather_status = "ok"
            else:
                weather_status = "unavailable"
        except Exception:
            weather_status = "unavailable"

    active_notes = notes_store
    if active_notes is None:
        notes_path = (Path(workspace) / "data" / "jarvis_notes.sqlite3").resolve()
        if notes_path.exists():
            active_notes = NotesTodoStore(notes_path, workspace=workspace, redactor=cleaner)

    todos: list[dict] = []
    if active_notes is not None:
        todos = active_notes.list_todos(include_done=False, limit=15)

    upcoming_reminders: list[dict] = []
    if proactive_store is not None:
        horizon_utc = (current.astimezone(timezone.utc) + timedelta(hours=24)).isoformat(timespec="seconds")
        for job in proactive_store.list_jobs(include_disabled=False):
            if job["kind"] in {"reminder", "timer"} and job["next_run_at"] <= horizon_utc:
                upcoming_reminders.append(job)

    greeting = f"Good morning, {clean_title}." if clean_title else "Good morning."
    lines = [
        f"{clean_name} Morning Briefing ({current.strftime('%A, %Y-%m-%d %H:%M %Z')})",
        greeting,
    ]
    if weather_status == "ok" and weather_info is not None:
        ev = str(weather_info.get("evidence", "")).removeprefix("LOCAL: ").strip()
        first_line = ev.splitlines()[0] if ev else f"Weather for {clean_loc}: available"
        lines.append(f"- Weather: {first_line}")
    elif clean_loc:
        lines.append(f"- Weather ({clean_loc}): unavailable offline")

    if todos:
        lines.append(f"- Open tasks ({len(todos)}):")
        for todo in todos[:5]:
            due_part = f" (due {todo['due']})" if todo.get("due") else ""
            lines.append(f"  * #{todo['id']} {todo['title']}{due_part}")
    else:
        lines.append("- Open tasks: none")

    if upcoming_reminders:
        lines.append(f"- Reminders due in next 24h ({len(upcoming_reminders)}):")
        for rem in upcoming_reminders[:5]:
            lines.append(f"  * {rem['name']} at {rem['next_run_at']}")
    else:
        lines.append("- Reminders due in next 24h: none")

    summary_text = cleaner.clean("\n".join(lines))
    return {
        "ok": True,
        "generated_at": current.isoformat(timespec="seconds"),
        "weather_status": weather_status,
        "weather": weather_info,
        "todos": todos,
        "reminders": upcoming_reminders,
        "summary_text": summary_text,
    }


def schedule_morning_briefing(
    scheduler: ProactiveScheduler,
    *,
    daily_time: str = "08:00",
    location: str = "",
    now: datetime | None = None,
) -> dict:
    """Create a recurring daily morning briefing job in the scheduler store."""
    current = datetime.now().astimezone() if now is None else (now if now.tzinfo else now.astimezone())
    first_run = compute_next_run("daily", now=current, daily_time=daily_time)
    return scheduler.store.add_job(
        "Morning Briefing",
        "briefing",
        "daily",
        first_run.astimezone(timezone.utc),
        daily_time=daily_time,
        payload={"location": location.strip()[:100]},
        now=current,
    )
