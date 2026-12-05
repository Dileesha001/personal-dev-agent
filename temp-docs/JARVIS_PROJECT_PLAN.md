# JARVIS Project Plan — zero-cost, local-first

Date: 2026-12-05 · Base project: `personal-dev-agent` (v0.1.0)

## 1. What the project is today

A security-first, single-owner developer agent. It is mostly **governance and plumbing** and has a **mock brain**.

| Layer | Location | State |
| --- | --- | --- |
| Agent loop (bounded tool loop, token and time limits) | `personal_dev_agent/agent/` | Working, tested |
| Model adapters | `adapters/models/` | `mock` (default, echoes input), `bedrock` (AWS, paid or credits), legacy `responses` (OpenAI, blocked) |
| Tool catalogue | `agent/tools.py` | Only 2 **simulated** tools (`inspect_repository`, `create_draft_pr`) |
| Policy and approvals | `policy/`, `state/approvals.py` | Exact-plan approval, repository allow-list, workspace sandbox |
| State | `state/store.py` (SQLite), `backup.py`, `redaction.py` | Conversations, retention, encrypted backup |
| Web UI and API | `web/` (uvicorn/ASGI, loopback `:8765`), login by owner secret | Text chat only |
| Workers | `worker/` (Docker, host process, EC2) | Isolated checks and edits |
| GitHub / AWS | `github/`, `aws/`, `deployment/` | Cloud-heavy, tied to account `145305170734` |
| `telegram_receiver/` | Stub | Empty and excluded |
| Tests | `tests/` (147 files, 465 strict checks) | Strong safety net |
| `.setup-temp/` | About 400 evidence and probe files | Clutter. Do not build on it. |

**Gaps versus "JARVIS":**
- No real brain. Chat is an offline mock, and the only real model path is paid Bedrock.
- No voice in or out, and no wake word.
- No real tools: system control, files, web, calendar, notes, reminders.
- No long-term memory and no proactive behaviour.
- The UI is a plain chat box.
- Cost risk: the AWS stack must remain **off**. The funding window ends 13 Apr 2027, and nothing in the JARVIS plan needs AWS.

## 2. Guiding principles

1. **₹0 / \$0 forever.** Everything runs locally on your PC, or on genuinely free tiers with no card attached. Never enable AWS, Bedrock or OpenAI keys. Keep `AGENT_ENABLE_LIVE_MODEL=0` for cloud paths.
2. **Keep the safety kernel.** Reuse the agent loop, policy, approvals, redaction and SQLite store. JARVIS gets power, but risky actions (write, delete, shell, send) require your approval.
3. **Local-first, offline-capable.** The core must work with no internet.
4. **Incremental.** Each phase ends with something usable and tested. Do not rewrite the codebase.

## 3. Zero-cost technology stack

| Capability | Free choice | Notes |
| --- | --- | --- |
| LLM brain | **Ollama** with a local model (e.g. `llama3.2:3b`, `qwen2.5:7b`, `phi4-mini`, chosen by RAM and GPU) | Free, offline, has an HTTP API and supports tool calling |
| Optional cloud fallback | Gemini API or Groq **free tier** (no card) | Off by default and rate-limited. Add it only as a secondary adapter. |
| Speech to text | `faster-whisper` (small or base) or `vosk` | Local, free |
| Wake word | `openWakeWord` or push-to-talk hotkey | Local, free |
| Text to speech | **Piper** (neural, offline) with `pyttsx3`/Windows SAPI as fallback | Local, free |
| Memory | SQLite plus FTS5, with optional `sqlite-vec` or `chromadb` for embeddings (Ollama `nomic-embed-text`) | Reuses `state/store.py` |
| Web search | DuckDuckGo (`ddgs`) or SearXNG, and Wikipedia API | Free, no key |
| Weather and news | Open-Meteo, RSS feeds | Free, no key |
| Calendar and reminders | Local SQLite plus Windows toast notifications. Optional ICS import. | Free |
| System control | `psutil`, `pyautogui`, `subprocess` (allow-listed), Windows APIs | Free |
| UI | Existing web UI upgraded: streaming chat, mic button, orb animation. Optional system-tray launcher. | Free |
| Hosting | Your own PC. Optional Cloudflare Tunnel or Tailscale (free) for phone access. | Free |
| CI | Existing GitHub Actions offline workflow | Free on public repos |

