$ErrorActionPreference = "Stop"
Get-Process Cascade -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2
$install = Join-Path $env:LOCALAPPDATA "Programs\Cascade"
$exe = Join-Path $install "Cascade.exe"
$tmp = Join-Path $env:TEMP "cascade-self-update"
$zip = Join-Path $tmp "Cascade-payload.zip"
$sig = Join-Path $tmp "Cascade-payload.zip.sig"
if (-not (Test-Path $zip)) { throw "missing payload zip" }
if (-not (Test-Path $sig)) { throw "missing payload sig" }
$p = Start-Process -FilePath $exe -ArgumentList @("--apply-payload", $zip, $install, "0") -WorkingDirectory $install -PassThru
$ok = $p.WaitForExit(120000)
if (-not $ok) {
    $p.Kill()
    throw "apply-payload timed out"
}
if ($p.ExitCode -ne 0) { throw "apply-payload exit $($p.ExitCode)" }
$after = (Get-Content (Join-Path $install "cascade.version") -Raw).Trim()
if ($after -ne "0.0.2fix4") { throw "expected 0.0.2fix4 after update, got $after" }
Write-Output "UPDATE_OK"
Write-Output $after
