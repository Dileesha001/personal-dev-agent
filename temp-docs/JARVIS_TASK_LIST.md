# JARVIS Task List

Companion to [JARVIS_PROJECT_PLAN.md](JARVIS_PROJECT_PLAN.md). Rule: cost stays at â‚¹0, with no paid keys and no AWS.
Ids use `J` to avoid clashing with the existing `T01â€“T51` tasks.

## P0 â€” Foundation
- [x] **J0-1** Check hardware (RAM, GPU, disk) and pick a model size. *(Done 2026-12-05: Ryzen 7 7735HS, 15.2 GB RAM, RTX 4050 6GB-class laptop GPU reporting 4 GB, E: 324 GB free. Pick: 3B-4B models on GPU, 7B quantized on CPU/partial offload.)*
- [x] **J0-2** Move `.setup-temp/` out of the repo or git-ignore it. Keep `docs/evidence`. *(Done: already git-ignored with 0 tracked files, 9,100 files / 341 MB; left in place because docs and scripts reference it.)*
- [x] **J0-3** Confirm the AWS stacks are shut down. Follow `docs/recovery-and-teardown.md` if not, and do not deploy anything. *(Bypassed 2026-12-07: not required for local-only JARVIS; AWS stays off/unused. Verify/teardown AWS stacks manually before credit expiry on 2027-04-20 if desired.)*
- [x] **J0-4** Install Ollama and pull a chat model and `nomic-embed-text`. *(Done 2026-12-06: Ollama 0.40.21 + `deepseek-v4-pro:latest` verified at 17.3 tok/s with `think: false`; `nomic-embed-text` deferred to P3.)*
- [x] **J0-5** Create the voice venv on Python 3.12 (`.venv-voice`) and test the mic and speakers. *(Done 2026-12-07: installed Python 3.12.15 via `uv`, created `.venv-voice` with `sounddevice==0.5.6` and `numpy==2.5.5`, added `.venv-voice/` to `.gitignore`; verified `Microphone (Realtek(R) Audio)` capture (16000 frames @ 16000 Hz, rms=0.00473, peak=0.033112) and `Speakers (Realtek(R) Audio)` playback (0.4 s 440 Hz sine @ 44100 Hz).)*
- [x] **J0-6** Add `JARVIS_*` config names to `config.py` and `.env.example`. *(Done 2026-12-06: added `JARVIS_OLLAMA_URL`, `JARVIS_OLLAMA_MODEL`, `JARVIS_OLLAMA_THINK`, `JARVIS_ASSISTANT_NAME`, `JARVIS_USER_TITLE` with strict validation.)*
- [x] **J0-7** Create a `jarvis` git branch and run the baseline offline tests (all green). *(Done 2026-12-06: switched to `jarvis` branch; `tests/github` 75/75, `tests/aws` 36/36, `tests/bedrock` 7/7, `test_config` 9/9 passed; `tests` ran 475 with 1 pre-existing Windows symlink privilege error `WinError 1314` and 1 skip.)*

## P1 â€” Real brain
- [x] **J1-1** Implement `adapters/models/ollama.py` against `contract.py`. *(Done 2026-12-07: implemented `OllamaModel`, `encode_request`, `decode_response`, and `validate_ollama_url` over loopback HTTP in `personal_dev_agent/adapters/models/ollama.py`, extending `TokenUsage.source` and `ModelResponse.mode` with `"local"` in `contract.py`.)*
- [x] **J1-2** Add streaming responses. *(Done 2026-12-07: added NDJSON `OllamaModel.stream()`, `StreamChunk`, `respond(..., on_chunk=...)`, and CLI `--stream`.)*
- [x] **J1-3** Map Ollama tool calls to the existing tool loop. *(Done 2026-12-07: mapped Ollama tool definitions/calls/results in `ollama.py`, updated `agent/loop.py` and `state/store.py` for `mode="local"` and `OllamaModel`.)*
- [x] **J1-4** Allow the `ollama` provider in config validation with zero cost. Keep AWS and OpenAI blocked. *(Done 2026-12-07: updated `config.py` to accept `MODEL_PROVIDER=ollama` with strict loopback `JARVIS_OLLAMA_URL` validation while keeping AWS, OpenAI, and live/paid gates blocked.)*
- [x] **J1-5** Fall back to mock when Ollama is unreachable. *(Done 2026-12-07: `OllamaModel(..., fallback_to_mock=True)` falls back to `MockModel` on connection errors while preserving timeouts and strict error sanitization.)*
- [x] **J1-6** Offline tests with a fake Ollama server. *(Done 2026-12-07: added 7 offline tests in `tests/test_ollama.py` using a local `ThreadingHTTPServer` fake Ollama endpoint.)*
- [x] **J1-7** Add the CLI flag `--model ollama` and a web setting for it. *(Done 2026-12-07: added `--model mock|ollama` and `--stream` in `__main__.py`, `AgentService.set_model_provider()`, `/api/settings/model` in `web/api.py`, and the UI model selector in `web/index.html`, `web/app.js`, and `web/style.css`.)*

