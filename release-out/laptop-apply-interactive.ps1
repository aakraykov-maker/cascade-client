$ErrorActionPreference = "Stop"
Get-Process Cascade -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2
$install = Join-Path $env:LOCALAPPDATA "Programs\Cascade"
$exe = Join-Path $install "Cascade.exe"
$zip = Join-Path $env:TEMP "cascade-self-update\Cascade-payload.zip"
$sig = Join-Path $env:TEMP "cascade-self-update\Cascade-payload.zip.sig"
if (-not (Test-Path $zip)) { throw "missing zip" }
if (-not (Test-Path $sig)) { throw "missing sig" }
$tr = "`"$exe`" --apply-payload `"$zip`" `"$install`" 0"
$tn = "CascadeClientApplyOnce"
cmd /c "schtasks /Delete /TN $tn /F >nul 2>&1"
$create = schtasks.exe /Create /TN $tn /TR $tr /SC ONCE /ST 23:59 /F /IT /RL LIMITED
if ($LASTEXITCODE -ne 0) { throw "schtasks create failed" }
schtasks.exe /Run /TN $tn | Out-Null
if ($LASTEXITCODE -ne 0) { throw "schtasks run failed" }
$deadline = (Get-Date).AddSeconds(90)
$after = ""
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    if (Test-Path (Join-Path $install "cascade.version")) {
        $after = (Get-Content (Join-Path $install "cascade.version") -Raw).Trim()
        if ($after -eq "0.0.2fix4") { break }
    }
}
cmd /c "schtasks /Delete /TN $tn /F >nul 2>&1"
if ($after -ne "0.0.2fix4") { throw "update did not reach 0.0.2fix4, got $after" }
Write-Output "UPDATE_OK"
Write-Output $after
