"""Explicit bounded isolated cloud-worker rehearsal with finally cleanup."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

from personal_dev_agent.live.limits import SHUTDOWN
from personal_dev_agent.state.cloud import runtime_table
from personal_dev_agent.worker.cloud import Ec2Lifecycle
from personal_dev_agent.worker.cloud_journal import DynamoWorkerJournal
from personal_dev_agent.worker.docker import _payload
from personal_dev_agent.live.cloud_admission import admitted as runtime_admitted


PROGRAM = '''import os, socket
assert os.getuid() != 0
assert not any(k.startswith('AWS_') for k in os.environ)
assert not os.path.exists('/var/run/docker.sock')
assert not os.path.exists('/opt/agent/input.json')
try:
    socket.create_connection(('169.254.169.254', 80), timeout=1)
except OSError:
    pass
else:
    raise AssertionError('metadata network access must be denied')
print('cloud-worker-isolation-ok')
'''


def main():
    import boto3
    from botocore.config import Config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=Path(".setup-temp/cloud-worker-acceptance.json"))
    parser.add_argument("--input", type=Path, help="Reviewed JSON manifest: files, operation and entrypoint")
    parser.add_argument("--cancel-after-running", action="store_true", help="Verify cancellation of an active disposable host")
    parser.add_argument("--external-guard", action="store_true", help="Use the deployed operational guard for the cancellation drill")
    args = parser.parse_args()
    if args.external_guard and not args.cancel_after_running:
        raise SystemExit("External guard verification requires the cancellation drill")
    manifest = {"operation": "python", "entrypoint": "main.py", "files": {"main.py": PROGRAM}}
    if args.input is not None:
        source = args.input.read_bytes()
        if len(source) > 1048576:
            raise SystemExit("Worker input exceeds limit")
        manifest = json.loads(source)
        if (not isinstance(manifest, dict) or set(manifest) != {"files", "operation", "entrypoint"}
                or manifest["operation"] not in {"python", "unittest"}):
            raise SystemExit("Invalid worker manifest")
        _payload(manifest["files"], manifest["entrypoint"], manifest["operation"])
    exported = subprocess.run(["aws", "configure", "export-credentials", "--profile",
        "personal-dev-agent-setup", "--region", "ap-southeast-2", "--format", "process"], capture_output=True, text=True, timeout=15)
    if exported.returncode:
        raise SystemExit("Temporary setup credentials unavailable")
    credentials = json.loads(exported.stdout)
    session = boto3.Session(region_name="ap-southeast-2", aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"], aws_session_token=credentials["SessionToken"])
    config = Config(connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 1})
    read_config = Config(connect_timeout=3, read_timeout=10,
                         retries={"total_max_attempts": 3, "mode": "standard"})
    sts = session.client("sts", config=read_config)
    if sts.get_caller_identity()["Account"] != "145305170734":
        raise SystemExit("Unexpected account")
    cf = session.client("cloudformation", config=config)
    stack = cf.describe_stacks(StackName="personal-dev-agent-worker")["Stacks"][0]
    if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
        raise SystemExit("Worker infrastructure not ready")
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}
    ec2 = session.client("ec2", config=config)
    ec2_reader = session.client("ec2", config=read_config)
    s3 = session.client("s3", config=config)
    s3_reader = session.client("s3", config=read_config)
    funding = session.client("freetier", region_name="us-east-1", config=config)
    table = runtime_table(session, "personal-dev-agent-login-State-14ZPURNP9EXQW")

    def admitted():
        plan = funding.get_account_plan_state()
        now = datetime.now(timezone.utc).timestamp()
        expiry = plan["accountPlanExpirationDate"].timestamp()
        return (plan["accountId"] == "145305170734" and plan["accountPlanType"] == "FREE"
            and plan["accountPlanStatus"] == "ACTIVE"
            and float(plan["accountPlanRemainingCredits"]["amount"]) >= 1
            and now + 900 < min(expiry, SHUTDOWN) and runtime_admitted(table))

    if not admitted():
        raise SystemExit("Worker funding admission denied")
    journal = DynamoWorkerJournal(table, owner="b98e04b8-d061-7094-dbf3-54fd889ecf53")
    lifecycle = Ec2Lifecycle(ec2, sts, journal, template_id=outputs["TemplateId"],
        version=outputs["TemplateVersion"], stack_id=stack["StackId"], admission=admitted, reader=ec2_reader)
    job_id = uuid.uuid4().hex
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(payload).hexdigest()
    s3.put_object(Bucket=outputs["DataBucket"], Key=f"jobs/{job_id}/input.json", Body=payload,
                  ServerSideEncryption="AES256", IfNoneMatch="*")
    journal.prepare(job_id, binding=lifecycle.binding(digest), payload_sha256=digest)
    evidence = {"job_id": job_id, "payload_sha256": digest, "mode": "isolated_cloud",
                "stack_id": stack["StackId"], "template_id": outputs["TemplateId"],
                "template_version": outputs["TemplateVersion"], "rehearsal_allowance_usd": 1,
                "cleanup_confirmed": False}
    instance_id = None
    try:
        instance_id = lifecycle.launch(job_id, digest)
        evidence["instance_id"] = instance_id
        print(json.dumps({"phase": "launched", "job_id": job_id, "instance_id": instance_id}), flush=True)
        if args.cancel_after_running:
            running_deadline = time.monotonic() + 120
            while time.monotonic() < running_deadline:
                if lifecycle.inspect(job_id)["State"]["Name"] == "running":
                    evidence["active_host_cancellation_requested"] = True
                    break
                time.sleep(3)
            else:
                raise RuntimeError("Worker did not become running before cancellation check")
            if args.external_guard:
                guard = session.client("lambda", config=Config(connect_timeout=3, read_timeout=125,
                    retries={"total_max_attempts": 1}))
                invoke_deadline = time.monotonic() + 130
                while True:
                    try:
                        response = guard.invoke(FunctionName="personal-dev-agent-operations-guard",
                            InvocationType="RequestResponse", Payload=b'{"operation":"disable"}')
                        break
                    except guard.exceptions.TooManyRequestsException:
                        if time.monotonic() >= invoke_deadline:
                            raise RuntimeError("Operational guard unavailable") from None
                        time.sleep(3)
                try:
                    raw = response["Payload"].read(65537)
                finally:
                    response["Payload"].close()
                if len(raw) > 65536 or response.get("FunctionError"):
                    raise RuntimeError("Operational guard invocation failed")
                receipt = json.loads(raw)
                evidence["operational_guard_receipt"] = receipt
                if (receipt.get("status") != "disabled" or receipt.get("errors")
                        or instance_id not in receipt.get("worker_termination_requested", [])):
                    raise RuntimeError("Operational guard did not stop the owned worker")
                evidence["external_guard_termination_requested"] = True
            return
        deadline = time.monotonic() + 720
        next_progress = 0
        while time.monotonic() < deadline:
            try:
                response = s3_reader.get_object(Bucket=outputs["DataBucket"], Key=f"jobs/{job_id}/receipt.json")
            except s3.exceptions.NoSuchKey:
                response = None
            if response:
                try:
                    if response["ContentLength"] > 2097152:
                        raise RuntimeError("Worker receipt exceeds limit")
                    raw = response["Body"].read(2097153)
                    if len(raw) > 2097152:
                        raise RuntimeError("Worker receipt exceeds limit")
                finally:
                    response["Body"].close()
                receipt = json.loads(raw)
                if (receipt["job_id"] != job_id or receipt["instance_id"] != instance_id
                        or receipt["payload_sha256"] != digest):
                    raise RuntimeError("Worker receipt identity mismatch")
                evidence["receipt"] = receipt
                break
            observed = lifecycle.inspect(job_id)
            if observed["State"]["Name"] == "terminated":
                raise RuntimeError("Worker terminated before producing a receipt")
            if time.monotonic() >= next_progress:
                print(json.dumps({"phase": "waiting_for_receipt", "state": observed["State"]["Name"]}), flush=True)
                next_progress = time.monotonic() + 30
            time.sleep(5)
        else:
            raise RuntimeError("Worker rehearsal deadline exceeded")
        worker = evidence["receipt"]["worker"]
        if (worker["status"] != "completed" or worker["cleanup_confirmed"] is not True
                or (args.input is None and (worker["exit_code"] != 0
                    or "cloud-worker-isolation-ok" not in worker["stdout"]))):
            raise RuntimeError("Worker isolation acceptance failed")
        if manifest["operation"] == "unittest" and (
                worker.get("artifact_error") is not None or worker.get("files_json") is None):
            raise RuntimeError("Worker artifacts unavailable")
        evidence["execution_verified"] = True
    except BaseException as error:
        evidence["failure_type"] = type(error).__name__
        raise
    finally:
        try:
            if instance_id is None:
                instance_id = lifecycle.reconcile(job_id)
            observed = lifecycle.inspect(job_id)
            if not evidence.get("external_guard_termination_requested"):
                lifecycle.cancel(job_id)
            cleanup_deadline = time.monotonic() + 90
            while time.monotonic() < cleanup_deadline:
                if lifecycle.inspect(job_id)["State"]["Name"] == "terminated":
                    filters = [{"Name": "tag:AgentJobId", "Values": [job_id]},
                               {"Name": "tag:AgentStackId", "Values": [stack["StackId"]]}]
                    remaining_volumes = ec2.describe_volumes(Filters=filters)["Volumes"]
                    remaining_interfaces = ec2.describe_network_interfaces(Filters=filters)["NetworkInterfaces"]
                    if not remaining_volumes and not remaining_interfaces:
                        evidence["cleanup_confirmed"] = True
                        break
                time.sleep(5)
        finally:
            args.evidence.parent.mkdir(parents=True, exist_ok=True)
            if evidence.get("active_host_cancellation_requested") and evidence["cleanup_confirmed"]:
                evidence["active_host_cancellation_verified"] = True
                evidence["generated_code_execution_prevented"] = "not claimed; cancellation may race completion"
                if evidence.get("external_guard_termination_requested"):
                    evidence["external_guard_cancellation_verified"] = True
            if evidence["cleanup_confirmed"]:
                receipt_digest = hashlib.sha256(json.dumps(evidence, sort_keys=True,
                    separators=(",", ":")).encode()).hexdigest()
                status = ("cancelled" if evidence.get("active_host_cancellation_verified") else
                    "completed" if evidence.get("execution_verified") else "failed")
                try:
                    journal.finish(job_id, instance_id=instance_id, status=status,
                        receipt_sha256=receipt_digest, cleanup_confirmed=True)
                    evidence["journal_final_state"] = status
                    evidence["journal_receipt_sha256"] = receipt_digest
                except Exception as error:
                    # Preserve cleanup evidence even when the terminal CAS fails.
                    evidence["journal_finalization_error"] = type(error).__name__
            args.evidence.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"job_id": job_id, "execution_verified": evidence.get("execution_verified", False),
                              "cleanup_confirmed": evidence["cleanup_confirmed"]}), flush=True)
        if not evidence["cleanup_confirmed"]:
            raise RuntimeError("Worker cleanup not confirmed")
        if evidence.get("journal_finalization_error"):
            raise RuntimeError("Worker journal finalization not confirmed")
    if args.input is not None and evidence["receipt"]["worker"]["exit_code"] != 0:
        raise SystemExit(1)


def cli():
    try:
        main()
    except Exception as error:
        raise SystemExit("Worker rehearsal failed: " + type(error).__name__) from None


if __name__ == "__main__":
    cli()
