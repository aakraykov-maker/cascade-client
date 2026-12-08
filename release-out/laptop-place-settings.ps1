$ErrorActionPreference = "Stop"
$dir = Join-Path $env:LOCALAPPDATA "CascadeClient"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
Copy-Item -Force (Join-Path $env:TEMP "cascade-laptop-settings.json") (Join-Path $dir "settings.json")
$copy = Join-Path $env:USERPROFILE "Desktop\Cascade-0.0.2fix3"
if (Test-Path $copy) { Write-Output "COPY_STILL_THERE" } else { Write-Output "COPY_GONE" }
Get-Content (Join-Path $env:LOCALAPPDATA "Programs\Cascade\cascade.version")
if (Test-Path (Join-Path $env:LOCALAPPDATA "Programs\Cascade\Cascade.exe")) { Write-Output "EXE_OK" } else { Write-Output "EXE_MISSING" }
