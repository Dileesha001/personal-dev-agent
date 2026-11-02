"""Run every offline suite, without discovering opt-in live integrations."""

import subprocess
import os
import sys
import tempfile
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    failed = False
    with tempfile.TemporaryDirectory(prefix="agent-offline-tests-") as temporary:
        empty = Path(temporary) / "empty-aws-config"
        empty.write_text("", encoding="utf-8")
        environment = {key: value for key, value in os.environ.items() if not key.upper().startswith(
            ("AWS_", "GH_", "GITHUB_", "OPENAI_", "ANTHROPIC_"))}
        environment.update(AWS_CONFIG_FILE=str(empty), AWS_SHARED_CREDENTIALS_FILE=str(empty),
            AWS_EC2_METADATA_DISABLED="true")
        for suite in ("tests", "tests/github", "tests/aws", "tests/bedrock"):
            result = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", suite, "-v"],
                cwd=root,
                env=environment,
                check=False,
            )
            failed |= result.returncode != 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
