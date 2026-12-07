"""CLI entry point for JARVIS proactive briefings, reminders, timers, alerts, and scheduler."""
import argparse
from datetime import datetime
import json
import sys
import time

from personal_dev_agent.config import ConfigurationError, load_settings
from personal_dev_agent.proactive import (
    ProactivePolicyError, build_morning_briefing, create_proactive_runtime,
    fetch_github_digest, parse_quiet_hours_range,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS proactive scheduler and briefings")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--briefing", action="store_true", help="Print the morning briefing")
    action.add_argument("--check-system", action="store_true", help="Run battery/disk/CPU threshold checks")
    action.add_argument("--github-digest", action="store_true", help="Fetch read-only GitHub digest")
    action.add_argument("--list-jobs", action="store_true", help="List scheduled proactive jobs")
    action.add_argument("--add-reminder", metavar="TITLE", help="Schedule a one-shot reminder")
    action.add_argument("--add-timer", metavar="LABEL", help="Schedule a countdown timer")
    action.add_argument("--quiet-hours", metavar="RANGE", help="Set HH:MM-HH:MM or 'off'")
    action.add_argument("--tick", action="store_true", help="Run all currently due scheduled jobs once")
    action.add_argument("--daemon", action="store_true", help="Run proactive scheduler loop until interrupted")
    parser.add_argument("--at", help="ISO timestamp for --add-reminder")
    parser.add_argument("--seconds", type=int, help="Delay seconds for --add-timer")
    parser.add_argument("--message", default="", help="Optional body text for reminder or timer")
    parser.add_argument("--location", default="", help="Optional city override for morning briefing weather")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2

    runtime = create_proactive_runtime(settings)
    try:
        if args.briefing:
            res = build_morning_briefing(
                workspace=settings.workspace,
                notes_store=runtime.notes_store,
                proactive_store=runtime.store,
                location=args.location or settings.jarvis_briefing_location,
                assistant_name=settings.jarvis_assistant_name,
                user_title=settings.jarvis_user_title,
            )
            print(res["summary_text"])
            return 0
        if args.check_system:
            report = runtime.monitor.check(runtime.dispatcher)
            print(json.dumps(report, indent=2))
            return 0
        if args.github_digest:
            digest = fetch_github_digest(repositories=sorted(settings.repositories))
            print(digest["summary_text"])
            return 0
        if args.list_jobs:
            print(json.dumps(runtime.store.list_jobs(include_disabled=True), indent=2))
            return 0
        if args.add_reminder:
            if not args.at:
                parser.error("--add-reminder requires --at ISO_TIMESTAMP")
            job = runtime.scheduler.schedule_reminder(args.add_reminder, run_at=args.at, message=args.message)
            print(json.dumps(job, indent=2))
            return 0
        if args.add_timer:
            if args.seconds is None:
                parser.error("--add-timer requires --seconds N")
            job = runtime.scheduler.schedule_timer(args.add_timer, delay_seconds=args.seconds, message=args.message)
            print(json.dumps(job, indent=2))
            return 0
        if args.quiet_hours:
            if args.quiet_hours.strip().lower() == "off":
                updated = runtime.store.update_notification_settings(quiet_hours_enabled=False)
            else:
                q_start, q_end = parse_quiet_hours_range(args.quiet_hours)
                updated = runtime.store.update_notification_settings(
                    quiet_hours_enabled=True,
                    quiet_start=q_start,
                    quiet_end=q_end,
                )
            print(json.dumps(updated, indent=2))
            return 0
        if args.tick:
            results = runtime.scheduler.tick(now=datetime.now().astimezone())
            print(json.dumps(results, indent=2))
            return 0
        if args.daemon:
            runtime.scheduler.start()
            print("JARVIS proactive scheduler running. Press Ctrl+C to stop.", flush=True)
            try:
                while True:
                    time.sleep(1.0)
            except KeyboardInterrupt:
                runtime.scheduler.stop()
            return 0
    except ProactivePolicyError as error:
        print(f"Proactive error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
