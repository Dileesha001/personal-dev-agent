# JARVIS v2.0 Desktop (.exe) & Holographic UI Task List

Companion to [JARVIS_WINDOWS_EXE_UI_BLUEPRINT.pdf](JARVIS_WINDOWS_EXE_UI_BLUEPRINT.pdf) and [JARVIS_PROJECT_PLAN.md](JARVIS_PROJECT_PLAN.md).  
Prerequisite: [JARVIS_TASK_LIST.md](JARVIS_TASK_LIST.md) (`J0–J8`, 61/61 complete on tag `v1.0`).

**Non-negotiable invariants:**
1. **₹0 / $0 forever:** Keep `dependencies = []` in `pyproject.toml` so `python -m personal_dev_agent.cost_audit` stays green (`core_dependencies_zero`). Keep AWS, OpenAI, EC2, and live paid gates blocked (`OPENAI_ALLOW_PAID=0`, `AGENT_ENABLE_LIVE_MODEL=0`).
2. **Strict CSP preserved:** `personal_dev_agent/web/api.py` keeps `default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'`. Zero CDN fonts/scripts and zero inline `<script>` or `style="..."`.
3. **Zero v1.0 regression:** Preserve all existing API routes and DOM IDs (`#workspace`, `#messages`, `#chat-form`, `#message`, `#send`, `#jarvis-orb`, `#mic-btn`, `#voice-mute-btn`, `#voice-speak-toggle`, `#model-provider`, `#stream-toggle`, `#tool-activity-panel`, `#action-review`) so `tests/test_ui_p5.py` and the full offline suite stay green.

Task IDs use `D` (`D0–D6`) to stay distinct from `T01–T51` and `J0–J8`.

---

## D0 — Desktop & UI Foundation
- [x] **D0-1** Add `[project.optional-dependencies] desktop = ["pywebview>=5.3", "pyinstaller>=6.11"]` in `pyproject.toml` while keeping `[project] dependencies = []` untouched. *(Done 2026-12-07: verified with `personal_dev_agent.cost_audit` `ok: true`, `INR 0 / $0`.)*
- [x] **D0-2** Create `personal_dev_agent/desktop/__init__.py` with a frozen-bundle path resolver (`sys._MEIPASS` when frozen, repo root otherwise) and a writable user-data resolver (`%LOCALAPPDATA%\JARVIS\data`, `config`, `logs` with repo-local override for tests). *(Done 2026-12-07: implemented `is_frozen`, `bundle_root`, `web_assets_dir`, `DesktopPaths`, `resolve_desktop_paths`, and `ensure_desktop_dirs`.)*
- [x] **D0-3** Update `personal_dev_agent/config.py` and `personal_dev_agent/state/store.py` / `memory/store.py` / `proactive/store.py` defaults to honor the desktop data directory when launched as `JARVIS.exe` so `Program Files` remains read-only. *(Done 2026-12-07: added `JARVIS_DATA_DIR` + frozen `%LOCALAPPDATA%\JARVIS\data` defaults in `config.py`, plus `data_dir` scoping in `MemoryStore`, `ProactiveStore`, `NotesTodoStore`, and `create_proactive_runtime`.)*
- [x] **D0-4** Update static asset loading in `personal_dev_agent/web/api.py` to resolve `web/` assets via the frozen-aware path helper and register new v2.0 static files (`/jarvis-face.js`, `/jarvis-splash.css`, `/jarvis-icon.svg`) in `ASSETS` under strict `default-src 'self'` CSP. *(Done 2026-12-07: added `_resolve_asset_bytes` using `web_assets_dir()` and registered CSP-safe v2.0 asset routes.)*
- [x] **D0-5** Add `GET /api/health/boot` in `personal_dev_agent/web/api.py` returning real initialization stages, percentages, and sub-service readiness (`kernel`, `server`, `ollama`, `tools`, `voice`, `ready`) without leaking secrets. *(Done 2026-12-07: added loopback-accessible `GET /api/health/boot` with 6 boot stages, 29-tool count, and owner-auth protection for secure/remote callers.)*
- [x] **D0-6** Create a glowing cyan arc-reactor application icon (`packaging/assets/jarvis.ico` multi-resolution 16–256px + `personal_dev_agent/web/jarvis-icon.svg`). *(Done 2026-12-07: generated 7-size `jarvis.ico` and vector `jarvis-icon.svg`, verified in `tests/test_desktop_d0.py`.)*

