# T33 automated coverage verification

2 November 2026 final verification passed all 448 tests with zero failures,
errors or skips and process exit code 0:

| Suite | Passed |
| --- | ---: |
| Main offline | 345 |
| GitHub fake transports and real local encryption | 64 |
| AWS SDK controlled responses | 32 |
| Bedrock SDK controlled responses | 7 |

The final log is `.setup-temp/t33-elevated-final.log`. Its SHA-256 digest and
the changed test/runner source digests are saved in
[`evidence/t33-offline-coverage.json`](evidence/t33-offline-coverage.json).

Run all ordinary offline suites from the repository root:

```powershell
.\.venv\Scripts\python.exe deployment/verify_offline.py
```

The runner executes each suite even when an earlier suite fails, and returns
failure if any suite fails. Child processes omit inherited AWS, GH/GitHub,
OpenAI and Anthropic environment settings. Empty temporary AWS config and
credentials files replace the user's profile files, and metadata credential
lookup is disabled. These controls do not block loopback networking used by
HTTP tests. Docker, browser, local TLS and live account checks remain separate
opt-in integrations. No live credentials are required.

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
| Hosted admission races | `tests/test_cloud_jobs.py`: disabled before persistence, disabled between persistence/send, disabled at consumption; verify no send/model dispatch or replay |
| Offline verification integrity | `tests/test_offline_verification.py`: all suites run after a failure, credential environment removed, empty AWS profile files, metadata disabled |

The action-review suite imports its API fixture as a module so unittest does
not rediscover the imported API TestCase. The API suite still runs in its own
module; removing that accidental duplication does not remove behavioral checks.

Windows verification requires symlink creation privilege for the real workspace
and owned-checkout link tests. The real current-user DPAPI roundtrip also needs
execution outside the filesystem sandbox. The earlier ordinary run exposed
these environment constraints; the final elevated run exercises the actual
filesystem and encryption boundaries. Tests are not weakened or skipped to
produce a passing result. Exact final counts, log digest and process exit status
are recorded in `evidence/t33-offline-coverage.json`.

The GitHub publication suite uses fake transports despite its filename. AWS and
Bedrock SDK suites use controlled SDK responses, not deployed services. No
Docker or live account integration is rerun as part of this task. Existing T28
and T32 live evidence remains separate. This behavioral coverage review does
not claim a line-coverage percentage or complete release acceptance.

T34 subsequently added four strict CI-reporter regression tests. The hosted
Windows workflow passed all 452 tests with zero skips; see
[continuous integration](continuous-integration.md) and
[`evidence/t34-ci.json`](evidence/t34-ci.json). T35 added two regressions ensuring
the live revocation verifier accepts only remote 401 denial, never transport
failure or a still-usable token. Its final strict administrator run passed all
454 checks without skips. [T35 acceptance](acceptance-jobs.md) records live
model/publication and real Docker/browser results separately. T36 backup/restore
retains its own criteria.
