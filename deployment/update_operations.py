"""Publish immutable reviewed guard code and update only the owned operations stack."""
import base64
import json
from pathlib import Path

from botocore.config import Config

from deployment.aws_session import setup_session
from deployment.package_runtime import package


def main():
    digest = package(".setup-temp/runtime.zip")
    session = setup_session()
    config = Config(connect_timeout=3, read_timeout=15, retries={"total_max_attempts": 1})
    cf = session.client("cloudformation", config=config)
    stack = cf.describe_stacks(StackName="personal-dev-agent-operations")["Stacks"][0]
    if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
        raise RuntimeError("operations_stack_not_stable")
    parameters = json.loads(Path("deployment/operations.parameters.json").read_text())
    values = {entry["ParameterKey"]: entry["ParameterValue"] for entry in parameters}
    bucket = "personal-dev-agent-artifacts-runtimepackages-nckfokdcbyvv"
    if values["CodeBucket"] != bucket:
        raise RuntimeError("unexpected_code_bucket")
    s3 = session.client("s3", config=config)
    key = f"runtime/{digest}.zip"
    result = s3.put_object(Bucket=bucket, Key=key, Body=Path(".setup-temp/runtime.zip").read_bytes(),
        ServerSideEncryption="AES256", IfNoneMatch="*", ChecksumSHA256=base64.b64encode(bytes.fromhex(digest)).decode())
    for entry in parameters:
        if entry["ParameterKey"] == "CodeKey":
            entry["ParameterValue"] = key
        elif entry["ParameterKey"] == "CodeVersion":
            entry["ParameterValue"] = result["VersionId"]
    cf.validate_template(TemplateBody=Path("deployment/operations.json").read_text())
    cf.update_stack(StackName=stack["StackId"], TemplateBody=Path("deployment/operations.json").read_text(),
        Parameters=parameters, Capabilities=["CAPABILITY_IAM"])
    Path("deployment/operations.parameters.json").write_text(json.dumps(parameters, indent=2) + "\n")
    print(json.dumps({"stack_id": stack["StackId"], "code_sha256": digest, "update_submitted": True}))


if __name__ == "__main__":
    main()