## D1 — Animated Splash & Boot Loading Screen (`images.png`)
- [x] **D1-1** Add the frameless dark-void splash overlay (`#jarvis-splash`) to `personal_dev_agent/web/index.html` and `personal_dev_agent/web/jarvis-ui.css` matching `images.png` (`#070B12` backdrop, centered layout, zero layout shift). *(Done 2026-12-07: added `#jarvis-splash` markup in `index.html` and opaque `#070B12` void backdrop in `jarvis-splash.css` with zero inline scripts/styles.)*
- [x] **D1-2** Implement the animated `J.A.R.V.I.S` glowing cyan wordmark (`Bahnschrift, "Segoe UI Semibold", sans-serif`), muted subtitle (`JUST A RATHER VERY INTELLIGENT SYSTEM`), and dual-ring rotating cyan arc reactor + pulsing center core. *(Done 2026-12-07: implemented `jarvis-logo-settle`/`jarvis-logo-glow` and rotating SVG arc-reactor rings + pulsing core in `jarvis-splash.css`.)*
- [x] **D1-3** Implement the electric-blue filling progress bar (`#00F0FF -> #2998FF` gradient with leading glow spark), percentage counter (`0%–100%`), stage label (`KERNEL INIT`, `CALIBRATING`, `NEURAL CORE`, `TOOL MATRIX`, `VOICE LINK`, `SYSTEM ONLINE`), and 6 synchronized step indicator dots. *(Done 2026-12-07: implemented GPU-scaled progress bar, ARIA progressbar attributes, percentage readout, and 6 `.splash-dot` indicators.)*
- [x] **D1-4** Wire splash progress in `personal_dev_agent/web/jarvis-ui.js` to poll `GET /api/health/boot` (or `window.pywebview.api` events in desktop mode), handling slow Ollama cold-starts and offline mock fallback gracefully without hanging. *(Done 2026-12-07: added `runBootSequence()`, `window.pywebview.api.get_boot_status` / `/api/health/boot` fetch with bounded retries, `401` immediate login reveal, and `jarvis:boot` event support.)*
- [x] **D1-5** Add a smooth `350ms` opacity/scale cross-dissolve from `#jarvis-splash` into the main talking-face HUD at `100%`, plus full `@media (prefers-reduced-motion: reduce)` support. *(Done 2026-12-07: added `.is-exiting` `350ms` dissolve, reduced-motion media rule + instant JS dismissal, verified in real Chrome `320px`/`390px`/`1280px` with 0 console/CSP errors.)*

