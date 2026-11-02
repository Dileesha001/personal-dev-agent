"""Finalize historical worker journals after fresh read-only cleanup verification."""
import hashlib
import json
from pathlib import Path

from botocore.config import Config
from botocore.exceptions import ClientError
from deployment.aws_session import setup_session
from personal_dev_agent.worker.cloud import Ec2Lifecycle
from personal_dev_agent.worker.cloud_journal import DynamoWorkerJournal


def main():
    session = setup_session()
    options = Config(connect_timeout=3, read_timeout=8, retries={"total_max_attempts": 3, "mode": "standard"})
    ec2 = session.client("ec2", config=options)
    journal = DynamoWorkerJournal(session.resource("dynamodb", config=options).Table(
        "personal-dev-agent-login-State-14ZPURNP9EXQW"), owner="b98e04b8-d061-7094-dbf3-54fd889ecf53")
    results = []
    for name in ("t28-cloud-worker.json", "t28-cloud-worker-cancellation.json", "t28-cloud-worker-artifacts.json",
                 "t28-cloud-worker-attempt1.json", "t32-emergency-worker.json"):
        evidence = json.loads((Path("docs/evidence") / name).read_text())
        if evidence.get("cleanup_confirmed") is not True:
            raise RuntimeError("historical_cleanup_not_confirmed")
        job = evidence["job_id"]
        lifecycle = Ec2Lifecycle(ec2, session.client("sts", config=options), journal,
            template_id=evidence["template_id"], version=evidence["template_version"],
            stack_id=evidence["stack_id"], admission=lambda: False)
        record = journal.read(job)
        if (record["payload_sha256"] != evidence["payload_sha256"] or
                record["binding"] != lifecycle.binding(evidence["payload_sha256"]) or
                record.get("instance_id") != evidence["instance_id"]):
            raise RuntimeError("historical_worker_identity_mismatch")
        try:
            observed = ec2.describe_instances(InstanceIds=[evidence["instance_id"]])
            present = [item for reservation in observed["Reservations"] for item in reservation["Instances"]]
        except ClientError as error:
            if error.response["Error"]["Code"] != "InvalidInstanceID.NotFound":
                raise
            present = []
        # EC2 ages out terminated instance records. Exact-ID absence is accepted
        # only alongside the bound durable launch record and prior cleanup receipt.
        if present and lifecycle.inspect(job)["State"]["Name"] != "terminated":
            raise RuntimeError("historical_worker_not_terminated")
        filters = [{"Name": "tag:AgentJobId", "Values": [job]},
            {"Name": "tag:AgentStackId", "Values": [evidence["stack_id"]]}]
        if ec2.describe_volumes(Filters=filters)["Volumes"] or ec2.describe_network_interfaces(Filters=filters)["NetworkInterfaces"]:
            raise RuntimeError("historical_worker_resources_remain")
        status = ("cancelled" if evidence.get("active_host_cancellation_verified") else
            "completed" if evidence.get("execution_verified") else "failed")
        checksum = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        journal.finish(job, instance_id=evidence["instance_id"], status=status,
            receipt_sha256=checksum, cleanup_confirmed=True)
        results.append({"job_id": job, "state": status, "receipt_sha256": checksum,
            "fresh_cleanup_verified": True, "instance_observation": "terminated" if present else "absent",
            "execution_replayed": False})
    Path("docs/evidence/t28-worker-journal-finalization.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({"finalized": len(results), "execution_replayed": False}))


if __name__ == "__main__":
    main()
