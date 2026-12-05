# -*- mode: python ; coding: utf-8 -*-
# Thin installer only. Does not bundle the app payload.

a = Analysis(
    ['installer/thin_setup.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=['payload_security', 'nacl', 'nacl.signing', 'nacl.exceptions'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['engine', 'app', 'ui', 'store', 'updater', 'github_release', 'i18n', 'version'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='CascadeSetup',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon='assets/cascade.ico',
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