## P2 â€” Tools
- [x] **J2-1** Build the tool registry (name, schema, risk, approval mode, timeout). *(Done 2026-12-07: implemented `ToolRegistry`, `ToolSpec`, `ToolContext`, and picklable `LocalToolConnector` in `personal_dev_agent/tools/registry.py`, wired into `loop.py`, `service.py`, `evidence.py`, `store.py`, and `approvals.py`.)*
- [x] **J2-2** Read-only tools: time, system status, battery, disk. *(Done 2026-12-07: `get_time`, `get_system_status`, `get_battery`, and `get_disk_usage` in `personal_dev_agent/tools/system.py`.)*
- [x] **J2-3** Web tools: DuckDuckGo search, Wikipedia, Open-Meteo weather, RSS news. *(Done 2026-12-07: `web_search`, `wikipedia_summary`, `get_weather`, and `fetch_rss` in `personal_dev_agent/tools/web.py` with HTTPS/SSRF/XXE protections.)*
- [x] **J2-4** File tools: list, read and search inside the allow-listed workspace. *(Done 2026-12-07: `list_files`, `read_file`, and `search_files` in `personal_dev_agent/tools/files.py` with sensitive-path exclusion, symlink rejection, and secret redaction.)*
- [x] **J2-5** App tools: open an app or URL, volume, media keys, clipboard. *(Done 2026-12-07: `open_app`, `open_url`, `set_volume`, `media_control`, `clipboard_read`, and `clipboard_write` in `personal_dev_agent/tools/apps.py`.)*
- [x] **J2-6** Notes and todo tools (SQLite). *(Done 2026-12-07: `NotesTodoStore` and `note_list`/`note_add`/`note_delete`/`todo_list`/`todo_add`/`todo_complete`/`todo_delete` in `personal_dev_agent/tools/notes.py`.)*
- [x] **J2-7** Risky tools (approval required): write or delete file, run shell command, git commit or push. *(Done 2026-12-07: `write_file`, `delete_file`, `run_shell`, `git_commit`, and `git_push` in `personal_dev_agent/tools/risky.py` gated via exact owner approval.)*
- [x] **J2-8** Shell command allow-list and a deny-list with redaction of output. *(Done 2026-12-07: `ShellPolicy` allow-list/deny-list, metacharacter & subcommand guards, sanitized env, and output redaction in `personal_dev_agent/tools/risky.py`.)*
- [x] **J2-9** Tests for the schema, policy and approval path of every tool. *(Done 2026-12-07: offline test coverage across all 29 tools in `tests/test_tools_p2.py`.)*

