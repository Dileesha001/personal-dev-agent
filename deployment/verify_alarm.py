"""Exercise the installed alarm action and retain a bounded delivery receipt."""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from botocore.config import Config

from deployment.aws_session import setup_session


def main():
    session = setup_session()
    options = Config(connect_timeout=3, read_timeout=8, retries={"total_max_attempts": 1})
    cf = session.client("cloudformation", config=options)
    stack = cf.describe_stacks(StackName="personal-dev-agent-operations")["Stacks"][0]
    if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
        raise RuntimeError("operations_stack_not_stable")
    outputs = {entry["OutputKey"]: entry["OutputValue"] for entry in stack["Outputs"]}
    client = session.client("cloudwatch", config=options)
    name = outputs["ApiAlarm"]
    alarm = client.describe_alarms(AlarmNames=[name])["MetricAlarms"][0]
    if alarm["StateValue"] != "OK" or not alarm["ActionsEnabled"]:
        raise RuntimeError("alarm_not_ready_for_drill")
    started = datetime.now(timezone.utc)
    receipt = {"alarm": name, "started_at": started.isoformat(), "original_state": "OK"}
    try:
        client.set_alarm_state(AlarmName=name, StateValue="ALARM",
            StateReason="Owner-authorized T32 operational alarm delivery drill")
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            history = client.describe_alarm_history(AlarmName=name, HistoryItemType="Action",
                StartDate=started - timedelta(seconds=30), MaxRecords=20)["AlarmHistoryItems"]
            for entry in history:
                data = json.loads(entry["HistoryData"])
                if data.get("actionState") == "Succeeded" and data.get("notificationResource") in alarm["AlarmActions"]:
                    receipt.update(action_succeeded=True, topic=data["notificationResource"],
                        action_timestamp=entry["Timestamp"].isoformat())
                    return
            time.sleep(5)
        raise RuntimeError("alarm_action_not_confirmed")
    finally:
        client.set_alarm_state(AlarmName=name, StateValue="OK", StateReason="T32 operational alarm delivery drill finished")
        receipt["restored_state"] = client.describe_alarms(AlarmNames=[name])["MetricAlarms"][0]["StateValue"]
        Path("docs/evidence/t32-alarm-delivery.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print(json.dumps(receipt))


if __name__ == "__main__":
    main()
