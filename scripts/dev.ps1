#requires -Version 5.1
<#
Development launcher: backend uvicorn --reload + frontend Vite dev server.
#>
param(
    [int]$Port = 8765
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

& (Join-Path $PSScriptRoot "start.ps1") -InstallOnly -SkipFrontendBuild
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$venvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not $env:QF_HOST) { $env:QF_HOST = "127.0.0.1" }
$env:QF_PORT = "$Port"
$backend = Start-Process -FilePath $venvPy `
    -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", $env:QF_HOST, "--port", "$Port", "--reload") `
    -WorkingDirectory (Join-Path $Root "backend") -PassThru
Write-Host "[QuotaForge] backend (reload) pid=$($backend.Id) -> http://127.0.0.1:$Port"

try {
    $frontend = Join-Path $Root "frontend"
    if (Test-Path (Join-Path $frontend "package.json")) {
        Push-Location $frontend
        try {
            if (-not (Test-Path "node_modules")) { & npm install --no-audit --no-fund }
            & npm run dev
        } finally {
            Pop-Location
        }
    } else {
        Write-Host "[QuotaForge] frontend/package.json not found; backend is running. Press Ctrl+C to stop."
        Wait-Process -Id $backend.Id
    }
} finally {
    if ($backend -and -not $backend.HasExited) {
        Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
    }
}
