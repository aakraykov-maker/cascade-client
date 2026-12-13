"""Uninstall.cmd shared by the installer and the in-app updater."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "DarkM cascade-client"
EXE_NAME = "Cascade.exe"
HELPER_TASK = "DarkMCascadeEngine"
PROGRAM_DATA_NAME = "DarkMCascade"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\CascadeClient"


def desktop_shortcut_path() -> Path:
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    return home / "Desktop" / f"{APP_NAME}.lnk"


def start_menu_dir() -> Path:
    appdata = Path(os.environ.get("APPDATA", str(Path.home())))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME


def uninstall_cmd_text(dest: Path) -> str:
    desktop = desktop_shortcut_path()
    start_dir = start_menu_dir()
    program_data = f"%ProgramData%\\{PROGRAM_DATA_NAME}"
    lines = [
        "@echo off",
        r"reg delete HKCU\Software\Microsoft\Windows\CurrentVersion\Run /v CascadeClient /f >nul 2>&1",
        r"reg delete HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run /v CascadeClient /f >nul 2>&1",
        rf"reg delete HKCU\{UNINSTALL_KEY} /f >nul 2>&1",
        f'del /f /q "{desktop}" >nul 2>&1',
        f'rmdir /s /q "{start_dir}" >nul 2>&1',
        f'"{dest}\\{EXE_NAME}" --stop-helper >nul 2>&1',
        f"schtasks /End /TN {HELPER_TASK} >nul 2>&1",
        f"schtasks /Delete /TN {HELPER_TASK} /F >nul 2>&1",
        f'rmdir /s /q "{program_data}" >nul 2>&1',
        "cd /d %TEMP%",
        f'rmdir /s /q "{dest}" >nul 2>&1',
    ]
    return "\r\n".join(lines) + "\r\n"


def write_uninstall_cmd(dest: Path) -> Path:
    stub = Path(dest) / "Uninstall.cmd"
    stub.write_text(uninstall_cmd_text(dest), encoding="utf-8")
    return stub
