$ErrorActionPreference = "Continue"
$install = Join-Path $env:LOCALAPPDATA "Programs\Cascade"
$exe = Join-Path $install "Cascade.exe"
$zip = Join-Path $env:TEMP "cascade-self-update\Cascade-payload.zip"
$tr = "`"$exe`" --apply-payload `"$zip`" `"$install`" 0"
$tn = "CascadeClientApplyOnce"
cmd /c "schtasks /Delete /TN $tn /F >nul 2>&1"
Write-Output "TR=$tr"
schtasks.exe /Create /TN $tn /TR $tr /SC ONCE /ST 23:59 /F /IT /RL LIMITED
Write-Output "CREATE=$LASTEXITCODE"
schtasks.exe /Run /TN $tn
Write-Output "RUN=$LASTEXITCODE"
Start-Sleep -Seconds 8
schtasks.exe /Query /TN $tn /V /FO LIST
Write-Output "VERSION="
Get-Content (Join-Path $install "cascade.version")
cmd /c "schtasks /Delete /TN $tn /F >nul 2>&1"
