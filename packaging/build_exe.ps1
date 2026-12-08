<#
.SYNOPSIS
    Automated zero-cost build pipeline for JARVIS.exe (v2.0.0) and optional Inno Setup installer.
.DESCRIPTION
    1. Runs personal_dev_agent.cost_audit preflight (must return "ok": true, INR 0 / $0).
    2. Syncs the locked desktop extra (pywebview + pyinstaller) into isolated build\.venv-desktop via uv.
    3. Builds dist\JARVIS\JARVIS.exe using packaging\jarvis.spec (--onedir --noconsole).
    4. Optionally bundles dist\JARVIS\voice-runtime\ if -IncludeVoiceRuntime is set.
    5. Writes dist\JARVIS\SHA256SUMS.txt and dist\JARVIS\build-manifest.json.
    6. Optionally compiles dist\JARVIS-Setup-<Version>.exe when -BuildInstaller is set and ISCC.exe exists.
#>
[CmdletBinding()]
param(
    [switch]$SkipSync,
    [switch]$IncludeVoiceRuntime,
    [switch]$BuildInstaller,
    [switch]$DryRun,
    [string]$Version = "2.0.0"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$CorePython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$BuildRoot = Join-Path $RepoRoot "build"
$BuildVenv = Join-Path $BuildRoot ".venv-desktop"
$BuildPython = Join-Path $BuildVenv "Scripts\python.exe"
$PyInstallerExe = Join-Path $BuildVenv "Scripts\pyinstaller.exe"
$DistDir = Join-Path $RepoRoot "dist\JARVIS"
$SpecPath = Join-Path $PSScriptRoot "jarvis.spec"
$InstallerIss = Join-Path $PSScriptRoot "jarvis_installer.iss"
$VoiceScript = Join-Path $PSScriptRoot "package_voice_runtime.ps1"

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE`: $FilePath $($Arguments -join ' ')"
    }
}

function Resolve-UvRunner {
    $venvUv = Join-Path $RepoRoot ".venv\Scripts\uv.exe"
    if (Test-Path $venvUv) {
        return @{ exe = $venvUv; prefix = @() }
    }
    $pathUv = Get-Command uv -ErrorAction SilentlyContinue
    if ($null -ne $pathUv) {
        return @{ exe = $pathUv.Source; prefix = @() }
    }
    if (Test-Path $CorePython) {
        $null = & $CorePython -m uv --version 2>$null
        if ($LASTEXITCODE -eq 0) {
            return @{ exe = $CorePython; prefix = @("-m", "uv") }
        }
    }
    throw "Could not find uv. Install uv or run inside .venv with uv available."
}

function Resolve-InnoCompiler {
    $cmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($null -ne $cmd) {
        return $cmd.Source
    }
    foreach ($candidate in @(
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe"
    )) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }
    return $null
}

Push-Location $RepoRoot
try {
    $preflightPython = if (Test-Path $CorePython) { $CorePython } else { (Get-Command python -ErrorAction Stop).Source }
    Write-Host "[JARVIS] 1/5 Running cost_audit preflight..."
    $auditJson = & $preflightPython -m personal_dev_agent.cost_audit
    if ($LASTEXITCODE -ne 0) {
        throw "cost_audit preflight failed."
    }
    $audit = $auditJson | ConvertFrom-Json
    if (-not $audit.ok) {
        throw "cost_audit reported ok=false; aborting build."
    }

    if ($DryRun) {
        Write-Host "[JARVIS] DryRun active; preflight passed ($($audit.cost))."
        exit 0
    }

    if (-not $SkipSync) {
        $uvRunner = Resolve-UvRunner
        New-Item -ItemType Directory -Path $BuildRoot -Force | Out-Null
        Write-Host "[JARVIS] 2/5 Syncing locked desktop environment -> $BuildVenv ..."
        $prevUvEnv = $env:UV_PROJECT_ENVIRONMENT
        $env:UV_PROJECT_ENVIRONMENT = $BuildVenv
        try {
            $syncArgs = @($uvRunner.prefix + @("sync", "--locked", "--extra", "desktop"))
            Invoke-Checked -FilePath $uvRunner.exe -Arguments $syncArgs
        }
        finally {
            if ($null -eq $prevUvEnv) {
                Remove-Item Env:UV_PROJECT_ENVIRONMENT -ErrorAction SilentlyContinue
            }
            else {
                $env:UV_PROJECT_ENVIRONMENT = $prevUvEnv
            }
        }
    }
    else {
        Write-Host "[JARVIS] 2/5 Skipping uv sync (-SkipSync)."
    }

    if (-not (Test-Path $PyInstallerExe)) {
        throw "PyInstaller not found at '$PyInstallerExe'. Run without -SkipSync first."
    }

    Write-Host "[JARVIS] 3/5 Building dist\JARVIS\JARVIS.exe via PyInstaller..."
    Invoke-Checked -FilePath $PyInstallerExe -Arguments @(
        "--noconfirm",
        "--clean",
        "--distpath", (Join-Path $RepoRoot "dist"),
        "--workpath", (Join-Path $BuildRoot "pyinstaller"),
        $SpecPath
    )

    $ExePath = Join-Path $DistDir "JARVIS.exe"
    if (-not (Test-Path $ExePath)) {
        throw "Expected executable missing at '$ExePath'."
    }

    $voiceBundled = $false
    if ($IncludeVoiceRuntime) {
        Write-Host "[JARVIS] 4/5 Checking optional voice sidecar runtime..."
        Invoke-Checked -FilePath "powershell.exe" -Arguments @(
            "-NoProfile",
            "-ExecutionPolicy", "Bypass",
            "-File", $VoiceScript,
            "-Optional",
            "-OutputDir", (Join-Path $DistDir "voice-runtime")
        )
        $voiceBundled = Test-Path (Join-Path $DistDir "voice-runtime\Scripts\python.exe")
    }
    else {
        Write-Host "[JARVIS] 4/5 Voice runtime omitted (text + Web Speech ready; pass -IncludeVoiceRuntime to bundle)."
    }

    Write-Host "[JARVIS] 5/5 Generating SHA256SUMS.txt and build-manifest.json..."
    $SumsPath = Join-Path $DistDir "SHA256SUMS.txt"
    $ManifestPath = Join-Path $DistDir "build-manifest.json"
    Remove-Item -Path $SumsPath, $ManifestPath -ErrorAction SilentlyContinue

    $files = Get-ChildItem -Path $DistDir -File -Recurse | Sort-Object FullName
    $prefixLen = $DistDir.TrimEnd('\', '/').Length + 1
    $sumLines = New-Object System.Collections.Generic.List[string]
    foreach ($file in $files) {
        $rel = $file.FullName.Substring($prefixLen).Replace('\', '/')
        $hash = (Get-FileHash -Path $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        $sumLines.Add("$hash  $rel")
    }
    Set-Content -Path $SumsPath -Value $sumLines -Encoding Ascii

    $exeHash = (Get-FileHash -Path $ExePath -Algorithm SHA256).Hash.ToLowerInvariant()
    $manifest = @{
        app = "J.A.R.V.I.S"
        version = $Version
        exe = "JARVIS.exe"
        exe_sha256 = $exeHash
        file_count = $files.Count
        voice_runtime_bundled = $voiceBundled
        cost = 'INR 0 / $0'
        built_utc = [DateTime]::UtcNow.ToString("o")
    } | ConvertTo-Json -Depth 4
    Set-Content -Path $ManifestPath -Value $manifest -Encoding UTF8

    if ($BuildInstaller) {
        $iscc = Resolve-InnoCompiler
        if ($null -eq $iscc) {
            throw "Inno Setup 6 compiler (ISCC.exe) not found. Install Inno Setup 6 or omit -BuildInstaller."
        }
        Write-Host "[JARVIS] Compiling Inno Setup installer JARVIS-Setup-$Version.exe..."
        Invoke-Checked -FilePath $iscc -Arguments @(
            "/DMyAppVersion=$Version",
            $InstallerIss
        )
    }

    Write-Host "[JARVIS] Build complete: $ExePath (sha256: $exeHash)"
}
finally {
    Pop-Location
}
