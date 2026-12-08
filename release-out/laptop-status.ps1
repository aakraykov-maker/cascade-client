Get-Content (Join-Path $env:LOCALAPPDATA "Programs\Cascade\cascade.version") -ErrorAction SilentlyContinue
Write-Output "---"
Get-Process Cascade -ErrorAction SilentlyContinue | Select-Object Id, ProcessName | Format-Table | Out-String
Write-Output "---"
if (Test-Path (Join-Path $env:TEMP "cascade-self-update")) {
    Get-ChildItem (Join-Path $env:TEMP "cascade-self-update") | Select-Object Name, Length | Format-Table | Out-String
} else {
    Write-Output "NO_UPDATE_TMP"
}
