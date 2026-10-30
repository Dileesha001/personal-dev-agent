"""Explicit owner acceptance of a synthetic offline job through the real queue."""
import argparse
import json
from pathlib import Path
import time
import uuid
import subprocess

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.state.cloud import CloudStateStore, runtime_table
from personal_dev_agent.web.cloud_jobs import CloudBrowserJobs
from personal_dev_agent.live.cloud_admission import admitted


def main():
    import boto3
    from botocore.config import Config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", required=True)
    parser.add_argument("--queue-url", required=True)
    parser.add_argument("--owner-subject", required=True)
    parser.add_argument("--evidence", type=Path, default=Path(".setup-temp/cloud-job-acceptance.json"))
    args = parser.parse_args()
    if not args.queue_url.startswith("https://sqs.ap-southeast-2.amazonaws.com/145305170734/"):
        raise SystemExit("Unexpected queue account or region")
    # The CLI supports browser-login credentials even when this optional SDK
    # installation lacks the CRT login provider. Capture, never print or save.
    exported = subprocess.run(["aws", "configure", "export-credentials", "--profile",
        "personal-dev-agent-setup", "--region", "ap-southeast-2", "--format", "process"], capture_output=True,
        text=True, timeout=15, check=False)
    if exported.returncode:
        raise SystemExit("Temporary setup credentials unavailable")
    credentials = json.loads(exported.stdout)
    session = boto3.Session(region_name="ap-southeast-2",
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"])
    table = runtime_table(session, args.table)
    if not admitted(table):
        raise SystemExit("Hosted execution admission denied")
    store = CloudStateStore(table, owner_id=args.owner_subject)
    service = AgentService(Settings(workspace=Path.cwd()), store)
    queue = session.client("sqs", config=Config(connect_timeout=3, read_timeout=5,
        retries={"total_max_attempts": 1}))
    controller = CloudBrowserJobs(service, queue, args.queue_url)
    request_id = "hosted-acceptance-" + uuid.uuid4().hex
    job = controller.submit("Hosted offline acceptance check", request_id=request_id)
    evidence = {"job_id": job["id"], "request_id": request_id, "mode": "offline",
                "source": "real DynamoDB and SQS with Lambda consumer", "initial_status": job["status"]}
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        saved = store.get_job(job["id"])
        if saved["status"] not in {"queued", "running"}:
            break
        time.sleep(2)
    else:
        saved = store.get_job(job["id"])
    evidence["final_status"] = saved["status"]
    reopened = CloudStateStore(table, owner_id=args.owner_subject)
    evidence["reconnect_same_job"] = reopened.find_request(request_id)["id"] == job["id"]
    repeated = controller.submit("Hosted offline acceptance check", request_id=request_id)
    evidence["retry_same_job"] = repeated["id"] == job["id"]
    evidence["retry_same_snapshot"] = repeated["snapshot"] == saved["snapshot"]
    queue.send_message(QueueUrl=args.queue_url, MessageBody=json.dumps({"job_id": job["id"]}))
    time.sleep(4)
    after_duplicate = store.get_job(job["id"])
    evidence["duplicate_delivery_unchanged"] = (after_duplicate["updated_at"] == saved["updated_at"]
        and after_duplicate["snapshot"] == saved["snapshot"])
    cancelled, _ = service.queue_browser_job("Hosted queued cancellation check",
        request_id="hosted-cancel-" + uuid.uuid4().hex)
    store.request_cancel(cancelled["id"])
    queue.send_message(QueueUrl=args.queue_url, MessageBody=json.dumps({"job_id": cancelled["id"]}))
    time.sleep(4)
    evidence["cancel_before_delivery_status"] = store.get_job(cancelled["id"])["status"]
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2))
    if (saved["status"] != "completed" or not evidence["reconnect_same_job"]
            or not evidence["retry_same_job"] or not evidence["retry_same_snapshot"]
            or not evidence["duplicate_delivery_unchanged"]
            or evidence["cancel_before_delivery_status"] != "cancelled"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
