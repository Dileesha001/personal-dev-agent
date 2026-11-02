# Offline continuous integration

`.github/workflows/offline.yml` runs the baseline and connector regression
suites on pull requests, pushes to `main`, and manual dispatch. It uses one
`windows-2025` hosted runner because the actual current-user DPAPI vault,
junction and symlink checks require Windows. GitHub's hosted Windows runners
run as administrators with UAC disabled, so these checks need no interactive
elevation in CI. See the [GitHub runner reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).

Python is pinned to 3.14.7 and uv to 0.13.4. Every action is pinned to its
verified full commit SHA, with its reviewed release tag in a comment. Dependency
installation uses `uv sync --locked --all-extras --python 3.14.7`; the committed
`uv.lock` pins package versions and hashes, including transitive dependencies.
CI fails if the lock is stale rather than resolving new versions. See
[uv's locked synchronization documentation](https://docs.astral.sh/uv/concepts/projects/sync/).

The repository token has only `contents: read`; checkout does not retain it in
Git configuration. The workflow references no repository secrets, environments,
AWS roles, OIDC or deployment commands. It uses `pull_request`, never
`pull_request_target`. Tests remove inherited service credential environment
variables, replace AWS profile files with empty temporary files and disable
metadata credentials. Local loopback servers are allowed; connector tests use
controlled transports. No private owner session is needed by CI.
The test environment also omits `AGENT_*`, `MODEL_PROVIDER` and `MODEL_NAME`.
This prevents inherited owner configuration and the hosted runner's own
`AGENT_TOOLSDIRECTORY` from changing tests. Production configuration validation
is unchanged and still rejects unknown application settings.

The strict command is:

```powershell
.\.venv\Scripts\python.exe deployment/verify_offline.py --ci
```

All four suites run even if an earlier one fails. A suite fails CI on any error,
failure, skip, expected failure, unexpected success or zero discovered tests.
Per-suite JSON receipts are written to `.setup-temp/ci-results/`. The workflow
uploads only these receipts and `.setup-temp/ci-offline.log`, including on
failure, with seven-day retention. It never uploads the complete workspace or
owner state. The job times out after twenty minutes; newer runs cancel older
runs for the same workflow/ref. Caching is disabled. Hosted Actions minutes
remain subject to the owner's GitHub plan and spending settings; this workflow
does not modify those settings or upgrade any plan.

To update dependencies, review and regenerate `uv.lock` locally, run the offline
suites, and commit the lock change. To update Python, uv or actions, change the
explicit pin and rerun CI. Resolve action release tags to their official commit
IDs before changing SHA pins. No Dependabot merge or automatic deployment is
enabled by this task.

Docker worker checks, browser/physical-device acceptance, local TLS integration,
and live AWS/GitHub/Bedrock exercises remain separately authorized integrations.
They are not triggered by PR content or a manual dispatch of this offline
workflow. Their prerequisites and evidence are in `isolated-worker.md`,
`cloud-worker.md`, `hosted-browser-jobs.md` and the T35/T36 acceptance criteria.
No runner with owner credentials should execute untrusted PR code.

For a separately approved local integration pass, install the locked extras,
start the Linux Docker engine, and run
`python -m unittest discover -s tests/integration -v`. That directory includes
real Docker execution/recovery and local TLS tests; review its prerequisites
before dispatch. Live hosting/worker probes under `deployment/verify_cloud_*.py`
use the owner's account session and can create or change resources. They require
their own exact account, funding and scope checks and never belong in this PR job.
Model activation and remote repository publication are also excluded.

Workflow syntax and expressions were checked locally with actionlint 1.7.12,
downloaded from the official release and verified against its published SHA-256
checksum. The [verified GitHub run](https://github.com/Dileesha001/personal-dev-agent/actions/runs/41393661428)
passed all 452 checks: 349 main, 64 GitHub, 32 AWS SDK and 7 Bedrock SDK tests,
with zero errors, failures or skips. Setup, locked installation, artifact upload
and cleanup steps all succeeded. This observed execution was a main push; the
PR trigger uses the same job and is configured rather than independently
observed on a PR. No merge-protection policy was changed.

The first hosted run correctly failed on a preview test because the runner's
ambient `AGENT_TOOLSDIRECTORY` collided with strict application configuration.
The reproduced fix isolates test subprocess configuration without weakening
application validation. The other three suites still ran and the failure
artifact uploaded, verifying that a failed suite cannot produce a green job.
Exact run/commit IDs, suite receipts, artifact metadata and the successful log
digest are preserved in `evidence/t34-ci.json`.
