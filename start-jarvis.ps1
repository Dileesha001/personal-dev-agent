<#
.SYNOPSIS
    One-command zero-cost local launcher for JARVIS (Ollama, core web API, optional voice service, optional tray).
#>
[CmdletBinding()]
param(
    [int]$Port = 8765,
    [int]$VoicePort = 8766,
    [string]$Model = "deepseek-v4-pro:latest",
    [switch]$NoVoice,
    [switch]$Tray,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

# Fail closed if any paid/live cloud gate is enabled in process env.
if ($env:OPENAI_ALLOW_PAID -eq "1" -or $env:AGENT_ENABLE_LIVE_MODEL -eq "1" -or $env:OPENAI_API_KEY) {
    Write-Error "Cost guardrail blocked startup: paid/live cloud variables must remain disabled."
    exit 2
}

$CorePython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $CorePython)) {
    Write-Error "Core Python environment not found at $CorePython. Run: uv sync --locked --python 3.14.7"
    exit 2
}

$VoicePython = Join-Path $RepoRoot ".venv-voice\Scripts\python.exe"
$VoiceAvailable = (-not $NoVoice) -and (Test-Path $VoicePython)

$env:MODEL_PROVIDER = "ollama"
$env:JARVIS_OLLAMA_URL = "http://127.0.0.1:11434"
$env:JARVIS_OLLAMA_MODEL = $Model
$env:JARVIS_VOICE_URL = "http://127.0.0.1:$VoicePort"
$env:AGENT_ENABLE_LIVE_MODEL = "0"
$env:OPENAI_ALLOW_PAID = "0"

$GeneratedSecret = $false
if (-not $env:AGENT_OWNER_SECRET -or $env:AGENT_OWNER_SECRET.Length -lt 32) {
    $bytes = New-Object byte[] 24
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    $env:AGENT_OWNER_SECRET = ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLowerInvariant()
    $GeneratedSecret = $true
}

function Test-LoopbackEndpoint {
    param([string]$Url)
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500)
    } catch {
        return $false
    }
}

$OllamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
$OllamaRunning = Test-LoopbackEndpoint "http://127.0.0.1:11434/api/tags"

$Plan = [ordered]@{
    ok                 = $true
    cost               = "0"
    web_url            = "http://127.0.0.1:$Port"
    voice_url          = "http://127.0.0.1:$VoicePort"
    ollama_url         = $env:JARVIS_OLLAMA_URL
    ollama_model       = $Model
    ollama_installed   = ($null -ne $OllamaCmd)
    ollama_running     = $OllamaRunning
    voice_enabled      = $VoiceAvailable
    tray_enabled       = [bool]$Tray
    owner_secret_ready = ($env:AGENT_OWNER_SECRET.Length -ge 32)
    ephemeral_secret   = $GeneratedSecret
}

if ($DryRun) {
    $Plan | ConvertTo-Json -Depth 4
    exit 0
}

$StartedProcs = New-Object System.Collections.Generic.List[System.Diagnostics.Process]

try {
    if (-not $OllamaRunning) {
        if ($null -ne $OllamaCmd) {
            Write-Host "Starting local Ollama server..."
            $ollamaProc = Start-Process -FilePath $OllamaCmd.Source -ArgumentList "serve" -WindowStyle Hidden -PassThru
            $StartedProcs.Add($ollamaProc)
            Start-Sleep -Seconds 2
        } else {
            Write-Warning "Ollama not found on PATH; JARVIS will automatically fall back to offline mock mode."
        }
    }

    if ($VoiceAvailable) {
        Write-Host "Starting JARVIS voice service on http://127.0.0.1:$VoicePort ..."
        $voiceProc = Start-Process -FilePath $VoicePython -ArgumentList @("-m", "personal_dev_agent.voice", "--port", "$VoicePort", "--core-port", "$Port") -NoNewWindow -PassThru
        $StartedProcs.Add($voiceProc)
    }

    if ($Tray) {
        Write-Host "Starting JARVIS system-tray launcher (Ctrl+Shift+Space)..."
        $trayProc = Start-Process -FilePath $CorePython -ArgumentList @("-m", "personal_dev_agent", "--tray", "--port", "$Port") -NoNewWindow -PassThru
        $StartedProcs.Add($trayProc)
    }

    if ($GeneratedSecret) {
        Write-Host ""
        Write-Host "Ephemeral session secret generated for this launch:" -ForegroundColor Yellow
        Write-Host "  $($env:AGENT_OWNER_SECRET)" -ForegroundColor Cyan
        Write-Host ""
    }
    Write-Host "Starting JARVIS core web UI on http://127.0.0.1:$Port (Ctrl+C to stop)..." -ForegroundColor Green
    & $CorePython -m personal_dev_agent --web --port "$Port"
    exit $LASTEXITCODE
} finally {
    foreach ($proc in $StartedProcs) {
        try {
            if ($null -ne $proc -and -not $proc.HasExited) {
                Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
            }
        } catch {
        }
    }
}
