"""Scheduled hosted admission and cleanup controls; never enables execution."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import os
import re
import time

from .audit import emit_event
from .cloud_admission import CONTROL_KEY, valid_generation
from .cloud_shutdown import shutdown
from .limits import SHUTDOWN


def funding_reason(plan, now):
    if not math.isfinite(now) or now >= SHUTDOWN:
        return "expiry_shutdown"
    try:
        expiry = plan["accountPlanExpirationDate"].timestamp()
        remaining = float(plan["accountPlanRemainingCredits"]["amount"])
        if (plan["accountId"] != "145305170734" or plan["accountPlanType"] != "FREE"
                or plan["accountPlanStatus"] != "ACTIVE" or not math.isfinite(remaining)
                or remaining < 1 or not math.isfinite(expiry) or now >= min(expiry, SHUTDOWN)):
            return "funding_unavailable"
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return "funding_unavailable"
    return None


def check(event, clients, config, *, clock=time.time):
    if not isinstance(event, dict) or set(event) - {"operation"} or event.get("operation", "check") not in {"check", "disable", "expiry"}:
        raise ValueError("invalid_operational_request")
    if clients["sts"].get_caller_identity().get("Account") != "145305170734":
        raise ValueError("operational_account_mismatch")
    now = clock()
    try:
        plan = clients["funding"].get_account_plan_state()
        reason = funding_reason(plan, now)
    except Exception:
        plan, reason = {}, "funding_unavailable"
    if event.get("operation") == "disable":
        reason = "owner_emergency"
    elif event.get("operation") == "expiry":
        if now < SHUTDOWN - 60:
            raise ValueError("expiry_not_due")
        reason = "expiry_shutdown"
    try:
        previous = clients["table"].get_item(Key=CONTROL_KEY, ConsistentRead=True).get("Item")
    except Exception:
        previous = None
        reason = reason or "control_unavailable"
    if previous is None:
        reason = reason or "control_missing"
    elif previous.get("enabled") is not True:
        reason = reason or "already_disabled"
    elif not valid_generation(previous.get("generation")):
        reason = reason or "control_invalid"
    errors = []
    if reason is None:
        refreshed = {**previous, "funding_observed_at": Decimal(str(now)),
            "funding_valid_until": Decimal(str(min(plan["accountPlanExpirationDate"].timestamp(), SHUTDOWN))),
            "account_id": "145305170734", "reason": "funding_verified"}
        try:
            clients["table"].put_item(Item=refreshed,
                ConditionExpression="#generation = :generation AND #enabled = :enabled",
                ExpressionAttributeNames={"#generation": "generation", "#enabled": "enabled"},
                ExpressionAttributeValues={":generation": previous["generation"], ":enabled": True})
            result = {"status": "ready", "funding_checked": True, "live_model_enabled": False}
            emit_event("operational_check", result)
            return result
        except Exception:
            reason = "control_refresh_failed"
    changed = previous is None or previous.get("enabled") is True
    if changed:
        try:
            clients["table"].update_item(Key=CONTROL_KEY,
                UpdateExpression="SET #enabled = :disabled, #reason = :reason, #disabled = :now, #account = :account ADD #generation :one",
                ExpressionAttributeNames={"#enabled": "enabled", "#reason": "reason", "#disabled": "disabled_at",
                    "#account": "account_id", "#generation": "generation"},
                ExpressionAttributeValues={":disabled": False, ":reason": reason, ":now": Decimal(str(now)),
                    ":account": "145305170734", ":one": 1})
        except Exception:
            errors.append("control_write_unconfirmed")
    function_receipt = None
    try:
        function_receipt = shutdown(config["functions"], clients["lambda"],
            stack_id=config["application_stack_id"], now=now, deadline=SHUTDOWN, emergency=True)
    except Exception:
        errors.append("function_disable_unconfirmed")
    worker_ids = []
    try:
        paginator = clients["ec2"].get_paginator("describe_instances")
        pages = paginator.paginate(Filters=[
            {"Name": "tag:AgentStackId", "Values": [config["worker_stack_id"]]},
            {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped", "shutting-down"]}],
            PaginationConfig={"PageSize": 100, "MaxItems": 200})
        for page in pages:
            for reservation in page.get("Reservations", []):
                for instance in reservation.get("Instances", []):
                    tags = {tag["Key"]: tag["Value"] for tag in instance.get("Tags", [])}
                    if (tags.get("AgentStackId") == config["worker_stack_id"]
                            and tags.get("aws:ec2launchtemplate:id") == config["worker_template_id"]
                            and re.fullmatch(r"[a-f0-9]{32}", tags.get("AgentJobId", ""))
                            and re.fullmatch(r"i-[a-f0-9]{8,32}", instance.get("InstanceId", ""))):
                        worker_ids.append(instance["InstanceId"])
                    else:
                        errors.append("worker_ownership_mismatch")
        if worker_ids:
            clients["ec2"].terminate_instances(InstanceIds=worker_ids)
    except Exception:
        errors.append("worker_stop_unconfirmed")
    result = {"status": "disabled" if not errors else "disable_uncertain", "reason": reason,
        "function_receipt": function_receipt, "worker_termination_requested": worker_ids,
        "worker_cleanup_confirmed": False, "errors": errors, "retained_data_deleted": False}
    emit_event("operational_disable", result)
    if changed:
        clients["sns"].publish(TopicArn=config["topic_arn"], Subject="Personal agent operational disable",
            Message=json.dumps({"status": result["status"], "reason": reason,
                "worker_termination_requests": len(worker_ids), "errors": errors}))
    return result


_runtime_clients = None


def runtime_clients():
    global _runtime_clients
    if _runtime_clients is not None:
        return _runtime_clients
    import boto3
    from botocore.config import Config
    session = boto3.Session(region_name="ap-southeast-2")
    bounded = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1})
    reads = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 3, "mode": "standard"})
    clients = {"sts": session.client("sts", config=reads),
        "funding": session.client("freetier", region_name="us-east-1", config=reads),
        "lambda": session.client("lambda", config=bounded), "ec2": session.client("ec2", config=bounded),
        "sns": session.client("sns", config=bounded),
        "table": session.resource("dynamodb", config=bounded).Table(os.environ["STATE_TABLE"])}
    _runtime_clients = clients
    return clients


def handler(event, context):
    clients = runtime_clients()
    config = {"functions": json.loads(os.environ["FUNCTION_ARNS_JSON"]),
        "application_stack_id": os.environ["APPLICATION_STACK_ID"], "worker_stack_id": os.environ["WORKER_STACK_ID"],
        "worker_template_id": os.environ["WORKER_TEMPLATE_ID"], "topic_arn": os.environ["ALERT_TOPIC_ARN"]}
    result = check(event, clients, config)
    if result.get("errors"):
        raise RuntimeError("operational_actions_unconfirmed")
    return result