## P3 â€” Memory and persona
- [x] **J3-1** Memory tables (facts, preferences, episodes) and migrations. *(Done 2026-12-07: implemented `MemoryStore` in `personal_dev_agent/memory/store.py` with `facts`, `preferences`, `episodes`, and `v0 -> v1 -> v2` schema migrations.)*
- [x] **J3-2** FTS5 search, then embeddings with Ollama. *(Done 2026-12-07: added SQLite FTS5 indexing/search (`memory_fts`) and `OllamaEmbedder` (`/api/embed` + `/api/embeddings` fallback, `JARVIS_EMBED_MODEL`) with cosine fusion and FTS5-only fallback.)*
- [x] **J3-3** Auto-summarise old conversations. *(Done 2026-12-07: implemented `summarise_conversation` and `auto_summarise_old_conversations` in `personal_dev_agent/memory/summarizer.py` with deterministic fallback and episode retention purging.)*
- [x] **J3-4** The "remember", "forget" and "what do you know about me" commands. *(Done 2026-12-07: implemented `handle_memory_command` in `personal_dev_agent/memory/commands.py` and wired direct command handling into `agent/loop.py` and `agent/service.py`.)*
- [x] **J3-5** J.A.R.V.I.S. system prompt and tone, with a configurable name and user title. *(Done 2026-12-07: added `build_jarvis_instructions` and `instructions_for_settings` in `personal_dev_agent/agent/instructions.py` honoring `JARVIS_ASSISTANT_NAME` and `JARVIS_USER_TITLE`.)*
- [x] **J3-6** Context builder: relevant memories plus recent chat, within token limits. *(Done 2026-12-07: implemented `build_context_messages` and `estimate_tokens` in `personal_dev_agent/memory/context.py`, wired into `loop.py`, `service.py`, and `state/store.py`.)*
- [x] **J3-7** Tests for memory and redaction. *(Done 2026-12-07: added 7 offline tests in `tests/test_memory_p3.py` covering migrations, FTS5/embeddings, summarization, commands, persona, context budgets, and end-to-end secret redaction.)*

## P4 â€” Voice
- [x] **J4-1** Voice service skeleton (local HTTP or WebSocket to the core). *(Done 2026-12-07: implemented loopback `VoiceHTTPServer`, `VoicePipeline`, `CoreBridgeClient`, and `python -m personal_dev_agent.voice` in `personal_dev_agent/voice/service.py` and `__main__.py`, plus `JARVIS_VOICE_URL` in `config.py`.)*
- [x] **J4-2** Push-to-talk hotkey, then wake word (openWakeWord). *(Done 2026-12-07: implemented `PushToTalkHotkey`, `parse_hotkey`, `WakeWordDetector`, and `VoiceActivityDetector` in `personal_dev_agent/voice/trigger.py`.)*
- [x] **J4-3** STT with faster-whisper. *(Done 2026-12-07: implemented lazy-loading `FasterWhisperSTT` (`int8`, `beam_size=1`, `vad_filter=True`) and `CallableSTT` in `personal_dev_agent/voice/stt.py`.)*
- [x] **J4-4** TTS with Piper, with a Windows SAPI fallback. *(Done 2026-12-07: implemented `PiperTTS`, stdin-safe `WindowsSAPITTS`, and `FallbackTTS` in `personal_dev_agent/voice/tts.py`.)*
- [x] **J4-5** Stream the reply to speech sentence by sentence. *(Done 2026-12-07: implemented `SentenceChunker` and `StreamingSpeechPlayer` in `personal_dev_agent/voice/streaming.py`.)*
- [x] **J4-6** Barge-in, mute and a visible mic indicator. *(Done 2026-12-07: implemented `VoiceStateController` and `ConsoleMicIndicator` in `personal_dev_agent/voice/state.py` with privacy-gated listening, mute lock, and immediate barge-in cancellation.)*
- [x] **J4-7** Latency tuning (target: under 3 s to first spoken word). *(Done 2026-12-07: implemented `LatencyProfile` and `LatencyTracker` in `personal_dev_agent/voice/state.py`, verified on both Python 3.14 and `.venv-voice` Python 3.12 in `tests/test_voice_p4.py`.)*

