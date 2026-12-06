$ErrorActionPreference = "Stop"
$setup = Join-Path $env:TEMP "CascadeSetup.exe"
$uri = "https://github.com/aakraykov-maker/cascade-client/releases/latest/download/CascadeSetup.exe"
Invoke-WebRequest -Uri $uri -OutFile $setup -UseBasicParsing
$dest = Join-Path $env:LOCALAPPDATA "Programs\Cascade"
$env:CASCADE_INSTALL_DIR = $dest
$p = Start-Process -FilePath $setup -Wait -PassThru
if ($null -eq $p.ExitCode -or $p.ExitCode -ne 0) {
    throw "CascadeSetup exit $($p.ExitCode)"
}
$verPath = Join-Path $dest "cascade.version"
if (-not (Test-Path $verPath)) { throw "missing cascade.version" }
$ver = (Get-Content $verPath -Raw).Trim()
if ($ver -ne "0.0.2fix3") { throw "unexpected version $ver" }
$exe = Join-Path $dest "Cascade.exe"
if (-not (Test-Path $exe)) { throw "missing Cascade.exe" }
$w = New-Object -ComObject WScript.Shell
$sm = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\DarkM cascade-client"
New-Item -ItemType Directory -Force -Path $sm | Out-Null
$s = $w.CreateShortcut((Join-Path $sm "DarkM cascade-client.lnk"))
$s.TargetPath = $exe
$s.WorkingDirectory = $dest
$s.IconLocation = $exe
$s.Save()
$desk = Join-Path $env:USERPROFILE "Desktop\DarkM cascade-client.lnk"
$s2 = $w.CreateShortcut($desk)
$s2.TargetPath = $exe
$s2.WorkingDirectory = $dest
$s2.IconLocation = $exe
$s2.Save()
$copy = Join-Path $env:USERPROFILE "Desktop\Cascade-0.0.2fix3"
if (Test-Path $copy) {
    Remove-Item -Recurse -Force $copy
}
Write-Output "INSTALL_OK"
Write-Output $dest
Write-Output $ver
