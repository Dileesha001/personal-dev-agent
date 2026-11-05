"""Trusted disposable-host controller. Generated code only enters DockerWorker."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
import math
import time
from urllib.request import Request, urlopen

from personal_dev_agent.worker.docker import DockerWorker, WorkerLimits, _payload
from personal_dev_agent.live.limits import SHUTDOWN
from personal_dev_agent.worker.hosted_development import validate_manifest, run_checks as development_checks


def command(arguments, *, timeout=60):
    result = subprocess.run(arguments, capture_output=True, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError("host_control_failed")
    if len(result.stdout) > 131072 or len(result.stderr) > 131072:
        raise RuntimeError("host_output_limit")
    return result.stdout.decode("utf-8").strip()


def metadata(path, token):
    with urlopen(Request("http://169.254.169.254/latest/" + path,
            headers={"X-aws-ec2-metadata-token": token}), timeout=3) as response:
        return response.read(2048).decode().strip()


def main():
    if time.time() >= SHUTDOWN:
        raise RuntimeError("worker_expired")
    # Only the trusted host reads metadata. Containers have --network none.
    with urlopen(Request("http://169.254.169.254/latest/api/token", method="PUT",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}), timeout=3) as response:
        token = response.read(2048).decode()
    job_id = metadata("meta-data/tags/instance/AgentJobId", token)
    expected = metadata("meta-data/tags/instance/AgentPayloadSha256", token)
    instance_id = metadata("meta-data/instance-id", token)
    if (not re.fullmatch(r"[a-f0-9]{32}", job_id) or not re.fullmatch(r"[a-f0-9]{64}", expected)
            or not re.fullmatch(r"i-[a-f0-9]{8,32}", instance_id)):
        raise RuntimeError("invalid_host_job_identity")
    config = json.loads(Path("/opt/agent/host-config.json").read_text())
    bucket = config["data_bucket"]
    if not re.fullmatch(r"[a-z0-9.-]{3,63}", bucket):
        raise RuntimeError("invalid_host_bucket")
    root = Path("/opt/agent")
    input_path = root / "input.json"
    command(["aws", "s3api", "get-object", "--bucket", bucket, "--key", f"jobs/{job_id}/input.json",
             "--region", "ap-southeast-2", str(input_path)])
    raw = input_path.read_bytes()
    if len(raw) > 1048576 or hashlib.sha256(raw).hexdigest() != expected:
        raise RuntimeError("host_input_integrity_failed")
    payload = json.loads(raw)
    development = payload.get('operation') == 'hosted_development'
    deadline = SHUTDOWN
    if development:
        # The host revalidates the complete saved proposal before any code runs.
        if (set(payload) != {'operation', 'manifest', 'deadline_ms'}
                or type(payload['deadline_ms']) is not int or payload['deadline_ms'] <= time.time() * 1000
                or payload['deadline_ms'] > min(SHUTDOWN, time.time() + 900) * 1000):
            raise RuntimeError('invalid_host_deadline')
        deadline = min(SHUTDOWN, payload['deadline_ms'] / 1000)
        validate_manifest(payload['manifest'])
    else:
        if set(payload) != {"files", "operation", "entrypoint"}:
            raise RuntimeError("invalid_host_payload")
        _payload(payload["files"], payload["entrypoint"], payload["operation"])
    context = root / "deployment" / "worker"
    # FROM is digest-pinned; build steps receive no network or host credentials.
    image = command(["docker", "build", "--network", "none", "--quiet", str(context)], timeout=300)
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise RuntimeError("host_image_identity_failed")
    remaining = min(30, math.floor(deadline - time.time()))
    if remaining < 1:
        raise RuntimeError("worker_expired")
    limits = WorkerLimits(timeout_seconds=remaining)
    worker = DockerWorker(image, limits=limits)
    class Expiry:
        def is_set(self):
            return time.time() >= deadline
    started = time.monotonic()
    if development:
        result = development_checks(payload['manifest'], worker, cancel=Expiry())
    elif payload["operation"] == "python":
        result = worker.run(payload["files"], entrypoint=payload["entrypoint"], cancel=Expiry())
    elif payload["operation"] == "unittest":
        result = worker.run_checks(payload["files"], cancel=Expiry())
    else:
        raise RuntimeError("invalid_host_operation")
    receipt = {"transport": "disposable_ec2", "job_id": job_id, "instance_id": instance_id,
        "payload_sha256": expected, **({'development': result} if development else {'worker': asdict(result)}),
        "worker_step_wall_seconds": round(time.monotonic() - started, 6),
        "enforced_limits": asdict(limits)}
    encoded = json.dumps(receipt, allow_nan=False).encode()
    if len(encoded) > 2097152:
        raise RuntimeError("host_receipt_limit")
    receipt_path = root / "receipt.json"
    receipt_path.write_bytes(encoded)
    command(["aws", "s3api", "put-object", "--bucket", bucket, "--key", f"jobs/{job_id}/receipt.json",
        "--body", str(receipt_path), "--server-side-encryption", "AES256", "--region", "ap-southeast-2"])


if __name__ == "__main__":
    main()
