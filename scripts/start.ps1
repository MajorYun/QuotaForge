#requires -Version 5.1
<#
QuotaForge one-click launcher for Windows.
Checks Python / Git, prepares .venv, installs backend dependencies, builds the
frontend when sources are present, then serves the app on 127.0.0.1.
#>
param(
    [int]$Port = 8765,
    [switch]$NoBrowser,
    [switch]$SkipFrontendBuild,
    [switch]$InstallOnly,
    [switch]$Reinstall
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
Write-Host "[QuotaForge] workspace: $Root"

function Fail([string]$Message) {
    Write-Host "[QuotaForge][ERROR] $Message" -ForegroundColor Red
    exit 1
}

# --- Locate the virtual environment interpreter path ------------------------
$venvDir = Join-Path $Root ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"

# --- Python ---------------------------------------------------------------
# Candidates: QF_PYTHON override, an existing .venv interpreter, then system Python.
# The Windows Store "python.exe" stub fails the version probe and is skipped.
function Get-PythonMinor([string]$exe, [string[]]$prefix) {
    try {
        $out = & $exe @prefix -c "import sys; print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) {
            return [int]($out | Select-Object -Last 1)
        }
    } catch { }
    return 0
}

$candidates = @()
if ($env:QF_PYTHON) { $candidates += @{ exe = $env:QF_PYTHON; prefix = @() } }
if (Test-Path $venvPy) { $candidates += @{ exe = $venvPy; prefix = @() } }
$candidates += @{ exe = "python"; prefix = @() }
$candidates += @{ exe = "python3"; prefix = @() }
$candidates += @{ exe = "py"; prefix = @("-3") }

$pyCmd = $null
$pyPrefix = @()
$pyVer = 0
foreach ($c in $candidates) {
    $v = Get-PythonMinor $c.exe $c.prefix
    if ($v -ge 311) { $pyCmd = $c.exe; $pyPrefix = $c.prefix; $pyVer = $v; break }
}
if (-not $pyCmd) {
    Fail "Python 3.11+ was not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') or set the QF_PYTHON environment variable to python.exe, then re-run."
}
& $pyCmd @pyPrefix -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) { Fail "Python 3.11 or newer is required." }
Write-Host "[QuotaForge] python: $pyCmd (3.$($pyVer - 300))"

# --- Git ------------------------------------------------------------------
$gitOk = $false
try {
    & git --version *> $null
    if ($LASTEXITCODE -eq 0) { $gitOk = $true }
} catch { }
if (-not $gitOk) { Fail "Git was not found in PATH. Install Git from https://git-scm.com/downloads first." }

# --- Virtual environment ---------------------------------------------------
if ($Reinstall -and (Test-Path $venvDir)) {
    Write-Host "[QuotaForge] removing existing .venv (-Reinstall) ..."
    Remove-Item -Recurse -Force $venvDir
}
if (-not (Test-Path $venvPy)) {
    Write-Host "[QuotaForge] creating virtual environment .venv ..."
    & $pyCmd @pyPrefix -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { Fail "Failed to create .venv" }
}

$req = Join-Path $Root "backend\requirements.txt"
$hashFile = Join-Path $venvDir ".requirements.sha256"
$newHash = (Get-FileHash $req -Algorithm SHA256).Hash
$oldHash = ""
if (Test-Path $hashFile) { $oldHash = (Get-Content $hashFile -ErrorAction SilentlyContinue | Out-String).Trim() }
if ($Reinstall -or ($newHash -ne $oldHash)) {
    Write-Host "[QuotaForge] installing backend dependencies ..."
    & $venvPy -m pip install --upgrade pip --quiet
    & $venvPy -m pip install -r $req --quiet
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed. Check your network / proxy settings." }
    Set-Content -Path $hashFile -Value $newHash -Encoding ASCII
} else {
    Write-Host "[QuotaForge] backend dependencies are up to date."
}

# --- Frontend build (optional) ---------------------------------------------
$distIndex = Join-Path $Root "frontend\dist\index.html"
$pkg = Join-Path $Root "frontend\package.json"
$skipBuild = $SkipFrontendBuild -or $InstallOnly
if (-not $skipBuild -and -not (Test-Path $distIndex) -and (Test-Path $pkg)) {
    $npmCmd = Get-Command npm -ErrorAction SilentlyContinue
    if ($npmCmd) {
        Write-Host "[QuotaForge] building frontend (npm install + npm run build) ..."
        Push-Location (Join-Path $Root "frontend")
        try {
            & npm install --no-audit --no-fund
            if ($LASTEXITCODE -eq 0) { & npm run build }
            if ($LASTEXITCODE -ne 0) {
                Write-Host "[QuotaForge][WARN] frontend build failed; starting in API-only mode (http://127.0.0.1:$Port/docs)." -ForegroundColor Yellow
            }
        } finally {
            Pop-Location
        }
    } else {
        Write-Host "[QuotaForge][WARN] npm not found; skipping frontend build (API-only mode)." -ForegroundColor Yellow
    }
}

if ($InstallOnly) {
    Write-Host "[QuotaForge] dependencies installed."
    exit 0
}

# --- Start backend ----------------------------------------------------------
if (-not $env:QF_HOST) { $env:QF_HOST = "127.0.0.1" }
$env:QF_PORT = "$Port"
$url = "http://127.0.0.1:$Port"
Write-Host "[QuotaForge] starting on $url  (API docs: $url/docs)"
Write-Host "[QuotaForge] press Ctrl+C to stop."

if (-not $NoBrowser) {
    Start-Job -ScriptBlock {
        param($u)
        Start-Sleep -Seconds 3
        Start-Process $u
    } -ArgumentList $url | Out-Null
}

Push-Location (Join-Path $Root "backend")
try {
    & $venvPy -m uvicorn app.main:app --host $env:QF_HOST --port $Port
} finally {
    Pop-Location
}
