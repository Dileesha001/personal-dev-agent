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
    unsafe = copy.deepcopy(template())
    unsafe["Resources"]["Frontend"]["Properties"]["PublicAccessBlockConfiguration"]["BlockPublicPolicy"] = False
    with tempfile.TemporaryDirectory(prefix="agent-guard-check-") as directory:
        path = Path(directory) / "unsafe.json"
        path.write_text(json.dumps(unsafe), encoding="utf-8")
        result = subprocess.run(command + [str(path)], capture_output=True, text=True)
        if result.returncode != 19 or "private_encrypted_buckets" not in result.stdout:
            raise SystemExit("Guard negative control failed; do not trust the validation result.")
    print("Guard foundation checks and unsafe-bucket negative control passed.")


if __name__ == "__main__":
    main()
