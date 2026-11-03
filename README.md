<div align="center">

# Personal Dev Agent

**Owner-controlled development. Isolated execution. Reviewable evidence.**

A single-owner developer-agent project with persistent chat, scoped connectors,
disposable workers and explicit approval boundaries.

[![Offline CI](https://github.com/Dileesha001/personal-dev-agent/actions/workflows/offline.yml/badge.svg?branch=main)](https://github.com/Dileesha001/personal-dev-agent/actions/workflows/offline.yml) [![Python 3.14.7](https://img.shields.io/badge/Python-3.14.7-3776AB?logo=python&logoColor=white)](pyproject.toml) [![454 verified checks](https://img.shields.io/badge/Verified_checks-454-2ea44f)](docs/evidence/t35-completion.json) [![Chat mode: offline mock](https://img.shields.io/badge/Chat_mode-offline_mock-8250df)](docs/hosted-browser-jobs.md)

[Quick start](#quick-start) · [Capabilities](#capabilities) · [Architecture](#architecture) · [Verification](#verification) · [Documentation](#documentation)

</div>

> **Current milestone: T01–T35 complete for their documented scopes.**
> [T35 acceptance](docs/acceptance-jobs.md) passed the live-model fix-to-draft-PR
> workflow, required failure scenarios, 454 strict offline checks and 23 real
> Docker/HTTPS integrations. The approved model-generated fix is draft PR #4.
> Hosted chat remains offline mock; automatic hosted live execution and physical
> device release checks remain limitations. T36 recovery/teardown and T37 guide
> work are next.

## Capabilities

| Area | What is implemented | Guide |
| --- | --- | --- |
| **Owner workspace** | HTTPS login with Cognito MFA, saved conversations, job progress, cancellation and reconnect | [Hosted browser jobs](docs/hosted-browser-jobs.md) |
| **Controlled actions** | Exact-plan review, approve/reject/revoke decisions, expiry and single-use dispatch boundaries | [Approval workflow](docs/approvals.md) |
| **Isolated development** | Disposable Docker checks, bounded artifacts, durable job receipts and recovery | [Development workflow](docs/controlled-development.md) |
| **Cloud workers** | Explicit owner-dispatched EC2/Docker checks, isolation, cancellation and verified cleanup | [Cloud worker](docs/cloud-worker.md) |
| **Scoped GitHub access** | Selected-repository reads and a separate reviewed branch/draft-PR publication interface | [Reads](docs/github-reads.md) · [Publication](docs/github-publication-live.md) |
| **AWS controls** | Infrastructure as code, separate roles, funding admission, alerts, emergency disable and scheduled shutdown | [Hosting](docs/hosting-infrastructure.md) · [Operations](docs/operational-controls.md) |
| **Automated verification** | Pinned Windows CI, credential-isolated offline suites, strict no-skip results and saved artifacts | [Continuous integration](docs/continuous-integration.md) |

These capabilities have distinct authorization and acceptance scopes. A browser
approval for a simulated action does not authorize a real repository or cloud write.

## Quick start

The commands below use **Windows PowerShell** and the verified **Python 3.14.7**
runtime. CI pins **uv 0.13.4**. Run commands from the repository root.

### 1. Set up and try the CLI

```powershell
uv sync --locked --python 3.14.7
.\.venv\Scripts\python.exe -m personal_dev_agent --message "Hello"
```

The basic mock CLI needs no third-party runtime packages. If uv is unavailable,
create the environment with `python -m venv .venv` using Python 3.14.7.
Virtual-environment activation is optional.

### 2. Open the local browser workspace

First follow [owner login setup](docs/owner-authentication.md) to generate and
store a random `AGENT_OWNER_SECRET` of at least 32 characters in your local
terminal. Then start the preview:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --web
```

Open **http://127.0.0.1:8765** and sign in with the local owner secret.
The preview binds to loopback. The separately deployed
[hosted workspace](https://d342p3wbtny2ux.cloudfront.net/) uses owner-only
Cognito login and MFA; it is not a public sign-up service.

### 3. Explore saved work

```powershell
# List saved conversations
.\.venv\Scripts\python.exe -m personal_dev_agent --history

# Read one bounded workspace file
.\.venv\Scripts\python.exe -m personal_dev_agent --read-workspace README.md

# View evidence for a saved job; replace JOB_ID with its identifier
.\.venv\Scripts\python.exe -m personal_dev_agent --report JOB_ID
```

Local CLI/browser history is stored in ignored `data/agent.sqlite3`. Hosted
history uses the separate cloud state store. See [persistence](docs/persistence.md)
for retention, retry, recovery and deletion behavior.

## Architecture

The hosted chat path and explicit worker path are separate:

```mermaid
flowchart LR
    Owner[Owner browser] --> Auth[Cognito MFA]
    Auth --> Web[CloudFront HTTPS workspace]
    Web --> API[Authenticated Lambda API]
    API <--> State[(DynamoDB conversations and jobs)]
    API --> Queue[SQS job references]
    Queue --> Consumer[Offline mock consumer]
    Consumer --> State

    CLI[Explicit owner controller] --> Host[Disposable EC2 host]
    Host --> Docker[Isolated Docker checks]
    Docker --> Evidence[Bounded artifacts and receipts]
```

The worker runs generated-code checks without container network access or host
mounts, as a non-root user, with resource/time/output limits. The controller
verifies instance, disk and interface cleanup. API, consumer and worker roles
remain separate. [Deployment and teardown](docs/deployment-and-teardown.md)
records the infrastructure inputs, outputs and exact-resource removal process.

## Verification

**Verified on 3 November 2026:** the strict Windows administrator run passed **454 tests**
with **zero failures, errors or skips**.

| Suite | Passing checks |
| --- | ---: |
| Main offline behavior and boundaries | 351 |
| GitHub authorization and publication fake transports | 64 |
| AWS SDK controlled responses | 32 |
| Bedrock SDK controlled responses | 7 |
| **Total** | **454** |

[T35 completion evidence](docs/evidence/t35-completion.json) also records five
live-model cases, 23 real Docker/HTTPS integrations, Chrome acceptance and the
approved model-generated draft PR. The earlier hosted CI run below passed 452
tests before T35 added two revocation-verifier regression tests.

[View the verified run](https://github.com/Dileesha001/personal-dev-agent/actions/runs/41393661428)
· [Coverage map](docs/automated-coverage.md)
· [Saved CI evidence](docs/evidence/t34-ci.json)

To reproduce strict verification:

```powershell
uv sync --locked --all-extras --python 3.14.7
.\.venv\Scripts\python.exe deployment/verify_offline.py --ci
```

Full verification requires Windows symlink privileges and current-user DPAPI
access. CI runs on a hosted Windows administrator session. All four suites run
even after a failure; skips, expected failures and empty suites fail strict CI.
No live account credentials are required. Docker, browser/device, local TLS and
live-service integration checks are separate from this offline job.

## Execution and cost boundaries

- **Chat stays mock-only.** `MODEL_PROVIDER=mock` and `MODEL_NAME=offline-mock`
  are the supported browser/CLI settings. Configuration flags cannot enable
  live models, generated-code execution or repository writes.
- **Real operations use explicit owner interfaces.** GitHub publication is
  restricted to reviewed plans and the selected sandbox repository. Worker
  dispatch is separate from automatic chat tools.
- **Live model evaluation is separate.** A bounded Bedrock coding pilot was
  evaluated; live execution was disabled afterward. See
  [usage controls and evaluation](docs/live-usage-and-evaluation.md).
- **Funding admission is not a billing cap.** The agent uses the verified
  separate AWS account. Storage, logs, requests and network charges require
  their own accounting; execution shutdown can retain billable data.
  See [operational limits](docs/operational-controls.md).

Secrets belong outside Git, job payloads and generated-code containers.
[Credential handling](docs/credentials.md), [role separation](docs/runtime-permissions.md)
and [validated configuration](docs/configuration.md) describe the boundaries.
The existing Greenfield workload remains outside this project's scope.

## Project layout

```text
personal_dev_agent/
  agent/               Orchestration, service and evidence reports
  web/                 Browser workspace, authentication and API adapters
  state/               Persistence, approvals, retention and redaction
  policy/              Workspace and authorization boundaries
  worker/              Isolated execution and durable worker lifecycle
  github/              Scoped authentication, reads and publication
  aws/                 Bounded AWS inspection and infrastructure review
  live/                Explicit live usage and operational controls
  adapters/models/     Shared provider contract and model adapters
  telegram_receiver/   Unused legacy scaffold; outside product scope
.github/workflows/     Offline CI
deployment/            Infrastructure, packaging, verification and teardown
tests/                 Offline suites and separate opt-in integrations
docs/                  Operating guides, decisions and verification evidence
pyproject.toml         Python requirement and optional dependency declarations
uv.lock                Exact dependency versions and distribution hashes
```

## Documentation

| Start here | Development and operations |
| --- | --- |
| [Completion checklist](docs/task-list.md) | [Controlled development](docs/controlled-development.md) |
| [Development roadmap](docs/development-roadmap.md) | [Durable jobs and recovery](docs/development-recovery.md) |
| [Owner authentication](docs/hosted-login.md) | [Isolated Docker worker](docs/isolated-worker.md) |
| [Browser jobs and reconnect](docs/browser-jobs.md) | [Deployment and teardown](docs/deployment-and-teardown.md) |
| [Evidence-based reports](docs/results.md) | [Shutdown, alerts and costs](docs/operational-controls.md) |
| [Workspace reader](docs/workspace-reader.md) | [CI and dependency pins](docs/continuous-integration.md) |

## Next milestones

| Task | Remaining release work |
| --- | --- |
| **T35 — complete** | Live-model repository-to-draft-PR acceptance and failure scenarios verified; see [evidence](docs/acceptance-jobs.md) |
| **T36** | Owner-data backup/restore, interruption recovery, revocation, rollback and full recovery/teardown acceptance |
| **T37** | Final operating guide, troubleshooting and release documentation |

The [completion checklist](docs/task-list.md) is the source of truth for each
task's scope and evidence. Milestone completion does not imply a finished release.
