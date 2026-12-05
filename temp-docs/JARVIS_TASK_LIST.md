# JARVIS Task List

Companion to [JARVIS_PROJECT_PLAN.md](JARVIS_PROJECT_PLAN.md). Rule: cost stays at â‚¹0, with no paid keys and no AWS.
Ids use `J` to avoid clashing with the existing `T01â€“T51` tasks.

## P0 â€” Foundation
- [x] **J0-1** Check hardware (RAM, GPU, disk) and pick a model size. *(Done 2026-12-05: Ryzen 7 7735HS, 15.2 GB RAM, RTX 4050 6GB-class laptop GPU reporting 4 GB, E: 324 GB free. Pick: 3B-4B models on GPU, 7B quantized on CPU/partial offload.)*
- [x] **J0-2** Move `.setup-temp/` out of the repo or git-ignore it. Keep `docs/evidence`. *(Done: already git-ignored with 0 tracked files, 9,100 files / 341 MB; left in place because docs and scripts reference it.)*
- [ ] **J0-3** *(BLOCKED: AWS login session expired; browser sign-in in `aws login` timed out. Read-only check script is ready.)* Confirm the AWS stacks are shut down. Follow `docs/recovery-and-teardown.md` if not, and do not deploy anything.
- [x] **J0-4** Install Ollama and pull a chat model and `nomic-embed-text`. *(Done 2026-12-06: Ollama 0.40.21 + `deepseek-v4-pro:latest` verified at 17.3 tok/s with `think: false`; `nomic-embed-text` deferred to P3.)*
- [ ] **J0-5** *(DEFERRED: waiting on Python 3.12 installation; only needed for P4 Voice, does not block P1–P3.)* Create the voice venv on Python 3.12 (`.venv-voice`) and test the mic and speakers.
- [x] **J0-6** Add `JARVIS_*` config names to `config.py` and `.env.example`. *(Done 2026-12-06: added `JARVIS_OLLAMA_URL`, `JARVIS_OLLAMA_MODEL`, `JARVIS_OLLAMA_THINK`, `JARVIS_ASSISTANT_NAME`, `JARVIS_USER_TITLE` with strict validation.)*
- [x] **J0-7** Create a `jarvis` git branch and run the baseline offline tests (all green). *(Done 2026-12-06: switched to `jarvis` branch; `tests/github` 75/75, `tests/aws` 36/36, `tests/bedrock` 7/7, `test_config` 9/9 passed; `tests` ran 475 with 1 pre-existing Windows symlink privilege error `WinError 1314` and 1 skip.)*

## P1 â€” Real brain
- [ ] **J1-1** Implement `adapters/models/ollama.py` against `contract.py`.
- [ ] **J1-2** Add streaming responses.
- [ ] **J1-3** Map Ollama tool calls to the existing tool loop.
- [ ] **J1-4** Allow the `ollama` provider in config validation with zero cost. Keep AWS and OpenAI blocked.
- [ ] **J1-5** Fall back to mock when Ollama is unreachable.
- [ ] **J1-6** Offline tests with a fake Ollama server.
- [ ] **J1-7** Add the CLI flag `--model ollama` and a web setting for it.

## P2 â€” Tools
- [ ] **J2-1** Build the tool registry (name, schema, risk, approval mode, timeout).
- [ ] **J2-2** Read-only tools: time, system status, battery, disk.
- [ ] **J2-3** Web tools: DuckDuckGo search, Wikipedia, Open-Meteo weather, RSS news.
- [ ] **J2-4** File tools: list, read and search inside the allow-listed workspace.
- [ ] **J2-5** App tools: open an app or URL, volume, media keys, clipboard.
- [ ] **J2-6** Notes and todo tools (SQLite).
- [ ] **J2-7** Risky tools (approval required): write or delete file, run shell command, git commit or push.
- [ ] **J2-8** Shell command allow-list and a deny-list with redaction of output.
- [ ] **J2-9** Tests for the schema, policy and approval path of every tool.

## P3 â€” Memory and persona
- [ ] **J3-1** Memory tables (facts, preferences, episodes) and migrations.
- [ ] **J3-2** FTS5 search, then embeddings with Ollama.
- [ ] **J3-3** Auto-summarise old conversations.
- [ ] **J3-4** The "remember", "forget" and "what do you know about me" commands.
- [ ] **J3-5** J.A.R.V.I.S. system prompt and tone, with a configurable name and user title.
- [ ] **J3-6** Context builder: relevant memories plus recent chat, within token limits.
- [ ] **J3-7** Tests for memory and redaction.

## P4 â€” Voice
- [ ] **J4-1** Voice service skeleton (local HTTP or WebSocket to the core).
- [ ] **J4-2** Push-to-talk hotkey, then wake word (openWakeWord).
- [ ] **J4-3** STT with faster-whisper.
- [ ] **J4-4** TTS with Piper, with a Windows SAPI fallback.
- [ ] **J4-5** Stream the reply to speech sentence by sentence.
- [ ] **J4-6** Barge-in, mute and a visible mic indicator.
- [ ] **J4-7** Latency tuning (target: under 3 s to first spoken word).

## P5 â€” UI
- [ ] **J5-1** Streaming chat in the web UI.
- [ ] **J5-2** Mic button and an animated orb for listening, thinking and speaking.
- [ ] **J5-3** Tool-activity panel and approval cards.
- [ ] **J5-4** System-tray launcher and global hotkey.
- [ ] **J5-5** Optional phone access via Tailscale or Cloudflare Tunnel, with owner login kept.
- [ ] **J5-6** Mobile layout check.

## P6 â€” Proactive
- [ ] **J6-1** Local scheduler and a jobs table.
- [ ] **J6-2** Reminders and timers with Windows toast notifications.
- [ ] **J6-3** Morning briefing (weather, tasks, reminders).
- [ ] **J6-4** System alerts (battery, disk, high CPU).
- [ ] **J6-5** Read-only GitHub digest using a free fine-grained token.
- [ ] **J6-6** Quiet hours and notification settings.

## P7 â€” Dev copilot
- [ ] **J7-1** Connect the local brain to the worker (Docker or host). Skip EC2.
- [ ] **J7-2** The repo-inspect, edit, test, diff-review flow.
- [ ] **J7-3** Draft-PR publication after exact approval, reusing `github/publication_*`.
- [ ] **J7-4** Voice and text commands for dev tasks ("run the tests", "summarise the diff").
- [ ] **J7-5** End-to-end acceptance on a throwaway repo.

## P8 â€” Harden and release
- [ ] **J8-1** Prompt-injection tests (tool output treated as untrusted).
- [ ] **J8-2** Strict offline suite green in CI with no skips.
- [ ] **J8-3** `start-jarvis.ps1` one-command launcher (Ollama, core and voice).
- [ ] **J8-4** Backup and restore of memory with the existing encrypted backup.
- [ ] **J8-5** Update README, `docs/` and an operating guide for JARVIS.
- [ ] **J8-6** Final cost audit: no paid keys, no cloud resources, no card on file.
- [ ] **J8-7** Tag `v1.0`.

## Suggested first week
1. J0-1, J0-4, J0-7
2. J1-1 to J1-4 (a real answer from a local model)
3. J2-1, J2-2, J2-3 (first useful tools)

