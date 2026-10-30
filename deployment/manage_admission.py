"""Owner-only activation, status and exact restoration after operational drills."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import time
import re
from contextlib import contextmanager

from deployment.aws_session import setup_session
from personal_dev_agent.live.cloud_admission import CONTROL_KEY, admitted, valid_generation
from personal_dev_agent.live.limits import SHUTDOWN
from personal_dev_agent.live.operations import funding_reason


def configuration_digest(configuration):
    selected = {name: configuration.get(name) for name in
        ("CodeSha256", "Role", "Runtime", "Handler", "Timeout", "MemorySize", "Environment")}
    return hashlib.sha256(json.dumps(selected, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@contextmanager
def paused_guard(session):
    """Drain bounded scheduled invocations so an old stop cannot race restoration."""
    from botocore.config import Config
    options = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1})
    plan = session.client("freetier", region_name="us-east-1", config=options).get_account_plan_state()
    now = time.time()
    if funding_reason(plan, now) is not None or now + 900 >= min(plan["accountPlanExpirationDate"].timestamp(), SHUTDOWN):
        raise RuntimeError("funding_admission_denied")
    stack = session.client("cloudformation", config=options).describe_stacks(StackName="personal-dev-agent-operations")["Stacks"][0]
    if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
        raise RuntimeError("operational_stack_not_stable")
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}
    events = session.client("events", config=options)
    rule = outputs["PeriodicRule"]
    previously_enabled = events.describe_rule(Name=rule)["State"] == "ENABLED"
    if previously_enabled:
        events.disable_rule(Name=rule)
    try:
        print(json.dumps({"phase": "draining_scheduled_guard", "maximum_queued_event_age_seconds": 60}), flush=True)
        deadline = time.monotonic() + 65
        while time.monotonic() < deadline:
            time.sleep(min(5, max(0, deadline - time.monotonic())))
        client = session.client("lambda", config=Config(connect_timeout=3, read_timeout=125,
            retries={"total_max_attempts": 1}))
        deadline = time.monotonic() + 130
        while True:
            try:
                response = client.invoke(FunctionName=outputs["GuardFunction"], InvocationType="RequestResponse",
                    Payload=b'{"operation":"check"}')
                break
            except client.exceptions.TooManyRequestsException:
                if time.monotonic() >= deadline:
                    raise RuntimeError("guard_drain_unconfirmed") from None
                time.sleep(3)
        try:
            body = response["Payload"].read(65537)
        finally:
            response["Payload"].close()
        if len(body) > 65536 or response.get("FunctionError") or json.loads(body).get("status") != "disabled":
            raise RuntimeError("guard_drain_unconfirmed")
        yield
    finally:
        if previously_enabled:
            events.enable_rule(Name=rule)


def main():
    from botocore.config import Config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("initialize", "status", "capture", "restore", "refresh"))
    parser.add_argument("--capture", type=Path, default=Path(".setup-temp/operations-before-disable.json"))
    parser.add_argument("--expected-generation", type=int)
    args = parser.parse_args()
    session = setup_session()
    if args.operation == "restore":
        if args.expected_generation is None or not args.capture.is_file():
            raise RuntimeError("restore_requires_captured_configuration_and_generation")
        with paused_guard(session):
            return perform(session, args)
    return perform(session, args)


def perform(session, args):
    from botocore.config import Config
    options = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1})
    cf = session.client("cloudformation", config=options)
    stack = cf.describe_stacks(StackName="personal-dev-agent-login")["Stacks"][0]
    if args.operation in {"capture", "restore"} and stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
        raise RuntimeError("application_stack_not_stable")
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}
    table = session.resource("dynamodb", config=options).Table(outputs["StateTable"])
    current = table.get_item(Key=CONTROL_KEY, ConsistentRead=True).get("Item")
    if args.operation == "status":
        print(json.dumps({"admitted": admitted(table), "control": current}, default=str, indent=2))
        return
    functions = [f"arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-login-{suffix}"
                 for suffix in ("session", "jobs")]
    client = session.client("lambda", config=options)
    if args.operation == "capture":
        if not admitted(table):
            raise RuntimeError("capture_requires_active_admission")
        recorded = []
        for arn in functions:
            if client.list_tags(Resource=arn).get("Tags", {}).get("AgentStackId") != stack["StackId"]:
                raise RuntimeError("function_ownership_mismatch")
            recorded.append({"arn": arn, "configuration_digest": configuration_digest(client.get_function_configuration(FunctionName=arn)),
                "reserved_concurrency": client.get_function_concurrency(FunctionName=arn).get("ReservedConcurrentExecutions")})
        args.capture.parent.mkdir(parents=True, exist_ok=True)
        args.capture.write_text(json.dumps({"stack_id": stack["StackId"], "functions": recorded}, indent=2), encoding="utf-8")
        print("Operational drill configuration captured")
        return
    plan = session.client("freetier", region_name="us-east-1", config=options).get_account_plan_state()
    now = time.time()
    expiry = min(plan["accountPlanExpirationDate"].timestamp(), SHUTDOWN)
    if funding_reason(plan, now) is not None or now + 900 >= expiry:
        raise RuntimeError("funding_admission_denied")
    if args.operation == "refresh":
        if current is None or current.get("enabled") is not True or not valid_generation(current.get("generation")):
            raise RuntimeError("refresh_cannot_enable_admission")
        generation = current["generation"]
        condition = {"ConditionExpression": "#generation = :expected AND #enabled = :active",
            "ExpressionAttributeNames": {"#generation": "generation", "#enabled": "enabled"},
            "ExpressionAttributeValues": {":expected": generation, ":active": True}}
    elif args.operation == "initialize":
        if current is not None:
            raise RuntimeError("admission_already_initialized")
        generation = 1
        condition = {"ConditionExpression": "attribute_not_exists(pk)"}
    else:
        if (current is None or current.get("enabled") is not False or args.expected_generation is None
                or current["generation"] != args.expected_generation):
            raise RuntimeError("restore_generation_mismatch")
        capture = json.loads(args.capture.read_text(encoding="utf-8"))
        if capture["stack_id"] != stack["StackId"] or {entry["arn"] for entry in capture["functions"]} != set(functions):
            raise RuntimeError("restore_scope_mismatch")
        for entry in capture["functions"]:
            arn = entry["arn"]
            if (client.list_tags(Resource=arn).get("Tags", {}).get("AgentStackId") != stack["StackId"]
                    or configuration_digest(client.get_function_configuration(FunctionName=arn)) != entry["configuration_digest"]):
                raise RuntimeError("restore_configuration_drift")
            value = entry["reserved_concurrency"]
            if value is not None and (type(value) is not int or not 0 <= value <= 1000):
                raise RuntimeError("invalid_restore_concurrency")
        for entry in capture["functions"]:
            if entry["reserved_concurrency"] is None:
                client.delete_function_concurrency(FunctionName=entry["arn"])
            else:
                client.put_function_concurrency(FunctionName=entry["arn"], ReservedConcurrentExecutions=entry["reserved_concurrency"])
        generation = args.expected_generation + 1
        condition = {"ConditionExpression": "#generation = :expected AND #enabled = :disabled",
            "ExpressionAttributeNames": {"#generation": "generation", "#enabled": "enabled"},
            "ExpressionAttributeValues": {":expected": args.expected_generation, ":disabled": False}}
    item = {**CONTROL_KEY, "enabled": True, "generation": generation, "account_id": "145305170734",
        "funding_observed_at": Decimal(str(now)), "funding_valid_until": Decimal(str(expiry)),
        "reason": {"initialize": "owner_activation", "restore": "owner_restore", "refresh": "owner_refresh"}[args.operation]}
    table.put_item(Item=item, **condition)
    print(json.dumps({"admitted": admitted(table), "generation": int(generation)}))


def cli():
    try:
        main()
    except Exception as error:
        reason = str(error) if type(error) is RuntimeError and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", str(error)) else type(error).__name__
        raise SystemExit("Admission operation failed: " + reason) from None


if __name__ == "__main__":
    cli()
