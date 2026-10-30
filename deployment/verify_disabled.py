"""Observe hardware admission denial during an owner-authorized shutdown drill."""
import json
from pathlib import Path

from deployment.aws_session import setup_session
from personal_dev_agent.live.cloud_admission import CONTROL_KEY


def main():
    from botocore.config import Config
    session = setup_session()
    config = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1})
    table = session.resource("dynamodb", config=config).Table("personal-dev-agent-login-State-14ZPURNP9EXQW")
    control = table.get_item(Key=CONTROL_KEY, ConsistentRead=True)["Item"]
    if control.get("enabled") is not False:
        raise RuntimeError("admission_is_not_disabled")
    client = session.client("lambda", config=config)
    observed = {}
    for suffix in ("session", "jobs"):
        name = "personal-dev-agent-login-" + suffix
        value = client.get_function_concurrency(FunctionName=name).get("ReservedConcurrentExecutions")
        if value != 0:
            raise RuntimeError("function_not_disabled")
        observed[name] = value
    blocked = False
    try:
        response = client.invoke(FunctionName="personal-dev-agent-login-session", Payload=b"{}")
        response["Payload"].close()
    except client.exceptions.TooManyRequestsException:
        blocked = True
    if not blocked:
        raise RuntimeError("direct_invocation_was_not_blocked")
    evidence = {"admission_enabled": False, "generation": int(control["generation"]),
                "reserved_concurrency": observed, "direct_owner_invocation_blocked": True}
    Path(".setup-temp/operations-disabled-observation.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
