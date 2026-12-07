"""Read-only local system inspection tools (time, CPU/RAM/uptime, battery, disk)."""
from datetime import datetime, timezone
import os
import platform
import shutil
import time

from personal_dev_agent.tools.files import resolve_workspace_path
from personal_dev_agent.tools.registry import ToolContext, ToolRegistry, ToolSpec


def _get_time(args: dict, _context: ToolContext) -> dict:
    use_utc = args.get("utc", False)
    now_local = datetime.now().astimezone()
    now_utc = now_local.astimezone(timezone.utc)
    chosen = now_utc if use_utc else now_local
    tz_name = chosen.tzname() or "UTC"
    offset = chosen.strftime("%z") or "+0000"
    return {
        "ok": True,
        "local_iso": now_local.isoformat(timespec="seconds"),
        "utc_iso": now_utc.isoformat(timespec="seconds"),
        "weekday": chosen.strftime("%A"),
        "timezone": f"{tz_name} ({offset})",
        "evidence": (
            f"LOCAL: time={chosen.isoformat(timespec='seconds')} "
            f"weekday={chosen.strftime('%A')} tz={tz_name} ({offset})"
        ),
    }


def _windows_cpu_and_memory() -> dict:
    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    def ft_to_int(ft: FILETIME) -> int:
        return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    def sample_times():
        idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return ft_to_int(idle), ft_to_int(kernel), ft_to_int(user)

    cpu_percent = None
    first = sample_times()
    if first is not None:
        time.sleep(0.05)
        second = sample_times()
        if second is not None:
            d_idle = second[0] - first[0]
            d_total = (second[1] - first[1]) + (second[2] - first[2])
            if d_total > 0:
                cpu_percent = round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)

    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ram_total_mb = ram_avail_mb = ram_used_mb = ram_percent = None
    if kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        ram_total_mb = round(mem.ullTotalPhys / (1024 * 1024))
        ram_avail_mb = round(mem.ullAvailPhys / (1024 * 1024))
        ram_used_mb = ram_total_mb - ram_avail_mb
        ram_percent = int(mem.dwMemoryLoad)

    kernel32.GetTickCount64.restype = ctypes.c_uint64
    uptime_seconds = int(kernel32.GetTickCount64() // 1000)
    return {
        "cpu_percent": cpu_percent,
        "ram_total_mb": ram_total_mb,
        "ram_available_mb": ram_avail_mb,
        "ram_used_mb": ram_used_mb,
        "ram_percent": ram_percent,
        "uptime_seconds": uptime_seconds,
    }


def _get_system_status(_args: dict, _context: ToolContext) -> dict:
    info: dict = {
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "cpu_count": os.cpu_count() or 1,
        "cpu_percent": None,
        "load_avg": None,
        "ram_total_mb": None,
        "ram_available_mb": None,
        "ram_used_mb": None,
        "ram_percent": None,
        "uptime_seconds": None,
    }
    if os.name == "nt":
        info.update(_windows_cpu_and_memory())
    elif hasattr(os, "getloadavg"):
        try:
            info["load_avg"] = [round(v, 2) for v in os.getloadavg()]
        except OSError:
            pass
    parts = [
        f"os={info['os']}",
        f"python={info['python']}",
        f"cpus={info['cpu_count']}",
    ]
    if info["cpu_percent"] is not None:
        parts.append(f"cpu={info['cpu_percent']}%")
    elif info["load_avg"] is not None:
        parts.append(f"load={info['load_avg']}")
    if info["ram_total_mb"] is not None:
        parts.append(f"ram={info['ram_used_mb']}/{info['ram_total_mb']}MB ({info['ram_percent']}%)")
    if info["uptime_seconds"] is not None:
        parts.append(f"uptime={info['uptime_seconds']}s")
    return {"ok": True, **info, "evidence": "LOCAL: " + ", ".join(parts)}


def _get_battery(_args: dict, _context: ToolContext) -> dict:
    if os.name != "nt":
        return {
            "ok": True,
            "supported": False,
            "percent": None,
            "plugged_in": None,
            "status": "unsupported_platform",
            "remaining_minutes": None,
            "evidence": "LOCAL: battery status is not available on this platform",
        }
    import ctypes
    from ctypes import wintypes

    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_byte),
            ("BatteryFlag", ctypes.c_byte),
            ("BatteryLifePercent", ctypes.c_byte),
            ("SystemStatusFlag", ctypes.c_byte),
            ("BatteryLifeTime", wintypes.DWORD),
            ("BatteryFullLifeTime", wintypes.DWORD),
        ]

    status = SYSTEM_POWER_STATUS()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if not kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return {
            "ok": False,
            "evidence": "LOCAL: failed to query Windows power status",
        }
    ac_line = int(status.ACLineStatus) & 0xFF
    flag = int(status.BatteryFlag) & 0xFF
    pct_raw = int(status.BatteryLifePercent) & 0xFF
    percent = None if pct_raw == 255 else pct_raw
    plugged_in = True if ac_line == 1 else False if ac_line == 0 else None
    remaining_minutes = None if status.BatteryLifeTime == 0xFFFFFFFF else int(status.BatteryLifeTime // 60)
    if flag & 128:
        power_state = "no_battery"
    elif flag & 8:
        power_state = "charging"
    elif plugged_in:
        power_state = "plugged_in"
    else:
        power_state = "discharging"
    return {
        "ok": True,
        "supported": True,
        "percent": percent,
        "plugged_in": plugged_in,
        "status": power_state,
        "remaining_minutes": remaining_minutes,
        "evidence": (
            f"LOCAL: battery={percent}% status={power_state} "
            f"plugged_in={plugged_in} remaining_minutes={remaining_minutes}"
        ),
    }


def _get_disk_usage(args: dict, context: ToolContext) -> dict:
    rel = args.get("path", ".")
    target = resolve_workspace_path(context, rel, allow_root=True, must_exist=True)
    usage = shutil.disk_usage(target)
    gb = 1024 ** 3
    total_gb = round(usage.total / gb, 2)
    used_gb = round(usage.used / gb, 2)
    free_gb = round(usage.free / gb, 2)
    percent_used = round((usage.used / usage.total) * 100.0, 1) if usage.total > 0 else 0.0
    return {
        "ok": True,
        "path": rel,
        "total_gb": total_gb,
        "used_gb": used_gb,
        "free_gb": free_gb,
        "percent_used": percent_used,
        "evidence": (
            f"LOCAL: disk path={rel} total={total_gb}GB used={used_gb}GB "
            f"free={free_gb}GB ({percent_used}% used)"
        ),
    }


def register_system_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="get_time",
        description="Get the current local and UTC date, time, weekday, and timezone.",
        parameters={
            "type": "object",
            "properties": {
                "utc": {"type": "boolean"},
            },
            "required": [],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=5.0,
        handler=_get_time,
    ))
    registry.register(ToolSpec(
        name="get_system_status",
        description="Inspect local OS, CPU, RAM usage, and system uptime.",
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=5.0,
        handler=_get_system_status,
    ))
    registry.register(ToolSpec(
        name="get_battery",
        description="Inspect battery charge percentage, AC status, and remaining time.",
        parameters={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=5.0,
        handler=_get_battery,
    ))
    registry.register(ToolSpec(
        name="get_disk_usage",
        description="Inspect disk capacity and free space for a workspace path.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": [],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=5.0,
        handler=_get_disk_usage,
    ))
