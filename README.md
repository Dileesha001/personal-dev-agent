<div align="center">

# Personal Dev Agent

**Owner-controlled development. Isolated execution. Reviewable evidence.**

A single-owner developer-agent project with persistent chat, scoped connectors,
disposable workers and explicit approval boundaries.

[![Offline CI](https://github.com/Dileesha001/personal-dev-agent/actions/workflows/offline.yml/badge.svg?branch=main)](https://github.com/Dileesha001/personal-dev-agent/actions/workflows/offline.yml) [![Python 3.14.7](https://img.shields.io/badge/Python-3.14.7-3776AB?logo=python&logoColor=white)](pyproject.toml) [![465 verified checks](https://img.shields.io/badge/Verified_checks-465-2ea44f)](docs/evidence/t36-completion.json) [![Chat mode: offline mock](https://img.shields.io/badge/Chat_mode-offline_mock-8250df)](docs/hosted-browser-jobs.md)

[Quick start](#quick-start) · [Capabilities](#capabilities) · [Architecture](#architecture) · [Verification](#verification) · [Documentation](#documentation)

</div>

> **JARVIS Local Edition (v1.0 — P0–P8, ₹0 / $0):** Local-first Ollama brain,
> 29 policy-gated tools, FTS5/vector memory, Windows voice sidecar, streaming orb UI,
> proactive scheduler & morning briefings, and local host/Docker Dev Copilot.
> Zero paid APIs, zero AWS resources, owner approval preserved on every risky action.
> See [JARVIS Operating Guide](docs/jarvis-operating-guide.md) or run `.\start-jarvis.ps1`.

> **Current milestone: T01–T37 complete for their documented scopes.**
> [T35 acceptance](docs/acceptance-jobs.md) verified the live-model fix-to-draft-PR
> workflow and failure scenarios. [T36 recovery](docs/recovery-and-teardown.md)
> verified encrypted backup/restore of seven hosted conversations, revocation,
> worker recovery, rollback and disposable-stack removal. All 465 strict offline
> checks passed. [The operating guide](docs/operating-guide.md) covers daily use
> and shutdown. T41 adds verified explicit funded text chat, currently disabled;
> mock remains the default. Hosted worker/publication integration,
> physical-device acceptance and other [release limits](docs/development-roadmap.md)
> remain open. Production owner data and hosting remain intact.

## Capabilities

| Area | What is implemented | Guide |
| --- | --- | --- |
| **Owner workspace** | HTTPS login with Cognito MFA, saved conversations, job progress, cancellation and reconnect | [Hosted browser jobs](docs/hosted-browser-jobs.md) |
| **Controlled actions** | Exact-plan review, approve/reject/revoke decisions, expiry and single-use dispatch boundaries | [Approval workflow](docs/approvals.md) |
| **Isolated development** | Disposable Docker checks, bounded artifacts, durable job receipts and recovery | [Development workflow](docs/controlled-development.md) |
| **Cloud workers** | Explicit owner-dispatched EC2/Docker checks, isolation, cancellation and verified cleanup | [Cloud worker](docs/cloud-worker.md) |
| **Scoped GitHub access** | Selected-repository reads and a separate reviewed branch/draft-PR publication interface | [Reads](docs/github-reads.md) · [Publication](docs/github-publication-live.md) |
| **AWS controls** | Infrastructure as code, separate roles, funding admission, alerts, emergency disable and scheduled shutdown | [Hosting](docs/hosting-infrastructure.md) · [Operations](docs/operational-controls.md) |
| **Recovery** | Encrypted owner conversation backup/restore, interrupted-job recovery and exact disposable-resource removal | [Recovery and teardown](docs/recovery-and-teardown.md) |
| **Automated verification** | Pinned Windows CI, credential-isolated offline suites, strict no-skip results and saved artifacts | [Continuous integration](docs/continuous-integration.md) |

These capabilities have distinct authorization and acceptance scopes. A browser
approval for a simulated action does not authorize a real repository or cloud write.

## Quick start

The commands below use **Windows PowerShell** and the verified **Python 3.14.7**
runtime. CI pins **uv 0.13.4**. Run commands from the repository root.

### Start JARVIS (local Ollama + web UI + voice, ₹0)

```powershell
.\start-jarvis.ps1
```

See the [JARVIS Operating Guide](docs/jarvis-operating-guide.md) for Ollama setup, `.venv-voice`, tray hotkey (`Ctrl+Shift+Space`), proactive reminders/briefings, encrypted memory backup/restore (`backup-memory` / `restore-memory`), and the zero-cost audit (`.\.venv\Scripts\python.exe -m personal_dev_agent.cost_audit`).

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

**Verified on 3 November 2026:** the strict Windows administrator run passed **465 tests**
with **zero failures, errors or skips**.

| Suite | Passing checks |
| --- | ---: |
| Main offline behavior and boundaries | 358 |
| GitHub authorization and publication fake transports | 64 |
| AWS SDK controlled responses | 36 |
| Bedrock SDK controlled responses | 7 |
| **Total** | **465** |

[T36 completion evidence](docs/evidence/t36-completion.json) records the 465-test
strict run, 17 final targeted checks and three fresh real Docker recovery tests.
[T35 evidence](docs/evidence/t35-completion.json) separately records five live-model
cases, 23 Docker/HTTPS integrations, Chrome acceptance and the approved draft PR.
The hosted CI run below passed 452 tests at T34; it predates these additions.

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

- **Ordinary chat stays mock by default.** `MODEL_PROVIDER=mock` and `MODEL_NAME=offline-mock`
  are the supported browser/CLI settings. Configuration flags cannot enable
  live models, generated-code execution or repository writes.
- **Real operations use explicit owner interfaces.** GitHub publication is
  restricted to reviewed plans and the selected sandbox repository. Worker
  dispatch is separate from automatic chat tools.
- **Funded text chat needs explicit admission.** The [T41 panel](docs/hosted-model-admission.md)
  was verified with a real saved browser reply, then disabled. A separate bounded Bedrock coding pilot was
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
| [Owner operating guide](docs/operating-guide.md) | [Recovery and teardown](docs/recovery-and-teardown.md) |
| [Completion checklist](docs/task-list.md) | [Controlled development](docs/controlled-development.md) |
| [Development roadmap](docs/development-roadmap.md) | [Durable jobs and recovery](docs/development-recovery.md) |
| [Owner authentication](docs/hosted-login.md) | [Isolated Docker worker](docs/isolated-worker.md) |
| [Browser jobs and reconnect](docs/browser-jobs.md) | [Deployment and teardown](docs/deployment-and-teardown.md) |
| [Evidence-based reports](docs/results.md) | [Shutdown, alerts and costs](docs/operational-controls.md) |
| [Workspace reader](docs/workspace-reader.md) | [CI and dependency pins](docs/continuous-integration.md) |

## Remaining release work

See the [remaining task checklist (T38–T51)](docs/remaining-release-tasks.md)
for the implementation order and acceptance criteria.
T38's [hosted workflow design](docs/integrated-hosted-workflow.md) is complete;
T39's [funding assessment](docs/funding-decision.md) now reconciles available
account charges and credits, and supports a bounded **Free-plan pilot** within
the owner-approved USD 12.89/month allowance. T40's [scoped hosted credentials](docs/hosted-credentials.md) are complete, with real
revocation and denial checks. T41's [funded hosted text chat](docs/hosted-model-admission.md)
is complete: a real owner-assisted browser job saved a model reply. Admission
was disabled after verification; mock remains the default. T42 through T51 remain open.

The original **T01–T37 checklist is complete** for its documented scopes.
Hosted repository/worker/publication integration,
physical-phone/Safari acceptance, final billing review and a funded
post-credit hosting decision remain broader product release work. Current
DPAPI backups also do not establish off-device disaster recovery.

The [roadmap](docs/development-roadmap.md) lists those limits; the
[completion checklist](docs/task-list.md) retains task evidence. Milestone
completion does not imply a fully autonomous hosted release.