> [!IMPORTANT]
> The project pins **Python 3.14**. Some audio and ML wheels (`faster-whisper`/`ctranslate2`, `openWakeWord`, `onnxruntime`) may not support 3.14 yet. Run these as an **isolated side process** under Python 3.11–3.12 (a separate venv) that talks to the core over local HTTP or WebSocket. This is task P0-4, and it keeps the core dependency-free as it is now.

## 4. Target architecture

```mermaid
flowchart LR
  Mic[Mic / wake word] --> VoiceSvc
  subgraph VoiceSvc["Voice service (py3.12 venv)"]
    STT[faster-whisper STT]
    TTS[Piper TTS]
  end
  UI[Web UI / tray / hotkey] --> Core
  VoiceSvc <--> Core
  subgraph Core["personal_dev_agent core (py3.14)"]
    Loop[Agent loop] --> Policy[Policy + approvals]
    Loop --> Tools[Tool registry]
    Loop --> Mem[Memory: SQLite/FTS/vectors]
    Loop --> Brain[Model adapter]
  end
  Brain --> Ollama[(Ollama local LLM)]
  Brain -.optional.-> Free[Gemini/Groq free tier]
  Tools --> OS[System, files, apps]
  Tools --> Web[Search, weather, news]
  Tools --> Dev[Git, tests, Docker worker]
  Tools --> PIM[Notes, reminders, calendar]
  Proactive[Scheduler / triggers] --> Loop
```

## 5. Phases

| Phase | Goal | Outcome | Rough effort |
| --- | --- | --- | --- |
| **P0 Foundation** | Clean up, freeze cloud, pick models | A safe, free baseline | 2–3 days |
| **P1 Real brain** | Ollama adapter with streaming and tool calling | Chat gives real answers, offline | 4–6 days |
| **P2 Tools** | Real, policy-gated tools | JARVIS can act | 1–2 weeks |
| **P3 Memory and persona** | Long-term memory, J.A.R.V.I.S. persona, context | It remembers and has personality | 1 week |
| **P4 Voice** | Wake word, STT, TTS, push-to-talk | Hands-free talking | 1–2 weeks |
| **P5 UI** | Streaming UI, orb, tray app, mobile access | JARVIS feel | 1 week |
| **P6 Proactive** | Reminders, briefings, monitors, schedules | It acts without being asked | 1 week |
| **P7 Dev copilot** | Wire the existing worker, git and PR flow to the local brain | Real coding assistant | 1–2 weeks |
| **P8 Harden and release** | Tests, docs, packaging, backup | Daily-driver v1.0 | 1 week |

Total is about 8–11 weeks part-time. Phases P0–P2 give a working text JARVIS, and P4 adds voice.

### P0 Foundation
- Set `.setup-temp/` aside. Move it out of the repo or add it to `.gitignore`, and keep the `docs/evidence` receipts.
- Do not run or deploy anything in `deployment/`. Treat AWS as retired, and run the documented teardown or shutdown plan if any stack is still live (see `docs/recovery-and-teardown.md` and `docs/operational-controls.md`).
- Check hardware (RAM, GPU) and choose the model size.
- Install Ollama and pull one chat model and one embedding model.
- Create the voice venv (Python 3.12) and confirm audio device access.
- Create a `jarvis` config section in `config.py` and `.env.example` (names only, no secrets).

