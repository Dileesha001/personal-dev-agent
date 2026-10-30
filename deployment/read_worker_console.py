"""Read filtered bootstrap diagnostics, without exporting credentials to output."""
import argparse
import base64
import json
import re
import subprocess


def main():
    import boto3
    from botocore.config import Config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance_id")
    args = parser.parse_args()
    if not re.fullmatch(r"i-[a-f0-9]{8,32}", args.instance_id):
        raise SystemExit("Invalid instance ID")
    result = subprocess.run(["aws", "configure", "export-credentials", "--profile", "personal-dev-agent-setup",
        "--region", "ap-southeast-2", "--format", "process"], capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise SystemExit("Temporary setup credentials unavailable")
    credentials = json.loads(result.stdout)
    session = boto3.Session(region_name="ap-southeast-2", aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"], aws_session_token=credentials["SessionToken"])
    config = Config(connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 3, "mode": "standard"})
    if session.client("sts", config=config).get_caller_identity()["Account"] != "145305170734":
        raise SystemExit("Unexpected account")
    ec2 = session.client("ec2", config=config)
    instance = ec2.describe_instances(InstanceIds=[args.instance_id])["Reservations"][0]["Instances"][0]
    tags = {tag["Key"]: tag["Value"] for tag in instance.get("Tags", [])}
    if not tags.get("AgentStackId", "").startswith("arn:aws:cloudformation:ap-southeast-2:145305170734:stack/personal-dev-agent-worker/"):
        raise SystemExit("Unowned instance")
    text = ec2.get_console_output(InstanceId=args.instance_id, Latest=True).get("Output", "")
    compact = re.sub(r"\s+", "", text)
    if compact and re.fullmatch(r"[A-Za-z0-9+/=]+", compact):
        try:
            text = base64.b64decode(compact, validate=True).decode("utf-8", errors="replace")
        except ValueError:
            pass
    lines = [line for line in text.splitlines() if re.search(
        r"error|failed|traceback|installed|complete|no match|docker|python3.14|cloud-init", line, re.I)]
    print(json.dumps({"console_characters": len(text), "diagnostics": lines[-20:]}, ensure_ascii=True))


if __name__ == "__main__":
    main()
