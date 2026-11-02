"""Temporary one-shot EventBridge shutdown drill; leaves admission disabled for owner restore."""
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from botocore.config import Config

from deployment.aws_session import setup_session
from personal_dev_agent.live.cloud_admission import CONTROL_KEY


def remove_interrupted_drills(events, functions, guard):
    """Remove only this helper's one-shot rules and exact source-bound grants."""
    policy = json.loads(functions.get_policy(FunctionName=guard)["Policy"])
    rules = events.list_rules(NamePrefix="personal-dev-agent-shutdown-drill-")["Rules"]
    for rule in rules:
        if rule.get("Description") != "Owner-authorized temporary T32 shutdown verification":
            raise RuntimeError("unexpected_drill_rule")
        events.disable_rule(Name=rule["Name"])
        targets = events.list_targets_by_rule(Rule=rule["Name"])["Targets"]
        if any(target["Id"] != "guard" for target in targets):
            raise RuntimeError("unexpected_drill_target")
        if targets:
            result = events.remove_targets(Rule=rule["Name"], Ids=["guard"])
            if result["FailedEntryCount"]:
                raise RuntimeError("interrupted_drill_cleanup_failed")
        events.delete_rule(Name=rule["Name"])
        for statement in policy["Statement"]:
            if (statement["Sid"].startswith("OneShotDrill") and
                    statement.get("Condition", {}).get("ArnLike", {}).get("AWS:SourceArn") == rule["Arn"]):
                functions.remove_permission(FunctionName=guard, StatementId=statement["Sid"])


def main():
    session = setup_session()
    config = Config(connect_timeout=3, read_timeout=8, retries={"total_max_attempts": 1})
    events = session.client("events", config=config)
    functions = session.client("lambda", config=config)
    cf = session.client("cloudformation", config=config)
    stack = cf.describe_stacks(StackName="personal-dev-agent-operations")["Stacks"][0]
    outputs = {entry["OutputKey"]: entry["OutputValue"] for entry in stack["Outputs"]}
    remove_interrupted_drills(events, functions, outputs["GuardFunction"])
    table = session.resource("dynamodb", config=config).Table("personal-dev-agent-login-State-14ZPURNP9EXQW")
    before = table.get_item(Key=CONTROL_KEY, ConsistentRead=True)["Item"]
    if before.get("enabled") is not True:
        raise RuntimeError("drill_requires_active_admission")
    name = "personal-dev-agent-shutdown-drill-" + uuid.uuid4().hex[:12]
    sid = "OneShotDrill" + uuid.uuid4().hex
    when = (datetime.now(timezone.utc) + timedelta(minutes=2)).replace(second=0, microsecond=0)
    schedule = f"cron({when.minute} {when.hour} {when.day} {when.month} ? {when.year})"
    receipt = {"rule": name, "scheduled_at": when.isoformat(), "generation_before": int(before["generation"])}
    rule_created = permission_created = target_created = False
    try:
        arn = events.put_rule(Name=name, ScheduleExpression=schedule, State="DISABLED",
            Description="Owner-authorized temporary T32 shutdown verification")["RuleArn"]
        rule_created = True
        functions.add_permission(FunctionName=outputs["GuardFunction"], StatementId=sid,
            Action="lambda:InvokeFunction", Principal="events.amazonaws.com", SourceArn=arn,
            SourceAccount="145305170734")
        permission_created = True
        target = events.put_targets(Rule=name, Targets=[{"Id": "guard", "Arn":
            f"arn:aws:lambda:ap-southeast-2:145305170734:function:{outputs['GuardFunction']}",
            "Input": '{"operation":"disable"}',
            "RetryPolicy": {"MaximumRetryAttempts": 0, "MaximumEventAgeInSeconds": 60}}])
        target_created = True
        if target["FailedEntryCount"]:
            raise RuntimeError("drill_target_failed")
        events.enable_rule(Name=name)
        print(json.dumps({"phase": "scheduled", "at": when.isoformat()}), flush=True)
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            current = table.get_item(Key=CONTROL_KEY, ConsistentRead=True)["Item"]
            if current.get("enabled") is False and current["generation"] > before["generation"]:
                concurrency = {suffix: functions.get_function_concurrency(
                    FunctionName="personal-dev-agent-login-" + suffix).get("ReservedConcurrentExecutions")
                    for suffix in ("session", "jobs")}
                if all(value == 0 for value in concurrency.values()):
                    receipt.update(scheduled_disable_verified=True, generation_disabled=int(current["generation"]),
                        function_concurrency=concurrency, observed_at=datetime.now(timezone.utc).isoformat())
                    return
            time.sleep(5)
        raise RuntimeError("scheduled_disable_not_observed")
    finally:
        if target_created:
            removed = events.remove_targets(Rule=name, Ids=["guard"])
            if removed["FailedEntryCount"]:
                raise RuntimeError("drill_target_cleanup_failed")
        if rule_created:
            events.delete_rule(Name=name)
        if permission_created:
            functions.remove_permission(FunctionName=outputs["GuardFunction"], StatementId=sid)
        receipt["temporary_resources_removed"] = True
        Path("docs/evidence/t32-scheduled-disable.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print(json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
