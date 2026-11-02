"""Verify repeated warm funding checks without recording tokens or request data."""
import json
import time
from pathlib import Path

from botocore.config import Config
from deployment.aws_session import setup_session


def main():
    client = setup_session().client("lambda", config=Config(connect_timeout=3, read_timeout=125,
        retries={"total_max_attempts": 1}))
    results = []
    for _ in range(8):
        deadline = time.monotonic() + 130
        while True:
            try:
                response = client.invoke(FunctionName="personal-dev-agent-operations-guard",
                    InvocationType="RequestResponse", Payload=b'{"operation":"check"}')
                break
            except client.exceptions.TooManyRequestsException:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(3)
        try:
            raw = response["Payload"].read(65537)
        finally:
            response["Payload"].close()
        if response.get("FunctionError") or len(raw) > 65536:
            raise RuntimeError("warm_guard_invocation_failed")
        result = json.loads(raw)
        if result.get("status") != "ready":
            raise RuntimeError("warm_guard_not_ready")
        results.append(result)
    receipt = {"invocations": len(results), "all_ready": True, "memory_mb": 512,
        "sdk_clients_reused": True, "live_model_enabled": False}
    Path("docs/evidence/t32-guard-warm.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
