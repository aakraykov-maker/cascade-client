$ErrorActionPreference = "Stop"
Get-Process Cascade -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 1
$cmdPath = Join-Path $env:TEMP "cascade-apply.cmd"
$log = Join-Path $env:TEMP "cascade-apply.log"
$lines = @(
    "@echo off"
    "echo START> `"$log`""
    "`"%LOCALAPPDATA%\Programs\Cascade\Cascade.exe`" --apply-payload `"%TEMP%\cascade-self-update\Cascade-payload.zip`" `"%LOCALAPPDATA%\Programs\Cascade`" 0"
    "echo EXIT %ERRORLEVEL%>> `"$log`""
)
Set-Content -Path $cmdPath -Value $lines -Encoding ASCII
$tn = "CascadeClientApplyOnce"
cmd /c "schtasks /Delete /TN $tn /F >nul 2>&1"
schtasks.exe /Create /TN $tn /TR $cmdPath /SC ONCE /ST 23:59 /F /IT /RL LIMITED
if ($LASTEXITCODE -ne 0) { throw "create failed" }
schtasks.exe /Run /TN $tn
if ($LASTEXITCODE -ne 0) { throw "run failed" }
$deadline = (Get-Date).AddSeconds(120)
do {
    Start-Sleep -Seconds 3
    if (Test-Path $log) {
        $text = Get-Content $log -Raw
        if ($text -match "EXIT ") { break }
    }
} while ((Get-Date) -lt $deadline)
cmd /c "schtasks /Delete /TN $tn /F >nul 2>&1"
Write-Output "LOG"
if (Test-Path $log) { Get-Content $log } else { Write-Output "NO_LOG" }
Write-Output "VERSION"
Get-Content (Join-Path $env:LOCALAPPDATA "Programs\Cascade\cascade.version")
