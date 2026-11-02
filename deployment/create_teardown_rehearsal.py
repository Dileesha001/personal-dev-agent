"""Create empty application/worker foundations to prove exact resource removal."""
import json
import time
from pathlib import Path

from botocore.config import Config
from deployment.aws_session import setup_session
from personal_dev_agent.live.operations import funding_reason
from personal_dev_agent.live.limits import SHUTDOWN


def main():
    session = setup_session()
    config = Config(connect_timeout=3, read_timeout=15, retries={"total_max_attempts": 1})
    plan = session.client("freetier", region_name="us-east-1", config=config).get_account_plan_state()
    if funding_reason(plan, time.time()) is not None or time.time() + 3600 >= SHUTDOWN:
        raise RuntimeError("rehearsal_funding_denied")
    cf = session.client("cloudformation", config=config)
    created = []
    for suffix, source in (("app", "application"), ("worker", "cloud_worker")):
        name = "personal-dev-agent-teardown-" + suffix
        parameters = json.loads(Path(f"deployment/{source}.parameters.json").read_text())
        parameters = [entry for entry in parameters if entry["ParameterKey"] != "OwnerSubject"]
        template = Path(f"deployment/{source}.json").read_text()
        cf.validate_template(TemplateBody=template)
        result = cf.create_stack(StackName=name, TemplateBody=template, Parameters=parameters,
            Capabilities=["CAPABILITY_IAM"], Tags=[{"Key": "TeardownRehearsal", "Value": "true"}])
        created.append(result["StackId"])
        Path(".setup-temp/teardown-rehearsal-stacks.json").write_text(json.dumps(created, indent=2))
        print(json.dumps({"created": result["StackId"], "owner_enrolled": False, "workers_launched": False}), flush=True)


if __name__ == "__main__":
    main()