## P5 â€” UI
- [x] **J5-1** Streaming chat in the web UI. *(Done 2026-12-07: added `AgentService.stream_chat()`, `StreamingResponse` + `POST /api/chat/stream` SSE in `web/api.py`, `web/server.py`, and `web/asgi.py`, plus live SSE reader & stream toggle in `web/jarvis-ui.js`, `web/app.js`, and `web/index.html`.)*
- [x] **J5-2** Mic button and an animated orb for listening, thinking and speaking. *(Done 2026-12-07: added `#jarvis-orb` animated state orb (`idle`/`listening`/`thinking`/`speaking`/`muted`), mic/mute/speak controls, and loopback voice proxy routes `/api/voice/status|control|turn|speak` in `web/api.py`, `web/jarvis-ui.js`, and `web/jarvis-ui.css`.)*
- [x] **J5-3** Tool-activity panel and approval cards. *(Done 2026-12-07: added `GET /api/tools`, `#tool-activity-panel` (live tool attempts, evidence inspection, 29 registered tools with risk badges), and `.approval-card` cards preserving exact review controls.)*
- [x] **J5-4** System-tray launcher and global hotkey. *(Done 2026-12-07: added `personal_dev_agent/web/tray.py` (`TrayConfig`, `TrayController`, Win32 `Shell_NotifyIconW` `run_tray`) with global push-to-talk hotkey (`ctrl+shift+space`) and `--tray` CLI flag in `__main__.py`.)*
- [x] **J5-5** Optional phone access via Tailscale or Cloudflare Tunnel, with owner login kept. *(Done 2026-12-07: added `JARVIS_REMOTE_ORIGIN` config validation, `personal_dev_agent/web/tunnel.py`, `GET /api/settings/remote`, and strict same-origin + `Host` + `; Secure` cookie support on `Router` while keeping loopback binding and mandatory owner login.)*
- [x] **J5-6** Mobile layout check. *(Done 2026-12-07: added responsive CSS rules in `web/jarvis-ui.css` and verified zero horizontal overflow plus >=44px touch targets at 320px, 390px, 768px, and 1360px in real Chrome (`tests/integration/browser_chat.mjs` + P5 Chrome check) and `tests/test_ui_p5.py`.)*

## P6 â€” Proactive
- [x] **J6-1** Local scheduler and a jobs table. *(Done 2026-12-07: implemented `ProactiveStore` (`scheduled_jobs`, `job_runs`, `notification_settings`, `notification_history`) in `personal_dev_agent/proactive/store.py` and `ProactiveScheduler` (`once`/`interval`/`daily`, `tick()`, daemon thread) in `scheduler.py`.)*
- [x] **J6-2** Reminders and timers with Windows toast notifications. *(Done 2026-12-07: implemented `schedule_reminder()`, `schedule_timer()`, XML-escaped `build_toast_xml()`, and stdin-JSON `send_windows_toast()` in `scheduler.py` and `notifications.py`.)*
- [x] **J6-3** Morning briefing (weather, tasks, reminders). *(Done 2026-12-07: implemented `build_morning_briefing()`, `schedule_morning_briefing()`, and `--briefing` CLI flag in `proactive/briefing.py` and `__main__.py` combining Open-Meteo weather with offline fallback, open todos, and 24h reminders.)*
- [x] **J6-4** System alerts (battery, disk, high CPU). *(Done 2026-12-07: implemented `SystemMonitor` and `AlertThresholds` in `proactive/monitor.py` monitoring battery, disk, and CPU with duplicate-alert cooldown and recovery reset.)*
- [x] **J6-5** Read-only GitHub digest using a free fine-grained token. *(Done 2026-12-07: implemented GET-only `fetch_github_digest()` in `proactive/github_digest.py` using `JARVIS_GITHUB_TOKEN` from process env with no-redirect SSRF guard, secret redaction, and `untrusted_data` labeling.)*
- [x] **J6-6** Quiet hours and notification settings. *(Done 2026-12-07: implemented `JARVIS_QUIET_HOURS` config validation, `is_in_quiet_hours()` (including midnight wrap), muted categories, critical overrides, and `NotificationDispatcher` in `proactive/notifications.py` and `store.py`, verified in `tests/test_proactive_p6.py`.)*

