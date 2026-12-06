Get-FileHash -Algorithm SHA256 (Join-Path $env:LOCALAPPDATA "Programs\Cascade\Cascade.exe") | Format-List Algorithm, Hash
(Get-Item (Join-Path $env:LOCALAPPDATA "Programs\Cascade\Cascade.exe")).Length
(Get-Item (Join-Path $env:LOCALAPPDATA "Programs\Cascade\Cascade.exe")).LastWriteTime
