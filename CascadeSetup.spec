# -*- mode: python ; coding: utf-8 -*-
# Thin installer only. Does not bundle the app payload.

from PyInstaller.utils.hooks import collect_all

nacl_datas, nacl_binaries, nacl_hidden = collect_all("nacl")
cffi_datas, cffi_binaries, cffi_hidden = collect_all("cffi")

a = Analysis(
    ['installer/thin_setup.py'],
    pathex=['.'],
    binaries=nacl_binaries + cffi_binaries,
    datas=nacl_datas + cffi_datas,
    hiddenimports=[
        'payload_security',
        'nacl',
        'nacl.signing',
        'nacl.exceptions',
        'nacl.bindings',
        '_cffi_backend',
        'cffi',
        'version',
        'helper_protocol',
        'winutil',
        *nacl_hidden,
        *cffi_hidden,
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['engine', 'app', 'ui', 'store', 'updater', 'github_release', 'i18n'],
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
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon='assets/cascade.ico',
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
