"""Read back final owned service health without reading conversations or tokens."""
import argparse
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from botocore.config import Config
from deployment.aws_session import setup_session
from personal_dev_agent.live.cloud_admission import admitted, CONTROL_KEY


def http_status(url):
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=Path("docs/evidence/t28-final-hosted-health.json"))
    args = parser.parse_args()
    session = setup_session()
    config = Config(connect_timeout=3, read_timeout=8, retries={"total_max_attempts": 3, "mode": "standard"})
    cf = session.client("cloudformation", config=config)
    stacks = {}
    for name in ("login", "worker", "operations", "alerts", "artifacts"):
        result = cf.describe_stacks(StackName="personal-dev-agent-" + name)["Stacks"][0]
        if result["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
            raise RuntimeError("owned_stack_not_healthy")
        stacks[name] = result
    ops = {entry["OutputKey"]: entry["OutputValue"] for entry in stacks["operations"]["Outputs"]}
    events = session.client("events", config=config)
    rules = {key: events.describe_rule(Name=ops[key])["State"] for key in ("PeriodicRule", "ExpiryRule")}
    table = session.resource("dynamodb", config=config).Table("personal-dev-agent-login-State-14ZPURNP9EXQW")
    ready = admitted(table)
    current = table.get_item(Key=CONTROL_KEY, ConsistentRead=True)["Item"]
    lambdas = session.client("lambda", config=config)
    concurrency = {suffix: lambdas.get_function_concurrency(FunctionName="personal-dev-agent-login-" + suffix).get(
        "ReservedConcurrentExecutions", "unreserved") for suffix in ("session", "jobs")}
    instances = session.client("ec2", config=config).describe_instances(Filters=[
        {"Name": "tag:AgentStackId", "Values": [stacks["worker"]["StackId"]]},
        {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped", "shutting-down"]}])
    active = [item["InstanceId"] for group in instances["Reservations"] for item in group["Instances"]]
    origin = "https://d342p3wbtny2ux.cloudfront.net"
    page, private = http_status(origin + "/"), http_status(origin + "/api/history")
    if not ready or any(value != "ENABLED" for value in rules.values()) or active or any(
            value == 0 for value in concurrency.values()) or page != 200 or private != 401:
        raise RuntimeError("hosted_health_verification_failed")
    receipt = {"observed_at": datetime.now(timezone.utc).isoformat(), "account_id": "145305170734",
        "region": "ap-southeast-2", "stack_statuses": {name: stack["StackStatus"] for name, stack in stacks.items()},
        "admitted": ready, "generation": int(current["generation"]), "rules": rules,
        "function_concurrency": concurrency, "active_owned_workers": active,
        "https_page_status": page, "anonymous_history_status": private, "live_model_enabled": False}
    args.report.write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
