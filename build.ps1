$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$pinned = "314ef85ceff7a847c8c44d99cbfabfb906b1c00e227655ad38b1dbbb2aa563a3"
$exe = Join-Path $PSScriptRoot "bin\sing-box.exe"
if (-not (Test-Path $exe)) { throw "missing bin\sing-box.exe" }
$hash = (Get-FileHash -Algorithm SHA256 $exe).Hash.ToLower()
if ($hash -ne $pinned) { throw "sing-box hash mismatch" }
$env:CASCADE_SKIP_TUN = "1"
$tests = @(
  "test_version.py","test_pack_payload.py","test_payload_security.py","test_store_profile.py",
  "test_update_check.py","test_engine_helper.py","test_connect_order.py","test_tray_menu.py",
  "test_live_parent_apply.py","test_setup_upgrade.py","test_singbox_config.py","test_helper_protocol.py",
  "test_engine_supervisor.py","test_connection.py","test_redact.py","test_clash_ready.py",
  "test_connect_lock.py","test_release_manifest.py","test_qt_update.py","test_qt_ui.py"
)
foreach ($t in $tests) { py -3 $t }
py -3 update.py --self-test
py -3 updater.py --self-test
py -3 -m PyInstaller Cascade.spec --noconfirm
py -3 -m PyInstaller CascadeSetup.spec --noconfirm
py -3 pack_payload.py dist\Cascade dist\Cascade-payload.zip
py -3 sign_payload.py dist\Cascade-payload.zip
$ver = (py -3 -c "from version import APP_VERSION; print(APP_VERSION)").Trim()
$tag = "v$ver"
Write-Output "PRINT ONLY, do not run:"
Write-Output "gh release create $tag --prerelease --title $tag --notes test Cascade-payload.zip Cascade-payload.zip.sig manifest.json manifest.json.sig CascadeSetup.exe"
