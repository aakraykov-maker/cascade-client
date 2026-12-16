# -*- mode: python ; coding: utf-8 -*-
# Do not run this spec on the live PC: COLLECT name Cascade would replace dist/Cascade.

from PyInstaller.utils.hooks import collect_all

nacl_datas, nacl_binaries, nacl_hidden = collect_all("nacl")
cffi_datas, cffi_binaries, cffi_hidden = collect_all("cffi")

a = Analysis(
    ['cascade_entry.py'],
    pathex=[],
    binaries=nacl_binaries + cffi_binaries,
    datas=[
        ('bin/sing-box.exe', 'bin'),
        ('assets/cascade.ico', 'assets'),
        ('updater.py', '.'),
        *nacl_datas,
        *cffi_datas,
    ],
    hiddenimports=[
        'app',
        'ui',
        'store',
        'engine',
        'i18n',
        'version',
        'update',
        'updater',
        'payload_security',
        'release_manifest',
        'uninstall_stub',
        'engine_helper',
        'connection',
        'client_log',
        'redact',
        'nacl',
        'nacl.signing',
        'nacl.exceptions',
        '_cffi_backend',
        'cffi',
        'cascade_entry',
        'gui_main',
        'helper_main',
        'updater_main',
        'tk_scheduler',
        'ui_port',
        'update_flow',
        'latency',
        'gui_instance',
        'bypass_rules',
        *nacl_hidden,
        *cffi_hidden,
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Cascade',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon='assets/cascade.ico',
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Cascade',
)
