"""Explicit local CLI validation, including rejection of a deliberately unsafe fixture."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from hosting import template


def main():
    guard = shutil.which("cfn-guard")
    if not guard:
        raise SystemExit("Install approved cfn-guard before running security validation.")
    root = Path(__file__).resolve().parent
    command = [guard, "validate", "--rules", str(root / "hosting.guard"),
               "--output-format", "json", "--data"]
    subprocess.run(command + [str(root / "hosting.foundation.json")], check=True)
    unsafe_bucket = copy.deepcopy(template())
    unsafe_bucket["Resources"]["Frontend"]["Properties"]["PublicAccessBlockConfiguration"]["BlockPublicPolicy"] = False
    unsafe_role = copy.deepcopy(template())
    del unsafe_role["Resources"]["WorkerRole"]["Properties"]["PermissionsBoundary"]
    with tempfile.TemporaryDirectory(prefix="agent-guard-check-") as directory:
        path = Path(directory) / "unsafe.json"
        for unsafe, expected_rule in ((unsafe_bucket, "private_encrypted_buckets"),
                                      (unsafe_role, "bounded_service_roles")):
            path.write_text(json.dumps(unsafe), encoding="utf-8")
            result = subprocess.run(command + [str(path)], capture_output=True, text=True)
            if result.returncode != 19 or expected_rule not in result.stdout:
                raise SystemExit("Guard negative control failed; do not trust the validation result.")
    print("Guard checks and unsafe-bucket/missing-worker-boundary negative controls passed.")


if __name__ == "__main__":
    main()
