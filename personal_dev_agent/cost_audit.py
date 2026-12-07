"""Final zero-cost guardrail audit verifying no paid keys, live gates, EC2, or paid deps."""
from collections.abc import Mapping
import json
import os
from pathlib import Path
import re
import tomllib

from personal_dev_agent.config import ConfigurationError, load_settings
from personal_dev_agent.copilot import CopilotError, select_local_worker


_PAID_ENV_KEYS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
)
_SECRET_LITERAL_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9_.-]{20,}|github_pat_[A-Za-z0-9_]{20,})"
)


def run_cost_audit(
    repo_root: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict:
    """Verify zero-cost local invariants without reading secrets or calling network APIs."""
    root = Path(__file__).resolve().parents[1] if repo_root is None else Path(repo_root).resolve()
    env = os.environ if environ is None else environ
    checks: dict[str, dict] = {}

    # 1. Default settings stay offline mock with all cloud/mutation gates disabled
    defaults = load_settings({}, base_directory=root)
    checks["defaults_zero_cost"] = {
        "ok": (
            defaults.model_provider == "mock"
            and defaults.model_name == "offline-mock"
            and defaults.live_model_enabled is False
            and defaults.mutations_enabled is False
            and defaults.worker_enabled is False
        ),
        "provider": defaults.model_provider,
    }

    # 2. Paid/cloud model providers and live flags fail closed
    blocked_cases = (
        {"MODEL_PROVIDER": "openai"},
        {"MODEL_PROVIDER": "bedrock"},
        {"MODEL_PROVIDER": "aws"},
        {"MODEL_PROVIDER": "anthropic"},
        {"OPENAI_ALLOW_PAID": "1"},
        {"AGENT_ENABLE_LIVE_MODEL": "1"},
    )
    blocked_ok = True
    for case in blocked_cases:
        try:
            load_settings(case, base_directory=root)
            blocked_ok = False
        except ConfigurationError:
            pass
    checks["paid_providers_blocked"] = {"ok": blocked_ok, "cases_checked": len(blocked_cases)}

    # 3. EC2 / cloud worker selection is permanently disabled
    ec2_blocked = False
    try:
        select_local_worker("ec2")
    except CopilotError as error:
        ec2_blocked = str(error) == "ec2_worker_disabled"
    checks["ec2_worker_blocked"] = {"ok": ec2_blocked}

    # 4. Tracked .env.example contains zero real secrets or active paid/live flags
    env_example = root / ".env.example"
    env_example_ok = False
    if env_example.is_file():
        text = env_example.read_text(encoding="utf-8")
        has_secret = bool(_SECRET_LITERAL_RE.search(text))
        active_lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        active_paid = any(
            line.startswith(("OPENAI_ALLOW_PAID=1", "AGENT_ENABLE_LIVE_MODEL=1", "OPENAI_API_KEY=", "AWS_"))
            for line in active_lines
        )
        env_example_ok = (not has_secret) and (not active_paid)
    checks["env_example_clean"] = {"ok": env_example_ok}

    # 5. Core runtime package dependencies remain zero (`dependencies = []`)
    pyproject = root / "pyproject.toml"
    core_deps_ok = False
    if pyproject.is_file():
        parsed = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        deps = (parsed.get("project") or {}).get("dependencies")
        core_deps_ok = isinstance(deps, list) and len(deps) == 0
    checks["core_dependencies_zero"] = {"ok": core_deps_ok}

    # 6. Current environment has no active paid API keys or live enable gates
    present_paid = [key for key in _PAID_ENV_KEYS if str(env.get(key, "")).strip()]
    live_enabled = [
        key for key in ("OPENAI_ALLOW_PAID", "AGENT_ENABLE_LIVE_MODEL") if str(env.get(key, "")).strip() == "1"
    ]
    checks["environment_paid_keys_absent"] = {
        "ok": (not present_paid) and (not live_enabled),
        "found_keys": present_paid + live_enabled,
    }

    overall_ok = all(item["ok"] for item in checks.values())
    return {
        "ok": overall_ok,
        "cost": "INR 0 / $0",
        "checks": checks,
    }


def main(argv=None) -> int:
    _ = argv
    report = run_cost_audit()
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
