"""Temporary, account-pinned owner setup session; never print credentials."""
import json
import subprocess


def setup_session():
    import boto3
    from botocore.config import Config
    result = subprocess.run(["aws", "configure", "export-credentials", "--profile", "personal-dev-agent-setup",
        "--region", "ap-southeast-2", "--format", "process"], capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise RuntimeError("temporary_setup_credentials_unavailable")
    credentials = json.loads(result.stdout)
    session = boto3.Session(region_name="ap-southeast-2", aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"], aws_session_token=credentials["SessionToken"])
    if session.client("sts", config=Config(connect_timeout=3, read_timeout=5,
            retries={"total_max_attempts": 3, "mode": "standard"})).get_caller_identity()["Account"] != "145305170734":
        raise RuntimeError("unexpected_setup_account")
    return session
