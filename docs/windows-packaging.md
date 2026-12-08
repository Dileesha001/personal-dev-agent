# Windows `.exe` Packaging, Voice Runtime & Local Code-Signing Guide

JARVIS v2.0 ships as a zero-cost, offline-first Windows desktop bundle (`dist/JARVIS/JARVIS.exe`) with an optional Inno Setup installer (`dist/JARVIS-Setup-2.0.0.exe`).

---

## 1. Build Prerequisites (Zero Cloud Cost)

- **Windows 10 / 11 (x64)** with **Microsoft Edge WebView2 Evergreen Runtime** (pre-installed on Windows 11).
- **Python 3.14** virtual environment (`.venv`) and `uv` (installed in `.venv`).
- Optional **Inno Setup 6** (`ISCC.exe`) if compiling `JARVIS-Setup-2.0.0.exe`.
- Optional **Python 3.12 `.venv-voice`** if bundling offline voice STT/TTS (`personal_dev_agent/voice/requirements-voice.txt`).

All core `[project] dependencies` in `pyproject.toml` remain `[]` (`₹0 / $0`). The desktop dependencies (`pywebview`, `pyinstaller`) live under `[project.optional-dependencies] desktop` and are synced exclusively into gitignored `build\.venv-desktop`.

---

## 2. Building `dist/JARVIS/JARVIS.exe`

```powershell
# Default build: syncs isolated build\.venv-desktop, builds dist\JARVIS\JARVIS.exe, emits SHA256SUMS.txt
.\packaging\build_exe.ps1

# Fast rebuild without re-syncing uv
.\packaging\build_exe.ps1 -SkipSync

# Include optional Python 3.12 voice sidecar beside JARVIS.exe (when .venv-voice exists)
.\packaging\build_exe.ps1 -IncludeVoiceRuntime

# Build EXE + Inno Setup installer (requires Inno Setup 6)
.\packaging\build_exe.ps1 -BuildInstaller
```

Verify output integrity:

```powershell
Get-FileHash .\dist\JARVIS\JARVIS.exe -Algorithm SHA256
Get-Content .\dist\JARVIS\SHA256SUMS.txt | Select-String "JARVIS.exe"
.\dist\JARVIS\JARVIS.exe --check
```

---

## 3. Optional Relocatable Voice Runtime (`dist/JARVIS/voice-runtime/`)

Because Python 3.14 wheels for some local speech packages lag, voice STT/TTS runs in an optional Python 3.12 sidecar:

1. Create `.venv-voice` with Python 3.12 and install `personal_dev_agent\voice\requirements-voice.txt`.
2. Package it beside `JARVIS.exe`:

```powershell
.\packaging\package_voice_runtime.ps1
```

This creates `dist\JARVIS\voice-runtime\` containing `Scripts\python.exe` and `app\personal_dev_agent\`.

- **When present:** `ProcessSupervisor` automatically discovers `voice-runtime\Scripts\python.exe` (or `voice-runtime\python.exe`) next to `JARVIS.exe`, binds it under the Win32 Job Object on `127.0.0.1:8766`, and stops it cleanly on exit.
- **When omitted:** `JARVIS.exe` starts immediately with zero errors and degrades cleanly to streaming text chat + browser Web Speech API synthesis/recognition.

---

## 4. Windows Installer (`JARVIS-Setup-2.0.0.exe`)

Compile with Inno Setup 6:

```powershell
ISCC.exe .\packaging\jarvis_installer.iss
```

Installer design:
- **Per-user install (`PrivilegesRequired=lowest`):** Installs cleanly into `{autopf}\JARVIS` without requiring Administrator elevation.
- **Optional tasks (off by default):** Desktop shortcut and *Start JARVIS with Windows* (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`).
- **WebView2 runtime check:** Warns if Microsoft Edge WebView2 Evergreen Runtime (`{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}`) is absent.
- **User data safety:** Uninstalling removes application binaries only and preserves `%LOCALAPPDATA%\JARVIS\data` (SQLite state, memory, notes, DPAPI backups) unless you explicitly click **Yes** when prompted.

---

## 5. Free Local Self-Signed Code Signing (Optional, `₹0 / $0`)

Because JARVIS does not purchase a commercial EV/OV certificate (`₹0 / $0` constraint), Windows Defender SmartScreen shows **"Windows protected your PC / Unknown publisher"** when running an unsigned `JARVIS.exe` downloaded or copied from another machine (`More info -> Run anyway`).

For local single-owner testing on your own PC, you can create a **free self-signed Authenticode certificate** in your local certificate store:

```powershell
# 1. Create a local Code Signing certificate in CurrentUser\My (no admin required)
$cert = New-SelfSignedCertificate `
    -Type CodeSigningCert `
    -Subject "CN=JARVIS Local Owner" `
    -CertStoreLocation "Cert:\CurrentUser\My" `
    -NotAfter (Get-Date).AddYears(2)

# 2. Trust your own public certificate locally on THIS PC only
Export-Certificate -Cert $cert -FilePath .\build\jarvis-local-signing.cer
Import-Certificate -FilePath .\build\jarvis-local-signing.cer -CertStoreLocation "Cert:\CurrentUser\Root"
Import-Certificate -FilePath .\build\jarvis-local-signing.cer -CertStoreLocation "Cert:\CurrentUser\TrustedPublisher"

# 3. Sign JARVIS.exe (and optional installer) locally
Set-AuthenticodeSignature -FilePath .\dist\JARVIS\JARVIS.exe -Certificate $cert -HashAlgorithm SHA256

# 4. Recompute SHA256SUMS.txt if you signed after packaging
(Get-FileHash .\dist\JARVIS\JARVIS.exe -Algorithm SHA256).Hash.ToLowerInvariant()
```

> **Transparency note:** Self-signed certificates remove signature warnings **only on the machine where the public certificate was explicitly trusted (`CurrentUser\Root`)**. Other machines will still display SmartScreen warnings unless signed with a public CA certificate. Never commit `.pfx`, `.pem`, `.key`, or `.cer` certificates into git.
