"""Offline unit tests for JARVIS P6 proactive scheduler, toasts, briefing, system alerts, GitHub digest, and quiet hours."""
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main as root_main
from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.proactive import (
    AlertThresholds, NotificationDispatcher, ProactivePolicyError, ProactiveScheduler,
    ProactiveStore, SystemMonitor, build_morning_briefing, build_toast_xml,
    compute_next_run, create_proactive_runtime, fetch_github_digest, is_in_quiet_hours,
    schedule_morning_briefing, send_windows_toast,
)
from personal_dev_agent.proactive.__main__ import main as proactive_main
from personal_dev_agent.tools.notes import NotesTodoStore
from personal_dev_agent.tools.web import ToolPolicyError


class P6ProactiveTests(unittest.TestCase):
    def test_scheduler_and_jobs_table_persistence_once_interval_daily(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            db_path = workspace / "data" / "jarvis_proactive.sqlite3"
            store = ProactiveStore(db_path, workspace=workspace)
            dispatcher = NotificationDispatcher(store, toast_fn=lambda _t, _b: True)
            calls: list[str] = []

            t0 = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
            scheduler = ProactiveScheduler(
                store,
                dispatcher,
                handlers={"custom": lambda job, _now: calls.append(job["name"]) or {"status": "ok", "summary": "done"}},
                clock=lambda: t0,
            )

            one_shot = store.add_job("Standup", "custom", "once", t0 - timedelta(seconds=10), now=t0)
            interval = store.add_job("Heartbeat", "custom", "interval", t0 - timedelta(seconds=5), interval_seconds=300, now=t0)
            daily = store.add_job("Daily Sync", "custom", "daily", t0, daily_time="08:30", now=t0)

            # Reject path traversal outside workspace
            with self.assertRaises(ProactivePolicyError):
                ProactiveStore(workspace.parent / "escape.sqlite3", workspace=workspace)

            results = scheduler.tick(now=t0)
            self.assertEqual([r["name"] for r in results], ["Standup", "Heartbeat", "Daily Sync"])
            self.assertEqual(calls, ["Standup", "Heartbeat", "Daily Sync"])

            # Reopen SQLite DB cleanly and verify persisted run history & next schedules
            reopened = ProactiveStore(db_path, workspace=workspace)
            s_after = reopened.get_job(one_shot["id"])
            i_after = reopened.get_job(interval["id"])
            d_after = reopened.get_job(daily["id"])
            self.assertFalse(s_after["enabled"])
            self.assertEqual(s_after["run_count"], 1)
            self.assertTrue(i_after["enabled"])
            self.assertEqual(i_after["next_run_at"], (t0 + timedelta(seconds=300)).isoformat(timespec="seconds"))
            self.assertTrue(d_after["enabled"])
            next_daily = compute_next_run("daily", now=t0, daily_time="08:30")
            self.assertEqual(next_daily.day, 8)
            self.assertEqual(len(reopened.list_runs()), 3)

            # Second tick immediately should run nothing
            self.assertEqual(scheduler.tick(now=t0 + timedelta(seconds=10)), [])

    def test_reminders_timers_and_windows_toast_injection_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            store = ProactiveStore(workspace / "data" / "jarvis_proactive.sqlite3", workspace=workspace)
            delivered: list[tuple[str, str]] = []
            captured_cmds: list[tuple[list[str], str]] = []

            def fake_toast_runner(cmd, stdin_payload):
                captured_cmds.append((cmd, stdin_payload))
                return True

            t0 = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
            xml = build_toast_xml("Tea & <Code>", "Done \"soon\" > now")
            self.assertIn("Tea &amp; &lt;Code&gt;", xml)
            self.assertIn("Done \"soon\" &gt; now", xml)
            self.assertTrue(send_windows_toast("Stretch & Rest", "Time's up <Sir>", run_fn=fake_toast_runner))
            self.assertEqual(len(captured_cmds), 1)
            cmd, stdin_json = captured_cmds[0]
            self.assertNotIn("Stretch", " ".join(cmd))
            parsed_stdin = json.loads(stdin_json)
            self.assertEqual(parsed_stdin["title"], "Stretch & Rest")

            dispatcher = NotificationDispatcher(
                store,
                toast_fn=lambda title, body: delivered.append((title, body)) or True,
                clock=lambda: t0,
            )
            scheduler = ProactiveScheduler(store, dispatcher, clock=lambda: t0)
            rem = scheduler.schedule_reminder(
                "Call Alex",
                run_at=t0 + timedelta(minutes=10),
                message="Use token=secret-toast-value-9999",
                now=t0,
            )
            timer = scheduler.schedule_timer("Tea Brew", delay_seconds=120, now=t0)
            self.assertEqual(len(scheduler.list_reminders()), 2)

            # Before 2 minutes -> nothing due
            self.assertEqual(scheduler.tick(now=t0 + timedelta(seconds=60)), [])
            # At +2 minutes -> timer fires
            res2 = scheduler.tick(now=t0 + timedelta(seconds=120))
            self.assertEqual([r["job_id"] for r in res2], [timer["id"]])
            # At +10 minutes -> reminder fires with redacted secret
            res3 = scheduler.tick(now=t0 + timedelta(minutes=10))
            self.assertEqual([r["job_id"] for r in res3], [rem["id"]])
            self.assertEqual(len(delivered), 2)
            self.assertNotIn("secret-toast-value-9999", delivered[1][1])
            self.assertEqual(scheduler.list_reminders(), [])

    def test_morning_briefing_weather_tasks_reminders_and_offline_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            notes = NotesTodoStore(workspace / "data" / "jarvis_notes.sqlite3", workspace=workspace)
            notes.add_todo("Review P6 pull request", due="Today")
            done_item = notes.add_todo("Completed old task")
            notes.complete_todo(done_item["id"])

            pstore = ProactiveStore(workspace / "data" / "jarvis_proactive.sqlite3", workspace=workspace)
            dispatcher = NotificationDispatcher(pstore, toast_fn=lambda _t, _b: True)
            t0 = datetime(2026, 12, 7, 7, 30, tzinfo=timezone.utc)
            scheduler = ProactiveScheduler(pstore, dispatcher, clock=lambda: t0)
            scheduler.schedule_reminder("Doctor visit", run_at=t0 + timedelta(hours=3), now=t0)
            scheduler.schedule_reminder("Far future", run_at=t0 + timedelta(days=5), now=t0)

            briefing = build_morning_briefing(
                workspace=workspace,
                notes_store=notes,
                proactive_store=pstore,
                location="Colombo",
                weather_fn=lambda loc: {"ok": True, "evidence": f"LOCAL: Weather for {loc}: 29C"},
                now=t0,
                assistant_name="JARVIS",
                user_title="Sir",
            )
            self.assertEqual(briefing["weather_status"], "ok")
            self.assertIn("Good morning, Sir.", briefing["summary_text"])
            self.assertIn("Weather for Colombo: 29C", briefing["summary_text"])
            self.assertIn("Review P6 pull request", briefing["summary_text"])
            self.assertNotIn("Completed old task", briefing["summary_text"])
            self.assertEqual(len(briefing["reminders"]), 1)
            self.assertIn("Doctor visit", briefing["summary_text"])
            self.assertNotIn("Far future", briefing["summary_text"])

            # Offline failure degrades gracefully without raising
            offline_briefing = build_morning_briefing(
                workspace=workspace,
                notes_store=notes,
                proactive_store=pstore,
                location="Colombo",
                weather_fn=lambda _loc: (_ for _ in ()).throw(OSError("offline")),
                now=t0,
            )
            self.assertEqual(offline_briefing["weather_status"], "unavailable")
            self.assertIn("unavailable offline", offline_briefing["summary_text"])

            daily_job = schedule_morning_briefing(scheduler, daily_time="08:00", location="Colombo", now=t0)
            self.assertEqual(daily_job["kind"], "briefing")
            self.assertEqual(daily_job["schedule_type"], "daily")

    def test_system_alerts_battery_disk_cpu_thresholds_and_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            pstore = ProactiveStore(workspace / "data" / "jarvis_proactive.sqlite3", workspace=workspace)
            toasts: list[str] = []
            dispatcher = NotificationDispatcher(pstore, toast_fn=lambda t, _b: toasts.append(t) or True)

            readings = {
                "battery": {"supported": True, "percent": 15, "plugged_in": False},
                "disk": {"percent_used": 93.5, "free_gb": 12.1},
                "status": {"cpu_percent": 96.2},
            }
            monitor = SystemMonitor(
                workspace=workspace,
                thresholds=AlertThresholds(
                    battery_low_percent=20,
                    battery_critical_percent=10,
                    disk_high_percent=90.0,
                    cpu_high_percent=90.0,
                    cooldown_seconds=600,
                ),
                battery_fn=lambda: readings["battery"],
                disk_fn=lambda: readings["disk"],
                status_fn=lambda: readings["status"],
            )
            t0 = datetime(2026, 12, 7, 11, 0, tzinfo=timezone.utc)
            first = monitor.check(dispatcher, now=t0)
            self.assertEqual(len(first["alerts"]), 3)
            self.assertEqual(len(toasts), 3)

            # Re-check inside cooldown suppresses duplicate alerts
            second = monitor.check(dispatcher, now=t0 + timedelta(seconds=120))
            self.assertEqual(second["alerts"], [])
            self.assertEqual(set(second["cooldown_skipped"]), {"battery", "disk", "cpu"})

            # Recover metrics, then spike CPU again -> triggers immediately after recovery
            readings["battery"] = {"supported": True, "percent": 80, "plugged_in": True}
            readings["disk"] = {"percent_used": 60.0, "free_gb": 120.0}
            readings["status"] = {"cpu_percent": 15.0}
            self.assertEqual(monitor.check(dispatcher, now=t0 + timedelta(seconds=180))["alerts"], [])

            readings["status"] = {"cpu_percent": 98.0}
            fourth = monitor.check(dispatcher, now=t0 + timedelta(seconds=240))
            self.assertEqual([a["key"] for a in fourth["alerts"]], ["cpu"])

    def test_readonly_github_digest_token_security_and_redaction(self):
        missing = fetch_github_digest(token="", repositories=["owner/repo"])
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["code"], "token_missing")
        self.assertTrue(missing["untrusted_data"])

        requested_urls: list[str] = []
        fake_token = "github_pat_TestTokenSecret1234567890"

        def fake_get(url: str, headers: dict, _timeout: float, _max_bytes: int) -> bytes:
            requested_urls.append(url)
            self.assertEqual(headers["Authorization"], f"Bearer {fake_token}")
            if "/notifications" in url:
                return json.dumps([
                    {
                        "reason": "mention",
                        "updated_at": "2026-12-07T08:00:00Z",
                        "repository": {"full_name": "Dileesha001/personal-dev-agent"},
                        "subject": {"type": "Issue", "title": f"Fix bug with {fake_token}"},
                    },
                ]).encode("utf-8")
            return json.dumps([
                {
                    "number": 42,
                    "title": "Add CI offline check",
                    "html_url": "https://github.com/Dileesha001/personal-dev-agent/issues/42",
                },
            ]).encode("utf-8")

        digest = fetch_github_digest(
            token=fake_token,
            repositories=["Dileesha001/personal-dev-agent", "../bad"],
            http_get_fn=fake_get,
        )
        self.assertTrue(digest["ok"])
        self.assertTrue(digest["untrusted_data"])
        self.assertEqual(digest["total_items"], 2)
        self.assertEqual(len(requested_urls), 2)
        self.assertTrue(all(url.startswith("https://api.github.com/") for url in requested_urls))
        serialized = json.dumps(digest)
        self.assertNotIn(fake_token, serialized)

        # Ensure API exception never leaks the token
        def fail_get(_url: str, _headers: dict, _timeout: float, _max_bytes: int) -> bytes:
            raise OSError(f"Network error with {fake_token}")

        failed = fetch_github_digest(token=fake_token, repositories=[], http_get_fn=fail_get)
        self.assertFalse(failed["ok"])
        self.assertNotIn(fake_token, json.dumps(failed))

        # SSRF / disallowed host check
        with self.assertRaises(ToolPolicyError):
            fetch_github_digest(token=fake_token, http_get_fn=lambda *_: b"[]") if False else None
            from personal_dev_agent.tools.web import validate_public_https_url
            validate_public_https_url("https://evil.example/notifications", allowed_hosts=frozenset({"api.github.com"}), resolve_dns=False)

    def test_quiet_hours_and_notification_settings(self):
        # Cross-midnight range 22:00-07:00
        self.assertTrue(is_in_quiet_hours(datetime(2026, 12, 7, 23, 15, tzinfo=timezone.utc), "22:00", "07:00"))
        self.assertTrue(is_in_quiet_hours(datetime(2026, 12, 8, 6, 45, tzinfo=timezone.utc), "22:00", "07:00"))
        self.assertFalse(is_in_quiet_hours(datetime(2026, 12, 7, 14, 0, tzinfo=timezone.utc), "22:00", "07:00"))
        # Same-day range 13:00-15:00
        self.assertTrue(is_in_quiet_hours(datetime(2026, 12, 7, 13, 30, tzinfo=timezone.utc), "13:00", "15:00"))
        self.assertFalse(is_in_quiet_hours(datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc), "13:00", "15:00"))

        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            store = ProactiveStore(workspace / "data" / "jarvis_proactive.sqlite3", workspace=workspace)
            store.update_notification_settings(
                quiet_hours_enabled=True,
                quiet_start="22:00",
                quiet_end="07:00",
                allow_critical_during_quiet=True,
                muted_categories=["github_digest"],
            )
            toasts: list[str] = []
            dispatcher = NotificationDispatcher(store, toast_fn=lambda t, _b: toasts.append(t) or True)
            night = datetime(2026, 12, 7, 23, 30, tzinfo=timezone.utc)

            suppressed = dispatcher.notify("Normal Note", "Later", category="reminder", priority="normal", now=night)
            self.assertFalse(suppressed["delivered"])
            self.assertEqual(suppressed["reason"], "quiet_hours")

            critical = dispatcher.notify("Low Battery", "5% left", category="system_alert", priority="critical", now=night)
            self.assertTrue(critical["delivered"])
            self.assertEqual(critical["reason"], "critical_override")

            day = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
            muted = dispatcher.notify("Digest", "PR #1", category="github_digest", priority="normal", now=day)
            self.assertFalse(muted["delivered"])
            self.assertEqual(muted["reason"], "category_muted")

            self.assertEqual(len(toasts), 1)
            self.assertEqual(len(store.list_notifications()), 3)

    def test_config_validation_and_proactive_cli(self):
        secret = "github_pat_KeepOutOfSettings999999"
        settings = load_settings({
            "JARVIS_BRIEFING_LOCATION": "Colombo",
            "JARVIS_QUIET_HOURS": "22:30-06:30",
            "JARVIS_GITHUB_TOKEN": secret,
        })
        self.assertEqual(settings.jarvis_briefing_location, "Colombo")
        self.assertEqual(settings.jarvis_quiet_hours, "22:30-06:30")
        self.assertNotIn(secret, repr(settings))
        self.assertNotIn("JARVIS_GITHUB_TOKEN", vars(settings))

        for bad in ("25:00-07:00", "22:00", "secret-99-00", "12:60-13:00"):
            with self.subTest(bad=bad), self.assertRaises(ConfigurationError) as caught:
                load_settings({"JARVIS_QUIET_HOURS": bad})
            self.assertNotIn("secret", str(caught.exception))

        with tempfile.TemporaryDirectory() as tmp:
            env = {"AGENT_WORKSPACE": tmp, "JARVIS_QUIET_HOURS": "22:00-07:00"}
            with patch.dict(os.environ, env, clear=True):
                runtime = create_proactive_runtime(load_settings(env))
                self.assertTrue(runtime.store.get_notification_settings()["quiet_hours_enabled"])

                with patch("sys.stdout", new_callable=io.StringIO) as out:
                    code = proactive_main(["--briefing"])
                self.assertEqual(code, 0)
                self.assertIn("Morning Briefing", out.getvalue())

                with patch("sys.stdout", new_callable=io.StringIO) as out:
                    code = proactive_main(["--add-timer", "Pomodoro", "--seconds", "1500"])
                self.assertEqual(code, 0)
                self.assertIn("Pomodoro", out.getvalue())

                with patch("sys.stdout", new_callable=io.StringIO) as out:
                    code = proactive_main(["--quiet-hours", "off"])
                self.assertEqual(code, 0)
                self.assertFalse(json.loads(out.getvalue())["quiet_hours_enabled"])

                with patch("sys.argv", ["personal_dev_agent", "--briefing"]), \
                        patch("sys.stdout", new_callable=io.StringIO) as out:
                    root_main()
                self.assertIn("Morning Briefing", out.getvalue())


if __name__ == "__main__":
    unittest.main()
