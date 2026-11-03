"""Repeatable T35 boundary scenarios; simulated connectors are never live acceptance."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


CASES = {
    "owner_rejection": "test_github_live_publication.PublicationTests.test_pending_rejected_revoked_expired_and_wrong_digest_refuse_before_network",
    "cancellation": "test_github_live_publication.PublicationTests.test_durable_worker_cancellation_invalidates_approval",
    "worker_failure": "test_development.DevelopmentTests.test_failed_baseline_and_final_keep_logs_and_never_make_commit",
    "revoked_credentials": "test_github_reads.RepositoryReadTests.test_revoked_private_missing_and_rate_limit_errors_are_safe",
    "expired_sessions": "test_owner_auth.OwnerAuthenticationTests.test_login_logout_replay_and_expiry",
    "exhausted_quota": "test_live_limits.LimitsTests.test_output_job_daily_cost_and_iteration_limits_before_provider",
    "credit_expiry_shutdown": "test_live_limits.LimitsTests.test_kill_switch_expiry_shutdown_and_funding_staleness_prevent_dispatch",
    "hosted_credit_expiry_shutdown": "test_cloud_shutdown.CloudShutdownTests.test_expiry_disables_and_confirms_exact_function",
    "publication_workflow": "test_github_live_publication.PublicationTests.test_happy_path_creates_exact_tree_commit_unused_branch_and_draft_pr",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    results = []
    with tempfile.TemporaryDirectory(prefix="agent-acceptance-") as temporary:
        empty = Path(temporary) / "empty-aws-config"
        empty.write_text("", encoding="utf-8")
        environment = {key: value for key, value in os.environ.items()
            if not key.upper().startswith(("AWS_", "GH_", "GITHUB_", "OPENAI_", "ANTHROPIC_", "AGENT_"))
            and key.upper() not in {"MODEL_PROVIDER", "MODEL_NAME"}}
        environment.update(AWS_CONFIG_FILE=str(empty), AWS_SHARED_CREDENTIALS_FILE=str(empty),
            AWS_EC2_METADATA_DISABLED="true",
            PYTHONPATH=os.pathsep.join(str(root / path) for path in ("", "tests", "tests/github")))
        for name, test in CASES.items():
            try:
                run = subprocess.run([sys.executable, "-m", "unittest", test, "-v"],
                    cwd=root, env=environment, capture_output=True, text=True, timeout=60)
                output = run.stdout + run.stderr
                passed = (run.returncode == 0 and "Ran 1 test" in output
                    and "\nOK\n" in output and "skipped" not in output.lower())
                results.append(dict(scenario=name, test=test, mode="SIMULATION",
                    passed=passed, exit_code=run.returncode, output=output[-12000:]))
            except subprocess.TimeoutExpired:
                results.append(dict(scenario=name, test=test, mode="SIMULATION",
                    passed=False, error="scenario_timeout"))
    report = dict(task="T35", recorded_at=datetime.now(timezone.utc).isoformat(),
        scope="Offline boundary scenarios with controlled transports; no live publication or paid calls",
        boundary_scenarios_passed=all(item["passed"] for item in results),
        live_release_acceptance="not_verified", results=results)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, indent=2))
    return int(not report["boundary_scenarios_passed"])


if __name__ == "__main__":
    raise SystemExit(main())
