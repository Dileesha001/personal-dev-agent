# T33 automated coverage verification

Run all ordinary offline suites from the repository root:

```powershell
.\.venv\Scripts\python.exe deployment/verify_offline.py
```

The runner executes each suite even when an earlier suite fails, and returns
failure if any suite fails. Docker, browser, local TLS and live account checks
remain separate opt-in integrations. No live credentials are required.

Existing behavioral coverage maps to the T33 requirements:

| Requirement | Coverage |
| --- | --- |
| Loop limits and invalid calls | `tests/test_loop.py`, `tests/test_live_limits.py` |
| Approval bypass and replay | `tests/test_approvals.py`, `tests/test_action_review.py` |
| Persistence recovery | `tests/test_state.py`, `tests/test_development_journal.py`, `tests/test_durable_development.py` |
| Worker isolation | `tests/test_worker.py`, opt-in `tests/integration/test_worker_docker.py` |
| Connector authorization | `tests/github/test_github_reads.py`, `tests/test_aws_reads.py` |
| Duplicate writes | `tests/github/test_github_live_publication.py`, `tests/test_infrastructure_review.py` |
| Provider failures | `tests/test_bedrock.py`, `tests/bedrock/test_sdk_transport.py` |
| Secret redaction | `tests/test_state.py`, `tests/github/test_github_auth.py` |

30 October 2026 verification: GitHub 64/64 passed outside the sandbox
(the sandbox blocks current-user DPAPI encryption); AWS SDK 24/24 passed;
Bedrock SDK 7/7 passed. Logs are in `.setup-temp/t33-*-verification.log`.
These are offline fake-transport checks, including the publication suite despite
its filename. They do not establish hosted deployment or release acceptance.

The main suite ran 308 tests: 306 passed, one errored and one skipped. Both
remaining checks require Windows symlink creation privileges (WinError 1314),
so this run is not a complete passing verification. T33 remains unchecked
pending verification of those real filesystem boundaries in that run.

Follow-up: the 29 workspace/development-journal tests were rerun via Windows
UAC elevation and the Python process exit code was captured as 0. This resolves
the two privilege-limited checks. The operational health and live-limit suites
subsequently passed all 19 tests. No Docker integration was rerun in this pass.

T28 remains incomplete as documented in `hosting-infrastructure.md`. T32 still
requires operational control integration and verification. Neither task may be
checked complete based on this coverage inventory.
