<#
.SYNOPSIS
    Packages the optional Python 3.12 local voice sidecar into dist\JARVIS\voice-runtime\.
.DESCRIPTION
    Copies a local .venv-voice runtime plus the zero-dependency personal_dev_agent voice package
    into a relocatable folder beside JARVIS.exe. If -Optional is passed and .venv-voice is absent,
    the script logs a notice and exits 0 so JARVIS.exe degrades cleanly to text + Web Speech.
#>
[CmdletBinding()]
param(
    [string]$SourceVenv = ".venv-voice",
    [string]$OutputDir = "dist\JARVIS\voice-runtime",
    [switch]$Optional
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$SourcePath = if ([System.IO.Path]::IsPathRooted($SourceVenv)) { $SourceVenv } else { Join-Path $RepoRoot $SourceVenv }
$TargetPath = if ([System.IO.Path]::IsPathRooted($OutputDir)) { $OutputDir } else { Join-Path $RepoRoot $OutputDir }

if (-not (Test-Path (Join-Path $SourcePath "Scripts\python.exe"))) {
    if ($Optional) {
        Write-Host "[JARVIS] Optional voice runtime not found at $SourcePath; skipping voice-runtime (text + browser speech fallback remains active)."
        exit 0
    }
    throw "Voice sidecar venv not found at '$SourcePath'. Create .venv-voice with Python 3.12 and install personal_dev_agent\voice\requirements-voice.txt first."
}

if (Test-Path $TargetPath) {
    Remove-Item -Path $TargetPath -Recurse -Force
}
New-Item -ItemType Directory -Path $TargetPath -Force | Out-Null

# Copy venv files cleanly without bytecode or stray local state
$robocopyArgs = @(
    $SourcePath,
    $TargetPath,
    "/E",
    "/R:2",
    "/W:1",
    "/XD", "__pycache__", ".pytest_cache", ".mypy_cache", "data", "logs",
    "/XF", "*.pyc", "*.pyo", "*.sqlite*", "*.db", ".env", ".env.*"
)
$null = & robocopy @robocopyArgs
if ($LASTEXITCODE -ge 8) {
    throw "robocopy failed copying voice runtime (exit code $LASTEXITCODE)."
}
$global:LASTEXITCODE = 0

# Copy the pure-Python personal_dev_agent package into voice-runtime\app so frozen execution works standalone
$AppPkgTarget = Join-Path $TargetPath "app\personal_dev_agent"
New-Item -ItemType Directory -Path $AppPkgTarget -Force | Out-Null
$PkgSource = Join-Path $RepoRoot "personal_dev_agent"
$null = & robocopy $PkgSource $AppPkgTarget /E /R:2 /W:1 /XD __pycache__ live /XF *.pyc *.pyo development.js
if ($LASTEXITCODE -ge 8) {
    throw "robocopy failed copying personal_dev_agent app sources (exit code $LASTEXITCODE)."
}
$global:LASTEXITCODE = 0

$manifest = @{
    source_venv = ".venv-voice"
    entrypoint = "Scripts\python.exe -m personal_dev_agent.voice"
    python_relpath = "Scripts\python.exe"
    app_pythonpath = "app"
    cost = 'INR 0 / $0'
    generated_utc = [DateTime]::UtcNow.ToString("o")
} | ConvertTo-Json -Depth 4
Set-Content -Path (Join-Path $TargetPath "voice-runtime-manifest.json") -Value $manifest -Encoding UTF8

Write-Host "[JARVIS] Packaged optional voice runtime -> $TargetPath"