### P1 Real brain
- Add `adapters/models/ollama.py` implementing the existing `contract.py` interface (`ModelRequest` → `ModelResponse`, with token usage reported as `local`).
- Support streaming and structured tool calls. Map them to the existing tool loop.
- Extend the config validation that currently rejects any provider other than mock, adding `ollama` as allowed with `cost=0`. Keep AWS and OpenAI blocked.
- Add a graceful fallback to `mock` if Ollama is not running.
- Write offline tests with a fake Ollama HTTP server.

### P2 Tools (each is a `Tool` in a registry, with a risk level and approval mode)
- **Read-only (auto):** time and date, system status (CPU, RAM, battery, disk), weather, web search, Wikipedia, read an allow-listed file, list a directory, clipboard read.
- **Low-risk (auto, logged):** open an app or URL, volume and brightness, media keys, notes, timers.
- **Risky (explicit approval through the existing approvals flow):** write or delete files, run shell commands, send messages or email, git commit or push, install software.
- Replace the `FakeConnector` for local tools. Keep per-tool timeouts and argument schemas.

### P3 Memory and persona
- Add tables for facts and preferences, and an episodic summary store. Add FTS5 search and optional embeddings.
- Use the retention and redaction rules that already exist.
- Write the system prompt in `agent/instructions.py`: concise, witty, addresses you by name, and states what it can and cannot do.
- Add commands to remember and forget, and a "what do you know about me" view.

### P4 Voice
- Voice service: wake word (or hotkey) → record → faster-whisper → send text to the core → stream the reply → Piper speaks it.
- Barge-in (stop speaking when you talk) and a mute switch.
- Keep a visible mic-state indicator. Never record continuously without it.

### P5 UI
- Upgrade `.setup-temp/application-assets` style UI in the web package: streaming tokens, a mic button, an animated orb, a tool-activity panel and approval cards.
- System-tray launcher plus global hotkey. Optional free Tailscale or Cloudflare Tunnel for phone access, behind the existing owner login.

### P6 Proactive
- Local scheduler using SQLite and a background thread.
- Morning briefing (weather, calendar, tasks), reminders, battery and disk alerts, and a GitHub notifications digest (read-only, via a free personal token).

### P7 Dev copilot
- Point the existing worker (Docker checks, scoped edits, draft-PR publication) at the local model.
- Use "Ask JARVIS to fix failing test X", then review the diff, then approve the PR. The approvals stay unchanged.
- Skip the EC2 worker; use Docker or the host worker only.

### P8 Harden and release
- Keep the strict offline tests green and add tests for each new tool, adapter and policy.
- Prompt-injection hardening: tool output is untrusted, and risky tools always require approval.
- Update README and `docs/`, add one-command start (`start-jarvis.ps1`), and keep the encrypted backup working.

## 6. Cost guardrails

- No credit card is added to any service. Prefer local to free-tier.
- Do not set `OPENAI_API_KEY` or AWS credentials. Do not enable `AGENT_ENABLE_LIVE_MODEL` for cloud providers.
- Free tiers are optional and rate-limited, and the system must work without them.
- Electricity is the only real cost. Ollama models unload when idle.

## 7. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Weak PC cannot run a good model | Use a 1–3B model, or a quantized 7B; the optional free cloud fallback covers heavy tasks |
| Python 3.14 wheel gaps | Isolated voice venv on 3.12 |
| Small local models call tools badly | Strict schemas, retry once, few tools per prompt, tool routing |
| Over-powerful agent | Existing approval and policy kernel, with deny by default |
| Scope creep | Ship P0–P2 first; each phase must be usable on its own |
| Free-tier changes | Local-first design, so no dependency on any free tier |

## 8. Definition of done (v1.0)

- Say "Jarvis, what's on my plate today?" and get a spoken, accurate answer from local data, offline.
- Open apps, search the web, set reminders and control the system by voice or text.
- Remembers your preferences across restarts.
- Fix-a-failing-test flow ends in a draft PR that you approved.
- All strict offline tests pass, and the total cost is ₹0.