## D2 — Procedural 3D Particle Talking-Face Engine (`images.jpg`)
- [x] **D2-1** Create `personal_dev_agent/web/jarvis-face.js` generating a zero-dependency 3D landmark point cloud (~2,200 vertices in a pre-allocated `Float32Array`: cranium, brows, eyes, nose bridge, cheekbones, upper/lower lips, jawline, and neck) matching the `images.jpg` aesthetic. *(Done 2026-12-08: deterministic 2,049-vertex `Float32Array` 3D face mesh in `jarvis-face.js`.)*
- [x] **D2-2** Build the hardware-accelerated 2D Canvas renderer using two pre-rendered offscreen cyan dot/halo sprite stamps (`ctx.drawImage` instead of per-particle `shadowBlur`) to sustain 60 FPS with zero per-frame GC allocation. *(Done 2026-12-08: pre-rendered radial dot/halo sprite sets drawn via `ctx.drawImage` with DPR clamped <= 2.)*
- [x] **D2-3** Implement all 5 reactive visual states synchronized with `setOrbState()` and `#jarvis-orb[data-state]`: `idle` (cyan 0.2 Hz breathing + subtle eye blinks), `listening` (emerald `#34F5C5` + mic pulse ring), `thinking` (amber `#F5B942` neural orbit drift), `speaking` (bright `#25E2FF` + jaw/lip displacement + waveform bars), and `muted` (dimmed `#F05D6C` + static lock). *(Done 2026-12-08: wired `setOrbState()` -> `window.jarvisFace.setState()` and `#jarvis-face-stage[data-state]` across all 5 states.)*
- [x] **D2-4** Add a 30 Hz RMS audio amplitude tracker in `personal_dev_agent/voice/streaming.py` and expose `GET /api/voice/amplitude` (SSE) in `personal_dev_agent/web/api.py` (proxied cleanly from loopback voice service) for real-time TTS lip-sync. *(Done 2026-12-08: added stdlib `compute_pcm16_rms` + `AmplitudeTracker` in `voice/streaming.py`, `/voice/amplitude` + `/voice/amplitude/stream` in `voice/service.py`, and `GET /api/voice/amplitude` SSE proxy in `web/api.py`.)*
- [x] **D2-5** Implement the SSE token-cadence syllable fallback in `jarvis-face.js` so streamed text replies from `/api/chat/stream` still drive smooth mouth articulation when the voice sidecar is offline or muted. *(Done 2026-12-08: added `pulseToken(delta)` and wired `/api/chat/stream` token deltas + `speechSynthesis.onboundary` in `jarvis-ui.js`.)*
- [x] **D2-6** Add subtle mouse-parallax yaw/pitch tracking, instant barge-in reset on Mic/hotkey press, and automatic `requestAnimationFrame` pause when `document.hidden` is true or the desktop window is minimized to tray (`< 0.5%` CPU, `0%` GPU idle). *(Done 2026-12-08: added pointer parallax, `bargeIn()`, `visibilitychange` + `jarvis:visibility` + `prefers-reduced-motion` pause/static rendering, verified in `tests/test_desktop_d2.py` and Chrome.)*

## D3 — Optimized Holographic HUD & Feature Parity
- [x] **D3-1** Upgrade `personal_dev_agent/web/index.html` and `jarvis-ui.css` into the full dark-HUD layout (`#0B0F23` face stage, frameless desktop titlebar with Model/Voice/Cost pills, left conversations & quick-commands rail, translucent streaming chat overlay, floating Mic/Mute/Speak/Send dock, and collapsible right telemetry drawer). *(Done 2026-12-08: upgraded `.hud-header`, 3-column `#workspace`, `.hud-quick-commands`, and collapsible `#hud-drawer` in `index.html` and `jarvis-ui.css`.)*
- [x] **D3-2** Batch SSE token DOM commits at 30 Hz in `jarvis-ui.js` and use `DocumentFragment` updates for `#messages` so rapid local Ollama streaming causes zero layout thrash. *(Done 2026-12-08: added `DocumentFragment` mount and 33ms `scheduleTokenDomFlush()`/`flushTokenDom()` in `sendStreamingMessage()`.)*
- [x] **D3-3** Organize the right telemetry drawer into clean tabs covering **Tool Activity & Approvals** (29 tools + risk badges + receipt viewer), **Memory** (facts/preferences/episodes, FTS5 search, "What do you know?", 1-click DPAPI encrypted backup/restore), **Proactive** (reminders, morning briefing trigger, system alerts, quiet hours), and **Dev Copilot** (repo inspect, host/Docker worker checks, diff review, draft PR proposals). *(Done 2026-12-08: added 4-tab `#hud-drawer` backed by `/api/memory/summary|search|backup`, `/api/proactive/summary|briefing`, and `/api/copilot/status`.)*
- [x] **D3-4** Restyle `#action-review` as a glassmorphic HUD modal preserving exact SHA-256 `plan_digest` + `plan_version` review and Approve/Reject/Revoke/Run controls for all risky tools (`write_file`, `delete_file`, `run_shell`, `git_commit`, `git_push`). *(Done 2026-12-08: styled `dialog#action-review` with `backdrop-filter: blur(12px)`, cyan rim, and color-coded decision buttons in `jarvis-ui.css`.)*
- [x] **D3-5** Implement seamless loopback auto-authentication for the `JARVIS.exe` WebView2 desktop window (using an in-memory ephemeral `>=32`-char `AGENT_OWNER_SECRET` set into the local session cookie) while keeping the restyled **Owner Access Secret** login form enforced for direct browser and Tailscale/Cloudflare remote access. *(Done 2026-12-08: added `OwnerAuth.issue_session()`, `POST /api/desktop/auto-login` gated by `desktop_bootstrap_token` on loopback only, and `attemptDesktopAutoLogin()` in `jarvis-ui.js`.)*
- [x] **D3-6** Verify responsive layout parity at `320px`, `390px`, `768px`, and `1360px` with compact `180px` mobile face header, bottom-sheet drawers, zero horizontal overflow, and `>= 44px` touch targets. *(Done 2026-12-08: verified in `tests/integration/browser_chat.mjs`, `verify_d3_hud.mjs`, and `tests/test_desktop_d3.py`.)*

