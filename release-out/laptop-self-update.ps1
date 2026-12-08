$ErrorActionPreference = "Stop"
$install = Join-Path $env:LOCALAPPDATA "Programs\Cascade"
$exe = Join-Path $install "Cascade.exe"
$before = (Get-Content (Join-Path $install "cascade.version") -Raw).Trim()
if ($before -ne "0.0.2fix3") { throw "expected 0.0.2fix3 before update, got $before" }

Get-Process Cascade -ErrorAction SilentlyContinue | ForEach-Object {
    $_.CloseMainWindow() | Out-Null
}
Start-Sleep -Seconds 2
Get-Process Cascade -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1

# Restart the installed client (product update check runs on startup).
Start-Process -FilePath $exe -WorkingDirectory $install
Start-Sleep -Seconds 4

# Same apply path as the in-app Update button (Cascade.exe --apply-payload).
$tmp = Join-Path $env:TEMP "cascade-self-update"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$zip = Join-Path $tmp "Cascade-payload.zip"
$sig = Join-Path $tmp "Cascade-payload.zip.sig"
$base = "https://github.com/aakraykov-maker/cascade-client/releases/latest/download"
Invoke-WebRequest -Uri "$base/Cascade-payload.zip" -OutFile $zip -UseBasicParsing
Invoke-WebRequest -Uri "$base/Cascade-payload.zip.sig" -OutFile $sig -UseBasicParsing

Get-Process Cascade -ErrorAction SilentlyContinue | ForEach-Object {
    $_.CloseMainWindow() | Out-Null
}
Start-Sleep -Seconds 2
Get-Process Cascade -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1

$p = Start-Process -FilePath $exe -ArgumentList @("--apply-payload", $zip, $install, "0") -WorkingDirectory $install -Wait -PassThru
if ($null -eq $p.ExitCode -or $p.ExitCode -ne 0) {
    throw "apply-payload exit $($p.ExitCode)"
}
$after = (Get-Content (Join-Path $install "cascade.version") -Raw).Trim()
if ($after -ne "0.0.2fix4") { throw "expected 0.0.2fix4 after update, got $after" }
Write-Output "UPDATE_OK"
Write-Output $after