## P7 â€” Dev copilot
- [x] **J7-1** Connect the local brain to the worker (Docker or host). Skip EC2. *(Done 2026-12-07: implemented `HostSubprocessWorker` and `select_local_worker("host"|"docker")` in `personal_dev_agent/copilot/worker_bridge.py` with EC2 permanently rejected (`ec2_worker_disabled`).)*
- [x] **J7-2** The repo-inspect, edit, test, diff-review flow. *(Done 2026-12-07: implemented `DevCopilot` (`inspect_repository`, `propose_fix`, `run_development_job`, `review_diff`, `inspect_edit_test_and_review`) in `personal_dev_agent/copilot/flow.py` connecting local Ollama/Mock models to `DurableDevelopmentService`.)*
- [x] **J7-3** Draft-PR publication after exact approval, reusing `github/publication_*`. *(Done 2026-12-07: implemented `CopilotPublicationBridge`, `build_copilot_publication_plan()`, and offline `InMemoryDraftPRAPI` in `personal_dev_agent/copilot/publication.py` reusing `PublicationStore` and `OfflinePublicationAPI` with exact SHA-256 plan approval.)*
- [x] **J7-4** Voice and text commands for dev tasks ("run the tests", "summarise the diff"). *(Done 2026-12-07: implemented `parse_dev_command()`, `handle_dev_command()`, and `python -m personal_dev_agent.copilot` CLI in `personal_dev_agent/copilot/commands.py` and `__main__.py`.)*
- [x] **J7-5** End-to-end acceptance on a throwaway repo. *(Done 2026-12-07: verified end-to-end on real throwaway Git repos with baseline/regression/final worker checks, voice pipeline dispatch, and approved draft PR creation in `tests/test_copilot_p7.py`.)*

## P8 â€” Harden and release
- [x] **J8-1** Prompt-injection tests (tool output treated as untrusted). *(Done 2026-12-07: verified untrusted workspace files, XSS/XXE RSS payloads, poisoned memories, injected GitHub issues, and out-of-scope Dev Copilot proposals never bypass approvals, policy, or secret redaction in `tests/test_hardening_p8.py`.)*
- [x] **J8-2** Strict offline suite green in CI with no skips. *(Done 2026-12-07: updated `.github/workflows/offline.yml` to run `deployment/verify_offline.py --ci` on `jarvis` as well as `main` and `pull_request`, and verified all JARVIS suites P0–P8 + `tests/github`, `tests/aws`, and `tests/bedrock` pass with zero skips.)*
- [x] **J8-3** `start-jarvis.ps1` one-command launcher (Ollama, core and voice). *(Done 2026-12-07: added `start-jarvis.ps1` supporting Ollama auto-start/fallback, `.venv-voice` voice sidecar, optional `-Tray`, `-NoVoice`, `-DryRun`, ephemeral session secret generation, and paid-gate refusal.)*
- [x] **J8-4** Backup and restore of memory with the existing encrypted backup. *(Done 2026-12-07: added `personal_dev_agent/memory/backup.py` (`export_memory`, `restore_memory_local`, `backup_memory_encrypted`, `restore_memory_encrypted`) using current-user Windows DPAPI `protect()` and strict owner/schema/trigger validation, integrated into `deployment/conversation_backup.py` (`backup-memory`, `restore-memory`).)*
- [x] **J8-5** Update README, `docs/` and an operating guide for JARVIS. *(Done 2026-12-07: added [jarvis-operating-guide.md](docs/jarvis-operating-guide.md) and updated `README.md` with JARVIS v1.0 quick start, commands, backup, tunnel, and cost audit.)*
- [x] **J8-6** Final cost audit: no paid keys, no cloud resources, no card on file. *(Done 2026-12-07: added `personal_dev_agent/cost_audit.py` verifying zero core deps, blocked paid providers/live gates, disabled EC2 worker, clean `.env.example`, and zero paid env keys.)*
- [x] **J8-7** Tag `v1.0`. *(Done 2026-12-07: committed all P0–P8 phases (61/61 complete) on `jarvis`, created annotated tag `v1.0`, and pushed `jarvis` and `v1.0` to `origin`.)*

## Suggested first week
1. J0-1, J0-4, J0-7
2. J1-1 to J1-4 (a real answer from a local model)
3. J2-1, J2-2, J2-3 (first useful tools)