## D4 — Native Windows Desktop Shell (`pywebview` + System Tray)
- [x] **D4-1** Create `personal_dev_agent/desktop/app.py` hosting a `pywebview` Edge WebView2 window (`1280×800`, min `960×640`, custom frameless titlebar drag/minimize/maximize/close JS API bridge, release-mode DevTools disabled). *(Done 2026-12-08: implemented `DesktopWindowConfig`, `DesktopJSBridge`, and lazy-imported `DesktopApp` with `[×]` hide-to-tray + `jarvis:visibility` event dispatch.)*
- [x] **D4-2** Implement Win32 single-instance enforcement (`CreateMutexW("Local\\JARVIS_Desktop_v2")`) that focuses the existing JARVIS window if launched a second time. *(Done 2026-12-08: added `SingleInstanceGuard` in `personal_dev_agent/desktop/lifecycle.py`.)*
- [x] **D4-3** Create `personal_dev_agent/desktop/launcher.py` with a Win32 Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) that starts and supervises the loopback Core server (`:8765`), optional `ollama serve` (`:11434`), and optional `.venv-voice` sidecar (`:8766`), guaranteeing zero orphan processes on exit or crash. *(Done 2026-12-08: added `Win32JobObject` + `ProcessSupervisor` in `lifecycle.py`, unified `launcher.py`, and `--desktop` flag in `personal_dev_agent/__main__.py`.)*
- [x] **D4-4** Upgrade `personal_dev_agent/web/tray.py` so clicking `[×]` minimizes to the Windows system tray and the tray menu supports *Show / Hide JARVIS*, *Toggle Mic Mute*, *Push-to-Talk* (`Ctrl+Shift+Space`), *Morning Briefing*, and *Quit JARVIS* (cleanly closing the Job Object). *(Done 2026-12-08: added `DESKTOP_MENU_ITEMS`, `toggle_window()`, `trigger_briefing()`, and custom `.ico` support while keeping 4-item legacy `MENU_ITEMS` intact.)*
- [x] **D4-5** Add an optional "Start JARVIS with Windows" toggle (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`) under user settings (off by default, no admin rights required). *(Done 2026-12-08: created `personal_dev_agent/desktop/autostart.py`, `GET/POST /api/settings/autostart`, and `#desktop-autostart-toggle` in the HUD Proactive drawer.)*

## D5 — Windows `.exe` Packaging & Installer
- [x] **D5-1** Create `packaging/jarvis.spec` targeting PyInstaller `--onedir --noconsole --icon=packaging/assets/jarvis.ico` with Windows version metadata (`JARVIS.exe` v2.0.0) and bundled `personal_dev_agent/web/` + `assets/`. *(Done 2026-12-08: created `packaging/jarvis_entry.py`, `packaging/version_info.txt`, and `packaging/jarvis.spec` excluding paid cloud SDKs and building `dist/JARVIS/JARVIS.exe`.)*
- [x] **D5-2** Create `packaging/build_exe.ps1` automating clean `uv` desktop-extra sync, `cost_audit.py` preflight, PyInstaller build to `dist/JARVIS/JARVIS.exe`, and SHA-256 manifest generation. *(Done 2026-12-08: created `packaging/build_exe.ps1` syncing into isolated `build/.venv-desktop` and writing `SHA256SUMS.txt` + `build-manifest.json`.)*
- [x] **D5-3** Document and optionally package the relocatable Python 3.12 voice sidecar (`dist/JARVIS/voice-runtime/`) so voice STT/TTS works out of the box when present and degrades cleanly to text + browser speech when omitted. *(Done 2026-12-08: enhanced `desktop/lifecycle.py` exe-dir voice discovery and created `packaging/package_voice_runtime.ps1` + `docs/windows-packaging.md`.)*
- [x] **D5-4** Create `packaging/jarvis_installer.iss` (Inno Setup, zero cost) to produce `JARVIS-Setup-2.0.exe` with Start Menu / Desktop shortcuts, optional auto-start checkbox, WebView2 runtime check, and clean uninstaller (preserving `%LOCALAPPDATA%\JARVIS\data` unless user opts to wipe). *(Done 2026-12-08: created per-user `packaging/jarvis_installer.iss` with WebView2 detection and data preservation prompt.)*
- [x] **D5-5** Add optional free local self-signed code-signing instructions (`New-SelfSignedCertificate` + `Set-AuthenticodeSignature`) in `docs/` so local Windows SmartScreen warnings are documented transparently. *(Done 2026-12-08: documented free self-signed Authenticode workflow and SmartScreen behavior in `docs/windows-packaging.md`.)*

## D6 — Verification, Profiling & v2.0 Release
- [ ] **D6-1** Add `tests/test_desktop_ui_v2.py` with offline tests for `GET /api/health/boot`, frozen `sys._MEIPASS` asset resolution, `%LOCALAPPDATA%` path isolation, strict CSP headers, `/api/voice/amplitude`, desktop loopback auth handoff, and all preserved v1.0 DOM IDs.
- [ ] **D6-2** Run the full existing offline test suite (`deployment/verify_offline.py --ci`, `tests/test_ui_p5.py`, `tests/test_tools_p2.py`, `tests/test_memory_p3.py`, `tests/test_voice_p4.py`, `tests/test_proactive_p6.py`, `tests/test_copilot_p7.py`, `tests/test_hardening_p8.py`) and verify zero regressions and zero skips.
- [ ] **D6-3** Run headless Chrome / WebView2 checks verifying `320px`, `390px`, `768px`, and `1360px` layouts, splash-to-HUD transition, 60 FPS active particle rendering, and `< 0.5%` CPU when minimized.
- [ ] **D6-4** Perform a clean-directory smoke test of `dist/JARVIS/JARVIS.exe` (with repo `.venv` deactivated) verifying splash boot, Ollama + mock fallback, tool execution, approval modal, tray minimize/restore, and zero orphan processes after Quit.
- [ ] **D6-5** Run `python -m personal_dev_agent.cost_audit` confirming `ok: true` and `cost: INR 0 / $0`.
- [ ] **D6-6** Update `README.md` and `docs/jarvis-operating-guide.md` for Windows `.exe` usage, then tag `v2.0`.

---

## Recommended Build Order (Milestones)
1. **Milestone 1 — Visual Prototype (`D0-4`, `D0-5`, `D1-1..D1-5`, `D2-1..D2-3`):** Splash screen (`images.png`) + talking-face canvas (`images.jpg`) working in browser mode first.
2. **Milestone 2 — Full HUD & Lip-Sync (`D2-4..D2-6`, `D3-1..D3-6`):** All v1.0 features wired into the holographic HUD with RMS/SSE lip-sync and `tests/test_ui_p5.py` green.
3. **Milestone 3 — Native Desktop & `.exe` (`D0-1..D0-3`, `D4-1..D4-5`, `D5-1..D5-4`):** Double-clickable `JARVIS.exe` + tray + Job Object + Inno Setup installer.
4. **Milestone 4 — Hardening & `v2.0` (`D6-1..D6-6`):** Offline suite, clean-folder `.exe` smoke test, cost audit, and release tag.

## Verification Commands
```powershell
# 1. Zero-cost & dependency guardrail audit
.\.venv\Scripts\python.exe -m personal_dev_agent.cost_audit

# 2. Strict offline CI suite (zero skips)
.\.venv\Scripts\python.exe deployment\verify_offline.py --ci

# 3. Desktop & UI v2.0 + P5 tests
.\.venv\Scripts\python.exe -m unittest tests.test_ui_p5 tests.test_desktop_ui_v2

# 4. Build standalone Windows executable
.\packaging\build_exe.ps1
```
