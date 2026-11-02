"""Collect bounded operational resource reports, excluding application content."""
import json
import re
import time
from pathlib import Path

from botocore.config import Config
from deployment.aws_session import setup_session


def main():
    session = setup_session()
    logs = session.client("logs", config=Config(connect_timeout=3, read_timeout=8,
        retries={"total_max_attempts": 3, "mode": "standard"}))
    reports = []
    start = int((time.time() - 900) * 1000)
    for suffix in ("personal-dev-agent-operations-guard", "personal-dev-agent-login-jobs"):
        response = logs.filter_log_events(logGroupName="/aws/lambda/" + suffix,
            startTime=start, filterPattern='"REPORT RequestId"', limit=50)
        for event in response["events"]:
            message = event["message"]
            values = {name: float(match.group(1)) for name, pattern in {
                "duration_ms": r"\tDuration: ([0-9.]+) ms", "billed_duration_ms": r"Billed Duration: ([0-9.]+) ms",
                "memory_mb": r"Memory Size: ([0-9.]+) MB", "max_memory_mb": r"Max Memory Used: ([0-9.]+) MB"
                }.items() if (match := re.search(pattern, message))}
            if values:
                reports.append({"function": suffix, "timestamp_ms": event["timestamp"], **values,
                    "runtime_error": "Status: error" in message})
    if not reports:
        raise RuntimeError("resource_reports_unavailable")
    Path("docs/evidence/t32-resource-usage.json").write_text(json.dumps({"reports": reports,
        "source": "CloudWatch Lambda REPORT records", "live_model_mode": "offline_mock",
        "billing_cap_claimed": False}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"reports_collected": len(reports)}))


if __name__ == "__main__":
    main()
