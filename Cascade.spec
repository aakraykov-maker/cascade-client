# -*- mode: python ; coding: utf-8 -*-
# Do not run this spec on the live PC: COLLECT name Cascade would replace dist/Cascade.

from PyInstaller.utils.hooks import collect_all

nacl_datas, nacl_binaries, nacl_hidden = collect_all("nacl")
cffi_datas, cffi_binaries, cffi_hidden = collect_all("cffi")
pyside_datas, pyside_binaries, pyside_hidden = collect_all("PySide6")

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=nacl_binaries + cffi_binaries + pyside_binaries,
    datas=[
        ('bin/sing-box.exe', 'bin'),
        ('assets/cascade.ico', 'assets'),
        ('updater.py', '.'),
        *nacl_datas,
        *cffi_datas,
        *pyside_datas,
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
        'engine_helper',
        'engine_service',
        'engine_supervisor',
        'helper_protocol',
        'connection',
        'redact',
        'winutil',
        'selftest',
        'theme_tokens',
        'qt_theme',
        'qt_widgets',
        'qt_session',
        'qt_window',
        'PySide6',
        *pyside_hidden,
        'win32api',
        'win32service',
        'win32serviceutil',
        'win32pipe',
        'win32file',
        'win32security',
        'pywintypes',
        'servicemanager',
        'nacl',
        'nacl.signing',
        'nacl.exceptions',
        '_cffi_backend',
        'cffi',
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
    upx=False,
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
    upx=False,
    upx_exclude=[],
    name='Cascade',
)
