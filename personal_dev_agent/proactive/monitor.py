"""Local system monitor for battery, disk usage, and high CPU alerts with cooldown."""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from personal_dev_agent.proactive.notifications import NotificationDispatcher
from personal_dev_agent.proactive.store import ProactivePolicyError
from personal_dev_agent.tools.registry import ToolContext
from personal_dev_agent.tools.system import _get_battery, _get_disk_usage, _get_system_status


@dataclass(frozen=True)
class AlertThresholds:
    battery_low_percent: int = 20
    battery_critical_percent: int = 10
    disk_high_percent: float = 90.0
    cpu_high_percent: float = 90.0
    cooldown_seconds: int = 900

    def __post_init__(self):
        if type(self.battery_low_percent) is not int or not 5 <= self.battery_low_percent <= 50:
            raise ProactivePolicyError("battery_low_percent must be 5..50")
        if type(self.battery_critical_percent) is not int or not 1 <= self.battery_critical_percent <= self.battery_low_percent:
            raise ProactivePolicyError("battery_critical_percent must be 1..battery_low_percent")
        if type(self.disk_high_percent) not in (int, float) or not 50.0 <= float(self.disk_high_percent) <= 99.0:
            raise ProactivePolicyError("disk_high_percent must be 50..99")
        if type(self.cpu_high_percent) not in (int, float) or not 50.0 <= float(self.cpu_high_percent) <= 100.0:
            raise ProactivePolicyError("cpu_high_percent must be 50..100")
        if type(self.cooldown_seconds) is not int or not 0 <= self.cooldown_seconds <= 86_400:
            raise ProactivePolicyError("cooldown_seconds must be 0..86400")


class SystemMonitor:
    """Checks battery, disk, and CPU against thresholds with duplicate-alert cooldown."""

    def __init__(
        self,
        *,
        workspace: Path,
        thresholds: AlertThresholds | None = None,
        battery_fn=None,
        disk_fn=None,
        status_fn=None,
        clock=None,
    ):
        self.workspace = Path(workspace).resolve()
        self.thresholds = AlertThresholds() if thresholds is None else thresholds
        ctx = ToolContext(workspace=self.workspace)
        self._battery_fn = (lambda: _get_battery({}, ctx)) if battery_fn is None else battery_fn
        self._disk_fn = (lambda: _get_disk_usage({"path": "."}, ctx)) if disk_fn is None else disk_fn
        self._status_fn = (lambda: _get_system_status({}, ctx)) if status_fn is None else status_fn
        self._clock = (lambda: datetime.now(timezone.utc)) if clock is None else clock
        self._last_alert_epoch: dict[str, float] = {}

    def check(self, dispatcher: NotificationDispatcher | None = None, *, now: datetime | None = None) -> dict:
        current = self._clock() if now is None else now
        if current.tzinfo is None:
            current = current.astimezone()
        now_epoch = current.timestamp()

        battery = self._battery_fn() or {}
        disk = self._disk_fn() or {}
        status = self._status_fn() or {}

        candidates: list[dict] = []
        healthy_keys: set[str] = set()

        pct = battery.get("percent")
        if (battery.get("supported") and battery.get("plugged_in") is False
                and isinstance(pct, (int, float))):
            if pct <= self.thresholds.battery_critical_percent:
                candidates.append({
                    "key": "battery",
                    "priority": "critical",
                    "title": f"Critical battery ({pct}%)",
                    "body": f"Battery is critically low at {pct}% on battery power.",
                })
            elif pct <= self.thresholds.battery_low_percent:
                candidates.append({
                    "key": "battery",
                    "priority": "high",
                    "title": f"Low battery ({pct}%)",
                    "body": f"Battery dropped to {pct}% on battery power.",
                })
            else:
                healthy_keys.add("battery")
        else:
            healthy_keys.add("battery")

        disk_pct = disk.get("percent_used")
        if isinstance(disk_pct, (int, float)) and disk_pct >= self.thresholds.disk_high_percent:
            free_gb = disk.get("free_gb", "?")
            candidates.append({
                "key": "disk",
                "priority": "high",
                "title": f"Low disk space ({disk_pct}% used)",
                "body": f"Workspace disk usage reached {disk_pct}% ({free_gb} GB free).",
            })
        else:
            healthy_keys.add("disk")

        cpu_pct = status.get("cpu_percent")
        if isinstance(cpu_pct, (int, float)) and cpu_pct >= self.thresholds.cpu_high_percent:
            candidates.append({
                "key": "cpu",
                "priority": "high",
                "title": f"High CPU load ({cpu_pct}%)",
                "body": f"System CPU utilization is at {cpu_pct}%.",
            })
        else:
            healthy_keys.add("cpu")

        for key in healthy_keys:
            self._last_alert_epoch.pop(key, None)

        alerts_triggered: list[dict] = []
        alerts_suppressed_cooldown: list[str] = []
        for item in candidates:
            last_sent = self._last_alert_epoch.get(item["key"])
            if last_sent is not None and (now_epoch - last_sent) < self.thresholds.cooldown_seconds:
                alerts_suppressed_cooldown.append(item["key"])
                continue
            self._last_alert_epoch[item["key"]] = now_epoch
            dispatched = None
            if dispatcher is not None:
                dispatched = dispatcher.notify(
                    item["title"],
                    item["body"],
                    category="system_alert",
                    priority=item["priority"],
                    now=current,
                )
            alerts_triggered.append({**item, "notification": dispatched})

        return {
            "ok": True,
            "checked_at": current.isoformat(timespec="seconds"),
            "metrics": {
                "battery": battery,
                "disk": disk,
                "status": status,
            },
            "alerts": alerts_triggered,
            "cooldown_skipped": alerts_suppressed_cooldown,
        }
