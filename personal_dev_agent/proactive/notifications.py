"""Windows toast notifications, quiet-hours evaluation, and notification dispatcher."""
from datetime import datetime
import json
import os
import subprocess
from xml.sax.saxutils import escape

from personal_dev_agent.proactive.store import (
    ProactivePolicyError, ProactiveStore, VALID_CATEGORIES, parse_hhmm,
)


_TOAST_PS_SCRIPT = (
    "$payload = [Console]::In.ReadToEnd() | ConvertFrom-Json; "
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
    "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null; "
    "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
    "$xml.LoadXml($payload.xml); "
    "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml; "
    "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($payload.app_id); "
    "$notifier.Show($toast)"
)


def parse_quiet_hours_range(spec: str) -> tuple[str, str]:
    """Parse 'HH:MM-HH:MM' into normalized (start, end) strings."""
    if not isinstance(spec, str) or "-" not in spec:
        raise ProactivePolicyError("Quiet hours must be HH:MM-HH:MM")
    parts = [part.strip() for part in spec.split("-")]
    if len(parts) != 2:
        raise ProactivePolicyError("Quiet hours must be HH:MM-HH:MM")
    sh, sm = parse_hhmm(parts[0])
    eh, em = parse_hhmm(parts[1])
    return f"{sh:02d}:{sm:02d}", f"{eh:02d}:{em:02d}"


def is_in_quiet_hours(now_dt: datetime, start_hhmm: str, end_hhmm: str) -> bool:
    """Return True if now_dt (in its own/local wall-clock timezone) falls inside [start, end)."""
    sh, sm = parse_hhmm(start_hhmm)
    eh, em = parse_hhmm(end_hhmm)
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min == end_min:
        return False
    wall = now_dt if now_dt.tzinfo is not None else now_dt.astimezone()
    cur_min = wall.hour * 60 + wall.minute
    if start_min < end_min:
        return start_min <= cur_min < end_min
    return cur_min >= start_min or cur_min < end_min


def build_toast_xml(title: str, body: str) -> str:
    """Construct XML-escaped Windows ToastGeneric markup."""
    safe_title = escape(str(title).strip()[:160])
    safe_body = escape(str(body).strip()[:500])
    return (
        "<toast>"
        "<visual><binding template=\"ToastGeneric\">"
        f"<text>{safe_title}</text>"
        f"<text>{safe_body}</text>"
        "</binding></visual>"
        "</toast>"
    )


def send_windows_toast(
    title: str,
    body: str,
    *,
    app_id: str = "JARVIS Assistant",
    run_fn=None,
) -> bool:
    """Send a local Windows toast via PowerShell stdin JSON (no shell interpolation)."""
    if run_fn is None and os.name != "nt":
        return False
    safe_title = str(title).strip()[:160]
    safe_body = str(body).strip()[:500]
    payload = json.dumps({
        "app_id": str(app_id)[:80] or "JARVIS Assistant",
        "title": safe_title,
        "body": safe_body,
        "xml": build_toast_xml(safe_title, safe_body),
    }, ensure_ascii=True)
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", _TOAST_PS_SCRIPT]
    if run_fn is not None:
        return bool(run_fn(cmd, payload))
    try:
        proc = subprocess.run(
            cmd,
            input=payload,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class NotificationDispatcher:
    """Evaluates notification & quiet-hours settings and dispatches local alerts."""

    def __init__(
        self,
        store: ProactiveStore,
        *,
        toast_fn=None,
        clock=None,
    ):
        self.store = store
        self._toast_fn = send_windows_toast if toast_fn is None else toast_fn
        self._clock = (lambda: datetime.now().astimezone()) if clock is None else clock

    def should_deliver(
        self,
        category: str,
        priority: str = "normal",
        *,
        now: datetime | None = None,
    ) -> tuple[bool, str]:
        if category not in VALID_CATEGORIES:
            raise ProactivePolicyError(f"Unsupported notification category: {category}")
        if priority not in {"low", "normal", "high", "critical"}:
            raise ProactivePolicyError(f"Unsupported notification priority: {priority}")
        settings = self.store.get_notification_settings()
        if not settings["notifications_enabled"]:
            return False, "notifications_disabled"
        if category in settings["muted_categories"]:
            return False, "category_muted"
        current = self._clock() if now is None else now
        if settings["quiet_hours_enabled"] and is_in_quiet_hours(
            current, settings["quiet_start"], settings["quiet_end"]
        ):
            if priority == "critical" and settings["allow_critical_during_quiet"]:
                return True, "critical_override"
            return False, "quiet_hours"
        return True, "allowed"

    def notify(
        self,
        title: str,
        body: str,
        *,
        category: str = "general",
        priority: str = "normal",
        now: datetime | None = None,
    ) -> dict:
        current = self._clock() if now is None else now
        clean_title = self.store.redactor.clean(str(title).strip())[:160]
        clean_body = self.store.redactor.clean(str(body).strip())[:500]
        allowed, reason = self.should_deliver(category, priority, now=current)
        if not allowed:
            return self.store.record_notification(
                category=category,
                priority=priority,
                title=clean_title,
                body=clean_body,
                delivered=False,
                channel="suppressed",
                reason=reason,
                now=current,
            )
        settings = self.store.get_notification_settings()
        if settings["toast_enabled"]:
            sent = bool(self._toast_fn(clean_title, clean_body))
            channel = "toast" if sent else "log"
        else:
            channel = "log"
        return self.store.record_notification(
            category=category,
            priority=priority,
            title=clean_title,
            body=clean_body,
            delivered=True,
            channel=channel,
            reason=reason,
            now=current,
        )
