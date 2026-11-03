"""Explicit T36 live recovery drill in the pinned agent account.

Read production conversations into a current-user DPAPI archive, restore locally
and into a disposable table, prove CloudFormation rollback, remove that exact
restored item with a version/digest condition, then use exact-stack teardown.
No production mutation, inference, worker launch or identity change is performed.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from botocore.config import Config
from boto3.dynamodb.conditions import Attr

from deployment.aws_session import setup_session
from deployment.teardown import Teardown, digest, snapshot
from personal_dev_agent.github.vault import protect
from personal_dev_agent.live.operations import funding_reason
from personal_dev_agent.state.backup import export_state, restore_cloud, restore_local
from personal_dev_agent.state.cloud import CloudStateStore, runtime_table
from personal_dev_agent.state.store import StateStore


def wait_stack(cf, stack_id, wanted, *, seconds=480):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        status = cf.describe_stacks(StackName=stack_id)["Stacks"][0]["StackStatus"]
        if status == wanted:
            return status
        if status.endswith("FAILED") or (status.endswith("COMPLETE") and not status.endswith("CLEANUP_COMPLETE")
                and status != "UPDATE_COMPLETE"):
            raise RuntimeError("recovery_stack_unexpected_status:" + status)
        time.sleep(4)
    raise RuntimeError("recovery_stack_wait_expired")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--resume", type=Path, help="Resume observation/cleanup of a recorded rolled-back drill")
    parser.add_argument("--report", type=Path, default=Path("docs/evidence/t36-live-recovery.json"))
    args = parser.parse_args()
    if not args.run:
        print("Read production state; DPAPI backup; disposable DynamoDB restore/rollback/teardown. "
              "Use --run for the credit-funded drill. No production resources are deleted.")
        return
    session = setup_session()
    options = Config(connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 1})
    cf = session.client("cloudformation", config=options)
    funding = session.client("freetier", region_name="us-east-1", config=options).get_account_plan_state()
    if funding_reason(funding, time.time()) is not None:
        raise RuntimeError("recovery_funding_denied")
    production = cf.describe_stacks(StackName="personal-dev-agent-login")["Stacks"][0]
    if not production["StackId"].startswith(
            "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/personal-dev-agent-login/"):
        raise RuntimeError("recovery_source_stack_mismatch")
    owner = next(p["ParameterValue"] for p in production["Parameters"] if p["ParameterKey"] == "OwnerSubject")
    physical = cf.describe_stack_resource(StackName=production["StackId"], LogicalResourceId="State")["StackResourceDetail"]["PhysicalResourceId"]
    source_table = runtime_table(session, physical)
    key = {"pk": "owner#" + owner, "sk": "state#v1"}
    original = source_table.get_item(Key=key, ConsistentRead=True)["Item"]
    directory = args.resume or Path(".setup-temp") / ("t36-recovery-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
    if directory.resolve().parent != Path(".setup-temp").resolve() or not directory.name.startswith("t36-recovery-"):
        raise RuntimeError("recovery_directory_mismatch")
    backup = directory / "conversations.dpapi"
    if args.resume:
        encrypted = backup.read_bytes()
    else:
        archive = export_state(CloudStateStore(source_table, owner_id=owner))
        directory.mkdir()
        encrypted = protect(archive)
        with backup.open("xb") as stream:
            stream.write(encrypted)
    decrypted = protect(backup.read_bytes(), decrypt=True)
    if not args.resume:
        restore_local(decrypted, directory / "restored.sqlite3", owner_id=owner)
    local = StateStore(directory / "restored.sqlite3", owner_id=owner)
    local_history = local.history()
    template = {"AWSTemplateFormatVersion": "2010-09-09", "Resources": {"State": {
        "Type": "AWS::DynamoDB::Table", "DeletionPolicy": "Retain", "Properties": {
            "BillingMode": "PAY_PER_REQUEST", "AttributeDefinitions": [
                {"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}],
            "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}]}}}}
    name = "personal-dev-agent-recovery-" + directory.name.removeprefix("t36-recovery-")
    if args.resume:
        stack_id = json.loads((directory / "stack.json").read_text())["stack_id"]
        if not stack_id.startswith("arn:aws:cloudformation:ap-southeast-2:145305170734:stack/" + name + "/"):
            raise RuntimeError("recovery_resume_stack_mismatch")
        wait_stack(cf, stack_id, "UPDATE_ROLLBACK_COMPLETE")
    else:
        result = cf.create_stack(StackName=name, TemplateBody=json.dumps(template),
            Tags=[{"Key": "RecoveryRehearsal", "Value": "T36"}])
        stack_id = result["StackId"]
        (directory / "stack.json").write_text(json.dumps({"stack_id": stack_id}))
        print(json.dumps({"phase": "recovery_stack_created", "stack_id": stack_id}), flush=True)
        wait_stack(cf, stack_id, "CREATE_COMPLETE")
    destination = cf.describe_stack_resource(StackName=stack_id, LogicalResourceId="State")["StackResourceDetail"]["PhysicalResourceId"]
    table = runtime_table(session, destination)
    if not args.resume:
        restore_cloud(decrypted, table, owner_id=owner)
    restored = table.get_item(Key=key, ConsistentRead=True)["Item"]
    cloud = CloudStateStore(table, owner_id=owner)
    if cloud.history() != local_history:
        raise RuntimeError("recovery_history_mismatch")
    # Rejected overwrite must leave the exact restored image/version unchanged.
    try:
        restore_cloud(decrypted, table, owner_id=owner)
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        overwrite_denied = True
    else:
        raise RuntimeError("recovery_overwrite_not_denied")
    invalid = json.loads(json.dumps(template))
    invalid["Resources"]["RollbackProbe"] = {"Type": "AWS::Logs::LogGroup",
        "Properties": {"LogGroupName": "/personal-dev-agent/" + name, "RetentionInDays": 2}}
    if not args.resume:
        cf.update_stack(StackName=stack_id, TemplateBody=json.dumps(invalid))
        print(json.dumps({"phase": "rollback_probe_submitted"}), flush=True)
        wait_stack(cf, stack_id, "UPDATE_ROLLBACK_COMPLETE")
    current = table.get_item(Key=key, ConsistentRead=True)["Item"]
    if current != restored:
        raise RuntimeError("rollback_changed_restored_state")
    runner = Teardown(session)
    plan = snapshot(runner.readers["cloudformation"], stack_id)
    try:
        runner.preflight(plan)
    except RuntimeError as error:
        if str(error) != "nonempty_retained_resource_requires_export_decision":
            raise
        nonempty_denied = True
    else:
        raise RuntimeError("recovery_nonempty_teardown_not_denied")
    # Only data created by this drill, after exact readback. Any drift stops deletion.
    table.delete_item(Key=key, ConditionExpression=Attr("version").eq(restored["version"])
        & Attr("digest").eq(restored["digest"]))
    runner.preflight(plan)
    (directory / "teardown-plan.json").write_text(json.dumps(plan, indent=2))
    removal = runner.apply(plan)
    after = source_table.get_item(Key=key, ConsistentRead=True)["Item"]
    if after != original or after["digest"] != json.loads(decrypted)["sha256"]:
        raise RuntimeError("production_state_changed_during_drill")
    receipt = {"observed_at": datetime.now(timezone.utc).isoformat(), "account_id": "145305170734",
        "region": "ap-southeast-2", "source": "real hosted owner conversation state",
        "archive_encryption": "Windows current-user DPAPI", "archive_sha256": hashlib.sha256(encrypted).hexdigest(),
        "private_archive": str(backup), "local_restore": True, "cloud_restore_matches_local": True,
        "conversations": len(local_history), "overwrite_denied": overwrite_denied,
        "rollback_status": "UPDATE_ROLLBACK_COMPLETE", "rollback_preserved_state": True,
        "nonempty_teardown_denied": nonempty_denied, "production_state_unchanged": True,
        "production_matches_backup_digest": True,
        "teardown_plan_sha256": digest(plan), "removal": removal,
        "scope": "Disposable state stack only; existing production hosting and identity retained"}
    args.report.write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
