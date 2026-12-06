$exe = Join-Path $env:LOCALAPPDATA "Programs\Cascade\Cascade.exe"
$bytes = [System.IO.File]::ReadAllBytes($exe)
$text = [System.Text.Encoding]::Unicode.GetString($bytes) + [System.Text.Encoding]::ASCII.GetString($bytes)
Write-Output ("HAS_FIX4=" + ($text.Contains("0.0.2fix4")))
Write-Output ("HAS_FIX3=" + ($text.Contains("0.0.2fix3")))
Get-Content (Join-Path $env:LOCALAPPDATA "Programs\Cascade\cascade.version")
Get-Process Cascade -ErrorAction SilentlyContinue | Select-Object Id | Format-Table | Out-String
