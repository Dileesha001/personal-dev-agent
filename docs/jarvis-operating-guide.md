# JARVIS Local Operating Guide (v1.0 — ₹0 / $0)

**Rule:** Local-first forever, zero paid API keys, zero AWS or cloud billing, explicit owner approval on every risky action.

## 1. Architecture & Runtimes

- **Core (Python 3.14, zero third-party dependencies in `pyproject.toml`)**:
  - Local brain: Ollama (`http://127.0.0.1:11434`, automatic fallback to `MockModel` when Ollama is stopped)
  - 29 policy-gated tools (`system`, `web`, `files`, `apps`, `notes`, approval-gated `risky`)
  - Long-term memory (`data/jarvis_memory.sqlite3`: facts, preferences, episodic summaries, FTS5 + `nomic-embed-text`)
  - Web UI (`http://127.0.0.1:8765`: SSE streaming chat, animated orb, tool activity, approval cards, system tray, optional Tailscale/Cloudflare tunnel)
  - Proactive scheduler (`data/jarvis_proactive.sqlite3`: reminders, timers, Windows toasts, morning briefing, CPU/disk/battery alerts, quiet hours, read-only GitHub digest)
  - Local Dev Copilot (`host` subprocess or `docker` worker, repo inspect/edit/test/diff review, exact-approval draft PRs)
- **Voice Sidecar (Python 3.12 in `.venv-voice`)**:
  - Push-to-talk hotkey (`Ctrl+Shift+Space`) & wake word (`openWakeWord`), STT (`faster-whisper`), TTS (`Piper` / Windows SAPI), sentence streaming, and barge-in.

## 2. One-Command Launch

Start Ollama (if installed), the Python 3.12 voice service (if `.venv-voice` exists), and the core web UI:

```powershell
.\start-jarvis.ps1
```

Useful options:

```powershell
# Include Windows system tray + global push-to-talk hotkey
.\start-jarvis.ps1 -Tray

# Check resolved config & loopback URLs without launching servers
.\start-jarvis.ps1 -DryRun

# Text-only mode without starting voice service
.\start-jarvis.ps1 -NoVoice
```

Open **http://127.0.0.1:8765**, sign in with `AGENT_OWNER_SECRET` (generated in-memory if unset), switch Model to **Local Ollama**, and check **Stream** for live SSE replies.

## 3. Daily Commands (CLI)

```powershell
# Single message with streaming Ollama reply
.\.venv\Scripts\python.exe -m personal_dev_agent --model ollama --stream --message "Summarise today's focus"

# Morning briefing (open todos + upcoming 24h reminders + optional weather)
.\.venv\Scripts\python.exe -m personal_dev_agent --briefing

# Proactive scheduler CLI (reminders, timers, system checks, quiet hours)
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --add-timer "Tea Brew" --seconds 180
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --quiet-hours 22:00-07:00
.\.venv\Scripts\python.exe -m personal_dev_agent.proactive --check-system

# Dev Copilot commands (host/Docker isolated worker only; EC2 disabled)
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --command "run the tests"
.\.venv\Scripts\python.exe -m personal_dev_agent.copilot --inspect
```

## 4. Memory Commands, Backup & Restore

In chat or voice, use:
- `"remember that I prefer dark mode"`
- `"forget preference:theme"` / `"forget fact:1"`
- `"what do you know about me"`

Back up or restore `data/jarvis_memory.sqlite3` with current-user Windows DPAPI encryption (never overwrites existing files or sidecars):

```powershell
# Encrypted memory backup
.\.venv\Scripts\python.exe deployment/conversation_backup.py backup-memory --owner local-owner --database data/jarvis_memory.sqlite3 --archive data/jarvis_memory.dpapi

# Encrypted memory restore to a fresh path
.\.venv\Scripts\python.exe deployment/conversation_backup.py restore-memory --owner local-owner --archive data/jarvis_memory.dpapi --database data/jarvis_memory_restored.sqlite3
```

## 5. Optional Phone Access (Tailscale / Cloudflare Tunnel)

Keep JARVIS bound strictly to `127.0.0.1:8765`, expose HTTPS only through Tailscale Serve or Cloudflare Tunnel, and set `JARVIS_REMOTE_ORIGIN` so CSRF `Origin` checks and `; Secure` session cookies apply while owner login remains mandatory:

```powershell
$env:JARVIS_REMOTE_ORIGIN = "https://your-machine.tailnet.ts.net"
tailscale serve --bg http://127.0.0.1:8765
```

## 6. Cost & Security Verification

Verify at any time that cost remains **₹0 / \$0** and all security/offline suites pass:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.cost_audit
.\.venv\Scripts\python.exe deployment/verify_offline.py --ci
```
