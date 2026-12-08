<div align="center">

# Personal Dev Agent — JARVIS Local Edition

**Local-first AI assistant & developer agent. Zero cloud billing. Explicit owner approvals.**

A single-owner personal assistant and developer agent with a local Ollama brain,
29 policy-gated tools, persistent SQLite + FTS5/vector memory, optional Windows
voice sidecar, streaming orb UI, proactive scheduler, and isolated Dev Copilot.

[![Offline CI](https://github.com/Dileesha001/personal-dev-agent/actions/workflows/offline.yml/badge.svg?branch=main)](https://github.com/Dileesha001/personal-dev-agent/actions/workflows/offline.yml) [![Python 3.14.7](https://img.shields.io/badge/Python-3.14.7-3776AB?logo=python&logoColor=white)](pyproject.toml) [![626 verified checks](https://img.shields.io/badge/Verified_checks-626-2ea44f)](https://github.com/Dileesha001/personal-dev-agent/actions/runs/47796498219) [![Local Ollama + Offline Mock](https://img.shields.io/badge/Chat_mode-Ollama_%2B_Mock-8250df)](docs/jarvis-operating-guide.md) [![Cost: ₹0 / $0](https://img.shields.io/badge/Cost-%E2%82%B90_%2F_%240-success)](personal_dev_agent/cost_audit.py)

[Quick start](#quick-start) · [User guide](#user-guide) · [Tools](#built-in-tools-29-tools) · [Architecture](#architecture) · [Verification](#verification) · [Documentation](#documentation)

</div>

> **JARVIS Desktop Edition (v2.0 — D0–D6 & P0–P8, ₹0 / $0):** Standalone Windows `.exe` (`pywebview` Edge WebView2 shell, single-instance mutex, Win32 Job Object supervision, system tray `[×]` minimize/restore, optional Inno Setup installer) with an animated arc-reactor boot splash (`#jarvis-splash`), procedural 3D particle talking-face HUD (`#jarvis-face-canvas`), loopback Ollama brain (`MockModel` fallback), 29 policy-gated tools, SQLite FTS5 + `nomic-embed-text` memory, optional Python 3.12 Windows voice sidecar, proactive scheduler & morning briefings, and isolated host/Docker Dev Copilot. Paid cloud APIs and AWS remain disabled by default; owner approval is enforced on every risky action. See [JARVIS Operating Guide](docs/jarvis-operating-guide.md), [Windows Packaging Guide](docs/windows-packaging.md), or launch `dist\JARVIS\JARVIS.exe` / `.\start-jarvis.ps1`.

> **Core milestone note (T01–T37 & T41):**
> [T35 acceptance](docs/acceptance-jobs.md) verified the live-model fix-to-draft-PR
> workflow and failure scenarios. [T36 recovery](docs/recovery-and-teardown.md)
> verified encrypted backup/restore of hosted conversations, revocation,
> worker recovery, rollback and disposable-stack removal. [The operating guide](docs/operating-guide.md)
> covers hosted daily use and shutdown. T41 adds verified explicit funded text chat,
> currently disabled; offline mock / local Ollama remain the defaults.

## Capabilities

| Area | What is implemented | Guide |
| --- | --- | --- |
| **Local LLM brain** | Loopback Ollama adapter (`http://127.0.0.1:11434`), streaming tokens, automatic `MockModel` fallback | [JARVIS Operating Guide](docs/jarvis-operating-guide.md) |
| **29 policy-gated tools** | Tiered `read` (`auto`), `low` (`auto_logged`), and `risky` (`approve_exact`) local tools with workspace & SSRF guards | [Built-in tools](#built-in-tools-29-tools) |
| **Long-term memory** | `data/jarvis_memory.sqlite3`: facts, preferences, episodic summaries, FTS5 + `nomic-embed-text`, Windows DPAPI backup/restore | [Memory & backup](#long-term-memory--dpapi-backuprestore) |
| **Voice & Web UI** | Loopback `:8765` SSE streaming orb, `#tool-activity-panel`, approval cards, `.venv-voice` STT/TTS/wake-word, system tray (`Ctrl+Shift+Space`), optional tunnel | [Web UI](#web-ui-http1270018765) |
| **Proactive assistant** | `data/jarvis_proactive.sqlite3`: reminders, countdown timers, Windows toasts, morning briefings, CPU/disk/battery alerts, quiet hours, GitHub digest | [Proactive CLI](#proactive-assistant-cli) |
| **Local Dev Copilot** | Isolated `host` subprocess or pinned `docker` worker (`ec2` blocked), repo inspect/test/diff review, exact-approval draft PR bridge | [Local Dev Copilot CLI](#local-dev-copilot-cli) |
| **Owner workspace** | Authenticated sessions (`AGENT_OWNER_SECRET` locally; Cognito MFA when hosted), saved conversations, job progress, cancel & reconnect | [Hosted browser jobs](docs/hosted-browser-jobs.md) |
| **Controlled actions** | Exact SHA-256 plan review, approve/reject/revoke decisions, expiry and single-use dispatch boundaries | [Approval workflow](docs/approvals.md) |
| **Isolated development** | Disposable Docker checks, bounded artifacts, durable job receipts and recovery | [Development workflow](docs/controlled-development.md) |
| **Cloud workers** | Explicit owner-dispatched EC2/Docker checks, isolation, cancellation and verified cleanup (disabled in ₹0 local mode) | [Cloud worker](docs/cloud-worker.md) |
| **Scoped GitHub access** | Selected-repository reads and a separate reviewed branch/draft-PR publication interface | [Reads](docs/github-reads.md) · [Publication](docs/github-publication-live.md) |
| **AWS controls** | Infrastructure as code, separate roles, funding admission, alerts, emergency disable and scheduled shutdown | [Hosting](docs/hosting-infrastructure.md) · [Operations](docs/operational-controls.md) |
| **Recovery** | Encrypted DPAPI conversation & memory backup/restore, interrupted-job recovery and exact disposable-resource removal | [Recovery and teardown](docs/recovery-and-teardown.md) |
| **Automated verification** | Pinned Windows CI, credential-isolated offline suites, strict no-skip results (`626/626`) and zero-cost audit | [Continuous integration](docs/continuous-integration.md) |

These capabilities have distinct authorization and acceptance scopes. A browser
approval for a simulated action does not authorize a real repository or cloud write.

## Quick start

The commands below use **Windows PowerShell** and the verified **Python 3.14.7**
runtime (`pyproject.toml` has zero third-party core dependencies; CI pins **uv 0.13.4**).
Run all commands from the repository root.

### 1. Prerequisites

1. **Core environment (Python 3.14.7)**:
   ```powershell
   uv sync --locked --python 3.14.7
   ```
   *(If `uv` is unavailable, create `.venv` with `python -m venv .venv` using Python 3.14.7.)*
2. **Local Ollama models (free, offline)**:
   ```powershell
   ollama pull deepseek-v4-pro:latest
   ollama pull nomic-embed-text
   ```
   *(If Ollama is stopped or not installed, JARVIS automatically falls back to `MockModel`.)*
3. **Optional voice sidecar (Python 3.12 in `.venv-voice`)**: needed only for microphone STT (`faster-whisper`), neural TTS (`Piper` / Windows SAPI), and wake-word detection (`openWakeWord`).

### 2. One-command launch (`.\start-jarvis.ps1`)

```powershell
# Start Ollama (if installed), voice service (if .venv-voice exists), and Web UI on :8765
.\start-jarvis.ps1

# Include Windows system tray icon + global push-to-talk hotkey (Ctrl+Shift+Space)
.\start-jarvis.ps1 -Tray

# Text-only mode (skip voice service)
.\start-jarvis.ps1 -NoVoice

# Inspect resolved config & loopback URLs without launching servers
.\start-jarvis.ps1 -DryRun

# Override model or ports
.\start-jarvis.ps1 -Model "deepseek-v4-pro:latest" -Port 8765 -VoicePort 8766
```

If `$env:AGENT_OWNER_SECRET` is not already set, `start-jarvis.ps1` generates a random 48-character ephemeral secret for that session and prints it to the terminal. Open **http://127.0.0.1:8765** and sign in with that secret.

> **Note for `.venv-voice` users:** [start-jarvis.ps1](start-jarvis.ps1) passes `--core-port` when spawning the voice sidecar, while [personal_dev_agent/voice/\_\_main\_\_.py](personal_dev_agent/voice/__main__.py) expects `--core-url http://127.0.0.1:<port>`. If `.venv-voice` is present, launch with `.\start-jarvis.ps1 -NoVoice` and start voice manually (below).

### 3. Manual component launch

```powershell
# 1. Core Web UI (requires 32+ char secret in process env)
$env:AGENT_OWNER_SECRET = "replace-with-a-random-secret-at-least-32-characters-long"
$env:MODEL_PROVIDER = "ollama"
.\.venv\Scripts\python.exe -m personal_dev_agent --web --port 8765

# 2. Optional Voice Sidecar (separate PowerShell window)
.\.venv-voice\Scripts\python.exe -m personal_dev_agent.voice --port 8766 --core-url http://127.0.0.1:8765

# 3. Optional Windows System Tray + Hotkey (separate PowerShell window)
.\.venv\Scripts\python.exe -m personal_dev_agent --tray --port 8765 --hotkey ctrl+shift+space
```

### 4. Windows Desktop App (`JARVIS.exe`, v2.0)

Build and run JARVIS as a standalone zero-cost Windows desktop application (`pywebview` Edge WebView2 window with animated boot splash, 3D particle talking-face HUD, Win32 Job Object supervision, and system-tray minimize/restore):

```powershell
# Build dist\JARVIS\JARVIS.exe + SHA256SUMS.txt (isolated build\.venv-desktop)
.\packaging\build_exe.ps1

# Verify bundle config without opening the window, then launch JARVIS.exe
.\dist\JARVIS\JARVIS.exe --check
.\dist\JARVIS\JARVIS.exe

# Or build the per-user Inno Setup installer (requires Inno Setup 6)
.\packaging\build_exe.ps1 -BuildInstaller
```

When running packaged as `JARVIS.exe`, writable SQLite databases, backups, config, and logs are stored in `%LOCALAPPDATA%\JARVIS\data` so the install directory remains read-only. See [Windows `.exe` Packaging & Local Signing Guide](docs/windows-packaging.md) for optional `voice-runtime/` bundling and free local Authenticode signing.

---

## User guide

### Web UI (`http://127.0.0.1:8765`)

1. Open **http://127.0.0.1:8765** and sign in with `AGENT_OWNER_SECRET` (sets an `HttpOnly; SameSite=Strict` session cookie).
2. **Model toggle**: Switch between **Offline Mock** and **Local Ollama** (`POST /api/settings/model`).
3. **Live streaming**: Check **Stream** to receive token-by-token SSE replies (`POST /api/chat/stream`).
4. **Animated Orb & Voice Controls**: Displays live assistant state (`idle`, `listening`, `thinking`, `speaking`) with **Mic / Mute / Barge-in / Speak** actions proxied safely over loopback to `:8766`.
5. **Tool Activity & Approval Cards**: `#tool-activity-panel` lists registered tools (`GET /api/tools`) and live status. Any **risky** operation pauses and renders an **Approval Card** bound to the exact SHA-256 `digest` and `version`; click **Approve**, **Reject**, or **Revoke**, then **Resume**.
6. **Persistence**: Conversations and evidence are saved in `data/agent.sqlite3` (see [persistence](docs/persistence.md)).

### Core CLI commands (`personal_dev_agent`)

```powershell
# Single message (mock default or local Ollama)
.\.venv\Scripts\python.exe -m personal_dev_agent --message "Hello"
.\.venv\Scripts\python.exe -m personal_dev_agent --model ollama --message "Summarize my workspace"

# Stream Ollama tokens directly to stdout
.\.venv\Scripts\python.exe -m personal_dev_agent --model ollama --stream --message "Explain Python asyncio"

# Continue a conversation or supply an idempotent request ID
.\.venv\Scripts\python.exe -m personal_dev_agent --conversation CONV_ID --request-id req-001 --message "Follow up"

# History, bounded workspace reads, job evidence, and morning briefing
.\.venv\Scripts\python.exe -m personal_dev_agent --history
.\.venv\Scripts\python.exe -m personal_dev_agent --history --conversation CONV_ID
.\.venv\Scripts\python.exe -m personal_dev_agent --delete-conversation CONV_ID
.\.venv\Scripts\python.exe -m personal_dev_agent --read-workspace README.md
.\.venv\Scripts\python.exe -m personal_dev_agent --report JOB_ID
.\.venv\Scripts\python.exe -m personal_dev_agent --briefing

# Exact-approval workflow from CLI
.\.venv\Scripts\python.exe -m personal_dev_agent --review-approval APPROVAL_ID
.\.venv\Scripts\python.exe -m personal_dev_agent --approve APPROVAL_ID --plan-digest SHA256 --plan-version N
.\.venv\Scripts\python.exe -m personal_dev_agent --reject  APPROVAL_ID --plan-digest SHA256 --plan-version N
.\.venv\Scripts\python.exe -m personal_dev_agent --revoke  APPROVAL_ID --plan-digest SHA256 --plan-version N
.\.venv\Scripts\python.exe -m personal_dev_agent --resume-approved APPROVAL_ID
```

### Built-in tools (29 tools)

All tools execute through [personal_dev_agent/tools/](personal_dev_agent/tools/__init__.py) with workspace path confinement, public-HTTPS SSRF checks, and secret redaction:

| Tier | Policy | Tools |
| --- | --- | --- |
| **Read** (`auto`, 14) | Runs automatically | `get_time`, `get_system_status`, `get_battery`, `get_disk_usage`, `web_search`, `wikipedia_summary`, `get_weather`, `fetch_rss`, `list_files`, `read_file`, `search_files`, `clipboard_read`, `note_list`, `todo_list` |
| **Low** (`auto_logged`, 10) | Runs automatically & logged | `clipboard_write`, `open_app`, `open_url`, `set_volume`, `media_control`, `note_add`, `note_delete`, `todo_add`, `todo_complete`, `todo_delete` |
| **Risky** (`approve_exact`, 5) | **Blocked until exact owner approval** | `write_file`, `delete_file`, `run_shell`, `git_commit`, `git_push` |

### Long-term memory & DPAPI backup/restore

JARVIS stores facts, preferences, and episodic summaries in `data/jarvis_memory.sqlite3` (FTS5 + optional local `nomic-embed-text` embeddings):

- **Natural-language commands (chat or voice)**:
  - `"remember that I prefer dark mode"`
  - `"forget preference:theme"` / `"forget fact:1"`
  - `"what do you know about me"`
- **Encrypted backup & restore (Windows DPAPI)** via [deployment/conversation_backup.py](deployment/conversation_backup.py) (never overwrites existing files or sidecars):
  ```powershell
  # Backup memory database to DPAPI archive
  .\.venv\Scripts\python.exe deployment/conversation_backup.py backup-memory `
    --owner local-owner `
    --database data/jarvis_memory.sqlite3 `
    --archive data/jarvis_memory.dpapi

  # Restore to a fresh SQLite path
  .\.venv\Scripts\python.exe deployment/conversation_backup.py restore-memory `
    --owner local-owner `
    --archive data/jarvis_memory.dpapi `
    --database data/jarvis_memory_restored.sqlite3
  ```

### Proactive assistant CLI

CLI entry point: [personal_dev_agent/proactive/\_\_main\_\_.py](personal_dev_agent/proactive/__main__.py) (persisted in `data/jarvis_proactive.sqlite3`).

```powershell
# Morning briefing (todos + 24h reminders + optional Open-Meteo weather)
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --briefing --location "Colombo"

# Schedule a countdown timer or one-shot reminder (triggers Windows toast notification)
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --add-timer "Tea Brew" --seconds 180 --message "Take a break"
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --add-reminder "Standup" --at "2026-12-08T09:30:00+05:30"

# List scheduled jobs and configure quiet hours
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --list-jobs
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --quiet-hours 22:00-07:00
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --quiet-hours off

# Battery/disk/CPU health alerts and read-only GitHub digest
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --check-system
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --github-digest

# Run due jobs once, or keep the background scheduler running
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --tick
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --daemon
```

### Local Dev Copilot CLI

CLI entry point: [personal_dev_agent/copilot/\_\_main\_\_.py](personal_dev_agent/copilot/__main__.py). Runs tests and edits inside an isolated local worker (`--worker host` subprocess or `--worker docker --docker-image sha256:...`; cloud `ec2` is blocked).

```powershell
# Inspect Git branch, status, and tracked files
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --inspect

# Run unit tests in an isolated worker (host or pinned Docker image)
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --run-tests
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --worker docker --docker-image sha256:<HEX> --run-tests

# Summarize the latest or specific saved job diff
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --summarize-diff
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --summarize-diff JOB_ID

# Text / voice developer commands (never auto-approves or pushes PRs)
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --command "run the tests"
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --command "inspect the repo"
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --command "summarize the diff"
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --command "prepare a draft pr"
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --command "fix the failing parser test"
```

### Optional phone access (Tailscale / Cloudflare Tunnel)

JARVIS always binds strictly to `127.0.0.1:8765`. To expose HTTPS safely over Tailscale Serve or Cloudflare Tunnel:

```powershell
$env:JARVIS_REMOTE_ORIGIN = "https://your-machine.tailnet.ts.net"
$env:AGENT_OWNER_SECRET = "replace-with-a-random-secret-at-least-32-characters-long"
tailscale serve --bg http://127.0.0.1:8765
.\start-jarvis.ps1
```

Setting `JARVIS_REMOTE_ORIGIN` enforces strict `Host` and `Origin` CSRF validation, sets `; Secure` on session cookies, and keeps owner login mandatory. Remote tunnel status is visible at `GET /api/settings/remote`.

### Environment variables reference

Process environment variables only ([.env.example](.env.example); `.env` files are not auto-loaded):

| Variable | Default | Purpose |
| --- | --- | --- |
| `MODEL_PROVIDER` | `mock` | `mock` or `ollama` |
| `JARVIS_OLLAMA_URL` | `http://127.0.0.1:11434` | Local loopback Ollama endpoint |
| `JARVIS_OLLAMA_MODEL` | `deepseek-v4-pro:latest` | Chat model name |
| `JARVIS_OLLAMA_THINK` | `0` | Reasoning trace mode (`0` or `1`) |
| `JARVIS_EMBED_MODEL` | `nomic-embed-text` | Local embedding model for semantic memory |
| `JARVIS_ASSISTANT_NAME` | `JARVIS` | Assistant persona name |
| `JARVIS_USER_TITLE` | `Sir` | User title used in briefings & replies |
| `JARVIS_VOICE_URL` | `http://127.0.0.1:8766` | Loopback voice sidecar URL |
| `JARVIS_REMOTE_ORIGIN` | *(unset)* | Optional HTTPS Tailscale/Cloudflare origin |
| `JARVIS_BRIEFING_LOCATION` | *(unset)* | City name for Open-Meteo morning weather |
| `JARVIS_QUIET_HOURS` | *(unset)* | Quiet hours window (e.g. `22:00-07:00`) |
| `JARVIS_GITHUB_TOKEN` | *(unset)* | Optional read-only GitHub token for digest (not retained on `Settings`) |
| `AGENT_OWNER_SECRET` | *(required for web)* | 32–512 character secret for Web UI login |
| `AGENT_WORKSPACE` | `.` | Workspace root directory |
| `AGENT_STATE_PATH` | `data/agent.sqlite3` | Main SQLite state DB path (inside workspace) |
| `AGENT_REPOSITORIES` | *(empty)* | Comma-separated `owner/repository` allow-list |
| `AGENT_ENABLE_LIVE_MODEL` | `0` | Must stay `0` (blocks paid cloud models) |
| `OPENAI_ALLOW_PAID` | `0` | Must stay `0` (blocks OpenAI spend) |

### Health, cost audit & troubleshooting

```powershell
# Confirm zero-cost invariants ("ok": true, ₹0 / $0)
.\.venv\Scripts\python.exe -m personal_dev_agent.cost_audit

# Run full offline & security verification suite (0 skips required)
.\.venv\Scripts\python.exe deployment/verify_offline.py --ci
```

- **"Cost guardrail blocked startup"**: Clear any paid/live cloud env vars (`Remove-Item Env:OPENAI_API_KEY, Env:OPENAI_ALLOW_PAID, Env:AGENT_ENABLE_LIVE_MODEL -ErrorAction SilentlyContinue`).
- **Replies say `[offline mock]`**: Ensure Ollama is running (`ollama serve`) and `JARVIS_OLLAMA_MODEL` is pulled (`ollama list`).
- **401 Unauthorized in Web UI**: Sign in with the exact `AGENT_OWNER_SECRET` printed at launch (ephemeral secrets change per launch unless set explicitly in env).
- **429 Job Capacity**: `AGENT_MAX_CONCURRENT_JOBS` defaults to `1`; wait for the active chat/job to complete before switching models or submitting another job.

---

## Architecture

### JARVIS Local Architecture (₹0 / $0)

```mermaid
flowchart LR
    User[Owner Browser / Tray / Voice] --> Auth[Owner Auth + CSRF Origin Guard]
    Auth --> API[Loopback Core API :8765]
    API --> Brain[Ollama :11434 / MockModel Fallback]
    API --> Tools[29 Policy-Gated Tools]
    API --> Memory[(SQLite FTS5 + Embeddings + DPAPI Backup)]
    API --> Proactive[(Proactive Scheduler + Windows Toasts)]
    API --> Copilot[Isolated Host/Docker Dev Copilot]
```

### Hosted & Cloud Worker Architecture (Separate Explicit Path)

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

**Verified on 7 December 2026:** Windows CI runs (`push` & `pull_request`) passed **626 tests**
with **zero failures, errors or skips**:

| Suite | Passing checks |
| --- | ---: |
| Main offline behavior, JARVIS P0–P8 & security boundaries | 508 |
| GitHub authorization and publication fake transports | 75 |
| AWS SDK controlled responses | 36 |
| Bedrock SDK controlled responses | 7 |
| **Total** | **626** |

- [View latest verified Windows CI run (626/626)](https://github.com/Dileesha001/personal-dev-agent/actions/runs/47796498219)
- [T36 completion evidence (465 checks)](docs/evidence/t36-completion.json) · [T35 evidence](docs/evidence/t35-completion.json) · [Coverage map](docs/automated-coverage.md) · [Saved T34 CI evidence](docs/evidence/t34-ci.json)

To reproduce strict verification locally:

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

- **Zero-cost local defaults.** `AGENT_ENABLE_LIVE_MODEL=0`, `OPENAI_ALLOW_PAID=0`,
  and local `mock` / loopback `ollama` providers keep runtime cost at **₹0 / \$0**.
  Configuration flags cannot bypass disabled live/mutation/worker gates.
- **Real operations use explicit owner interfaces.** GitHub publication is
  restricted to reviewed plans and the selected sandbox repository. Worker
  dispatch is separate from automatic chat tools.
- **Funded text chat needs explicit admission.** The [T41 panel](docs/hosted-model-admission.md)
  was verified with a real saved browser reply, then disabled. A separate bounded Bedrock coding pilot was
  evaluated; live execution was disabled afterward. See
  [usage controls and evaluation](docs/live-usage-and-evaluation.md).
- **Funding admission is not a billing cap.** When enabled in hosted mode, the agent uses the verified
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
  agent/               Orchestration, service, streaming and evidence reports
  desktop/             Windows WebView2 shell, Win32 mutex/Job Object supervisor, launcher & HKCU autostart
  web/                 Splash screen, 3D particle talking-face HUD, SSE streaming, tray, tunnel & API adapters
  tools/               29 policy-gated local tools (system, web, files, apps, notes, risky)
  memory/              Long-term SQLite FTS5 + vector memory and DPAPI backup/restore
  voice/               Optional Python 3.12 loopback voice sidecar (STT/TTS/wake-word)
  proactive/           Reminders, timers, Windows toasts, morning briefings, health & GitHub digest
  copilot/             Isolated local host/Docker Dev Copilot and publication bridge
  state/               Persistence, approvals, retention and redaction
  policy/              Workspace and authorization boundaries
  worker/              Isolated execution and durable worker lifecycle
  github/              Scoped authentication, reads and publication
  aws/                 Bounded AWS inspection and infrastructure review
  live/                Explicit live usage and operational controls
  adapters/models/     Shared provider contract, Ollama and Mock adapters
  cost_audit.py        Automated ₹0 / $0 guardrail verification
  telegram_receiver/   Unused legacy scaffold; outside product scope
start-jarvis.ps1       One-command Windows launcher (Ollama, voice, tray, web UI)
packaging/             PyInstaller spec, version info, build_exe.ps1, Inno Setup installer & jarvis.ico
.github/workflows/     Offline CI
deployment/            Infrastructure, packaging, verification, DPAPI backup and teardown
tests/                 Offline suites and separate opt-in integrations
docs/                  Operating guides, decisions and verification evidence
pyproject.toml         Python requirement (zero core deps) and optional extras
uv.lock                Exact dependency versions and distribution hashes
```

## Documentation

| Start here | Development and operations |
| --- | --- |
| [JARVIS Operating Guide](docs/jarvis-operating-guide.md) | [Recovery and teardown](docs/recovery-and-teardown.md) |
| [Windows `.exe` Packaging & Signing](docs/windows-packaging.md) | [Controlled development](docs/controlled-development.md) |
| [Owner operating guide](docs/operating-guide.md) | [Durable jobs and recovery](docs/development-recovery.md) |
| [Completion checklist](docs/task-list.md) | [Durable jobs and recovery](docs/development-recovery.md) |
| [Development roadmap](docs/development-roadmap.md) | [Isolated Docker worker](docs/isolated-worker.md) |
| [Owner authentication](docs/hosted-login.md) | [Deployment and teardown](docs/deployment-and-teardown.md) |
| [Browser jobs and reconnect](docs/browser-jobs.md) | [Shutdown, alerts and costs](docs/operational-controls.md) |
| [Evidence-based reports](docs/results.md) | [CI and dependency pins](docs/continuous-integration.md) |
| [Workspace reader](docs/workspace-reader.md) | |

## Remaining release work

See the [remaining task checklist (T38–T51)](docs/remaining-release-tasks.md)
for the implementation order and acceptance criteria.
T38's [hosted workflow design](docs/integrated-hosted-workflow.md) is complete;
T39's [funding assessment](docs/funding-decision.md) reconciles available
account charges and credits, and supports a bounded **Free-plan pilot** within
the owner-approved USD 12.89/month allowance. T40's [scoped hosted credentials](docs/hosted-credentials.md) are complete, with real
revocation and denial checks. T41's [funded hosted text chat](docs/hosted-model-admission.md)
is complete: a real owner-assisted browser job saved a model reply. Admission
was disabled after verification; mock remains the default. T42 through T51 remain open.

The original **T01–T37 checklist is complete** for its documented scopes, and
**JARVIS Local Edition (P0–P8) is complete and verified at ₹0 / $0**.
Hosted repository/worker/publication integration, physical-phone/Safari acceptance,
final billing review and a funded post-credit hosting decision remain broader hosted
product release work. Current DPAPI backups also do not establish off-device disaster recovery.

The [roadmap](docs/development-roadmap.md) lists those limits; the
[completion checklist](docs/task-list.md) retains task evidence. Milestone
completion does not imply a fully autonomous hosted release.
