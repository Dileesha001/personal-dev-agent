"""Local proactive scheduler, reminders, and timers backed by SQLite."""
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import threading

from personal_dev_agent.proactive.notifications import NotificationDispatcher
from personal_dev_agent.proactive.store import (
    ProactivePolicyError, ProactiveStore, normalize_utc_iso, parse_hhmm,
)


def _aware(dt: datetime | None = None) -> datetime:
    current = datetime.now().astimezone() if dt is None else dt
    if current.tzinfo is None:
        return current.astimezone()
    return current


def compute_next_run(
    schedule_type: str,
    *,
    now: datetime,
    interval_seconds: int | None = None,
    daily_time: str | None = None,
) -> datetime | None:
    """Compute next scheduled execution datetime or None for one-shot jobs."""
    current = _aware(now)
    if schedule_type == "once":
        return None
    if schedule_type == "interval":
        if type(interval_seconds) is not int or not 1 <= interval_seconds <= 86_400:
            raise ProactivePolicyError("interval_seconds must be an integer between 1 and 86400")
        return current + timedelta(seconds=interval_seconds)
    if schedule_type == "daily":
        hour, minute = parse_hhmm(daily_time or "")
        candidate = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= current:
            candidate = candidate + timedelta(days=1)
        return candidate
    raise ProactivePolicyError(f"Unsupported schedule_type: {schedule_type}")


class ProactiveScheduler:
    """Background daemon and deterministic tick runner for proactive jobs."""

    def __init__(
        self,
        store: ProactiveStore,
        dispatcher: NotificationDispatcher,
        *,
        handlers: dict[str, Callable[[dict, datetime], dict]] | None = None,
        poll_interval: float = 1.0,
        clock: Callable[[], datetime] | None = None,
    ):
        if type(poll_interval) not in (int, float) or not 0.05 <= float(poll_interval) <= 60.0:
            raise ProactivePolicyError("poll_interval must be between 0.05 and 60.0 seconds")
        self.store = store
        self.dispatcher = dispatcher
        self.poll_interval = float(poll_interval)
        self._clock = (lambda: datetime.now().astimezone()) if clock is None else clock
        self._lock = threading.Lock()
        self._handlers: dict[str, Callable[[dict, datetime], dict]] = {
            "reminder": self._handle_notification_job,
            "timer": self._handle_notification_job,
        }
        if handlers:
            self._handlers.update(handlers)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def register_handler(self, kind: str, fn: Callable[[dict, datetime], dict]) -> None:
        if not callable(fn):
            raise ProactivePolicyError("Scheduler handler must be callable")
        with self._lock:
            self._handlers[kind] = fn

    def _handle_notification_job(self, job: dict, now: datetime) -> dict:
        payload = job.get("payload") or {}
        title = str(payload.get("title") or job["name"])
        body = str(payload.get("message") or f"{job['kind'].title()}: {job['name']}")
        priority = str(payload.get("priority") or "normal")
        if priority not in {"low", "normal", "high", "critical"}:
            priority = "normal"
        record = self.dispatcher.notify(
            title,
            body,
            category=job["kind"],
            priority=priority,
            now=now,
        )
        return {
            "status": "ok" if record["delivered"] else "suppressed",
            "summary": f"{record['channel']}: {record['title']} ({record['reason']})",
            "notification": record,
        }

    def schedule_reminder(
        self,
        title: str,
        *,
        run_at: datetime | str,
        message: str = "",
        priority: str = "normal",
        now: datetime | None = None,
    ) -> dict:
        if not isinstance(title, str) or not title.strip() or len(title) > 120:
            raise ProactivePolicyError("Reminder title must be 1-120 characters")
        if priority not in {"low", "normal", "high", "critical"}:
            raise ProactivePolicyError("Invalid reminder priority")
        clean_title = title.strip()
        return self.store.add_job(
            clean_title,
            "reminder",
            "once",
            normalize_utc_iso(run_at),
            payload={
                "title": f"Reminder: {clean_title}",
                "message": (message or clean_title).strip()[:500],
                "priority": priority,
            },
            now=now,
        )

    def schedule_timer(
        self,
        label: str,
        *,
        delay_seconds: int,
        message: str = "",
        priority: str = "high",
        now: datetime | None = None,
    ) -> dict:
        if not isinstance(label, str) or not label.strip() or len(label) > 120:
            raise ProactivePolicyError("Timer label must be 1-120 characters")
        if type(delay_seconds) is not int or not 1 <= delay_seconds <= 86_400:
            raise ProactivePolicyError("delay_seconds must be an integer between 1 and 86400")
        if priority not in {"low", "normal", "high", "critical"}:
            raise ProactivePolicyError("Invalid timer priority")
        current = _aware(self._clock() if now is None else now)
        due = current + timedelta(seconds=delay_seconds)
        clean_label = label.strip()
        return self.store.add_job(
            clean_label,
            "timer",
            "once",
            due.astimezone(timezone.utc),
            payload={
                "title": f"Timer finished: {clean_label}",
                "message": (message or f"{clean_label} ({delay_seconds}s elapsed)").strip()[:500],
                "delay_seconds": delay_seconds,
                "priority": priority,
            },
            now=current,
        )

    def list_reminders(self, *, include_completed: bool = False) -> list[dict]:
        jobs = self.store.list_jobs(include_disabled=include_completed)
        return [job for job in jobs if job["kind"] in {"reminder", "timer"}]

    def cancel_job(self, job_id: str) -> bool:
        return self.store.set_job_enabled(job_id, False)

    def tick(self, now: datetime | None = None) -> list[dict]:
        """Run all due enabled jobs once and return execution summaries."""
        current = _aware(self._clock() if now is None else now)
        due = self.store.due_jobs(now=current)
        results: list[dict] = []
        for job in due:
            with self._lock:
                handler = self._handlers.get(job["kind"])
            if handler is None:
                status = "error"
                summary = f"No handler registered for {job['kind']}"
                outcome = None
            else:
                try:
                    outcome = handler(job, current) or {}
                    status = str(outcome.get("status") or "ok")
                    summary = str(outcome.get("summary") or f"Ran {job['name']}")
                except Exception as exc:
                    status = "error"
                    summary = f"{type(exc).__name__}: proactive job failed"
                    outcome = None
            disable = job["schedule_type"] == "once"
            next_dt = compute_next_run(
                job["schedule_type"],
                now=current,
                interval_seconds=job["interval_seconds"],
                daily_time=job["daily_time"],
            )
            updated = self.store.record_job_run(
                job["id"],
                status,
                summary,
                now=current,
                next_run_at=current if next_dt is None else next_dt,
                disable=disable,
            )
            results.append({
                "job_id": job["id"],
                "name": job["name"],
                "kind": job["kind"],
                "status": status,
                "summary": updated["last_message"],
                "enabled": updated["enabled"],
                "outcome": outcome,
            })
        return results

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()

            def _loop():
                while not self._stop_event.is_set():
                    try:
                        self.tick()
                    except Exception:
                        pass
                    self._stop_event.wait(self.poll_interval)

            self._thread = threading.Thread(target=_loop, name="jarvis-proactive-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            self._stop_event.set()
        if thread is not None:
            thread.join(timeout=2.0)
            with self._lock:
                self._thread = None
