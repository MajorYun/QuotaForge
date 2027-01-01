$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_REPOSITORY -ne 'MajorYun/QuotaForge') { throw 'Only disposable hosted runner' }
$root = Join-Path $env:RUNNER_TEMP 'rc-fixture'
New-Item -ItemType Directory $root | Out-Null
$env:QF_DATA_DIR = "$root\data"
$env:QF_WORKSPACE_DIR = "$root\workspace"
$env:WEBVIEW2_USER_DATA_FOLDER = "$root\webview"
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = '--disable-gpu'
$old = "$root\v1.exe"
Invoke-WebRequest 'https://github.com/MajorYun/QuotaForge/releases/download/v1.0.0/QuotaForge_1.0.0_x64-setup.exe' -OutFile $old
if ((Get-FileHash $old).Hash -ne '4479a3a5084ea5f30a56e787faeb7b44a8f7294d0f1bd9b9c7e4458ad2e885b0') { throw 'V1 digest' }
function Invoke-Installer($exe, $arguments = '/S') {
    $p = Start-Process -FilePath $exe -ArgumentList $arguments -WindowStyle Hidden -PassThru
    if (!$p.WaitForExit(150000) -or $p.ExitCode) { throw 'Installer failed' }
}
function Get-Identity {
    Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' | Where-Object { $_.DisplayName -in @('QuotaForge 1', 'QuotaForge') }
}
function Test-Desktop($version) {
    $items = @(Get-Identity)
    if ($items.Count -ne 1) { throw 'Identity count' }
    $path = $items[0].InstallLocation.Trim('"')
    $exe = Join-Path $path 'quotaforge-desktop.exe'
    $app = Start-Process -FilePath $exe -WindowStyle Hidden -PassThru
    try {
        for ($i=0; $i -lt 90; $i++) {
            Start-Sleep 1
            if ($app.HasExited) { throw 'Desktop exited early' }
            try { $res = Invoke-RestMethod 'http://127.0.0.1:8765/api/health' -TimeoutSec 2 } catch { continue }
            if ($res.version -eq $version -and $app.MainWindowHandle -ne 0) { break }
            $app.Refresh()
        }
        if ($i -ge 90 -or @(Get-NetTCPConnection -LocalPort 8765 -State Listen).Count -ne 1) { throw 'Desktop health' }
        Write-Host "PASS desktop health and one listener $version"
    } finally {
        if (!$app.CloseMainWindow() -or !$app.WaitForExit(30000)) { throw 'Desktop shutdown failed' }
    }
    Start-Sleep 3
    if (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue) { throw 'Stale backend' }
    return $path
}

$rc = "$root\rc1.exe"
Invoke-WebRequest 'https://github.com/MajorYun/QuotaForge/releases/download/v1.1.0-rc.1/QuotaForge_1.1.0-rc.1_x64-setup.exe' -OutFile $rc
if ((Get-FileHash $rc).Hash -ne 'd510fa84ae0affe6dcdb39a3c47f706fedf47f1c44503b52f1a0e75f612aa4e2') { throw 'RC1 digest' }
$rc2 = "$root\rc2.exe"
Invoke-WebRequest 'https://github.com/MajorYun/QuotaForge/releases/download/v1.1.0-rc.2/QuotaForge_1.1.0-rc.2_x64-setup.exe' -OutFile $rc2
if ((Get-FileHash $rc2).Hash -ne 'ab16c0f482eb09ca80ecf7625a7e1c403626e972276e2ef1d64f94e285275a4e') { throw 'RC2 digest' }
$rc3 = "$root\rc3.exe"
Invoke-WebRequest 'https://github.com/MajorYun/QuotaForge/releases/download/v1.1.0-rc.3/QuotaForge_1.1.0-rc.3_x64-setup.exe' -OutFile $rc3
if ((Get-FileHash $rc3).Hash -ne 'dde826615723c244001af6ab151c04640bc2e645c84d87427f56a8151a5dd896') { throw 'RC3 digest' }
$version = (Get-Content 'frontend/src-tauri/tauri.conf.json' -Raw | ConvertFrom-Json).version
$setup = (Resolve-Path "frontend/release/QuotaForge_${version}_x64-setup.exe").Path
$first = 'D:\Work\QuotaForge'
$folders = @([Environment]::GetFolderPath('DesktopDirectory'), [Environment]::GetFolderPath('Programs'))
$ws = New-Object -ComObject WScript.Shell
foreach ($base in @('1.0.0','1.1.0-rc.1','1.1.0-rc.2','1.1.0-rc.3','clean')) {
    $env:QF_DATA_DIR = "$root\data-$base"
    $db = "$env:QF_DATA_DIR\quotaforge.db"
    if ($base -ne 'clean') {
        $previous = if ($base -eq '1.0.0') { $old } elseif ($base -eq '1.1.0-rc.1') { $rc } elseif ($base -eq '1.1.0-rc.2') { $rc2 } else { $rc3 }
        Invoke-Installer $previous "/S /D=$first"
        if ((Test-Desktop $base) -ne $first) { throw 'Custom location' }
        foreach ($folder in $folders) {
            $link = $ws.CreateShortcut("$folder\QuotaForge.lnk")
            $link.TargetPath = "$first\quotaforge-desktop.exe"
            $link.Save()
        }
        python -c "import sqlite3,sys; db=sqlite3.connect(sys.argv[1]); db.execute('create table rc_marker(id integer)'); db.execute('insert into rc_marker values(42)'); db.commit()" $db
        if ($LASTEXITCODE) { throw 'Fixture' }
    }
    Invoke-Installer $setup
    $second = Test-Desktop $version
    if ((Get-Identity).DisplayName -ne 'QuotaForge') { throw 'Display name' }
    foreach ($folder in $folders) {
        if ((Test-Path "$folder\QuotaForge 1.lnk") -or $ws.CreateShortcut("$folder\QuotaForge.lnk").TargetPath -ne "$second\quotaforge-desktop.exe") { throw 'Shortcut migration' }
    }
    if ($base -ne 'clean') {
        if ($first -ne $second) { throw 'Location changed' }
        python -c "import sqlite3,sys; assert sqlite3.connect(sys.argv[1]).execute('select id from rc_marker').fetchone()==(42,)" $db
        if ($LASTEXITCODE) { throw 'Data lost' }
    } else {
        python scripts/rc-bridge.py "$second\quotaforge-backend.exe"
        if ($LASTEXITCODE) { throw 'Bridge failed' }
    }
    Invoke-Installer "$second\uninstall.exe"
    for ($i=0; $i -lt 60; $i++) {
        if (!(Get-Identity) -and !(Test-Path "$second\quotaforge-desktop.exe")) { break }
        Start-Sleep 1
    }
    if ((Get-Identity) -or (Test-Path "$second\quotaforge-desktop.exe") -or !(Test-Path $db)) { throw 'Uninstall failed' }
    foreach ($folder in $folders) {
        if (Test-Path "$folder\QuotaForge.lnk") { throw 'Stale shortcut' }
    }
}
