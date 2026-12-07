"""Shared Windows process, terminate, and uninstall-registry helpers."""

from __future__ import annotations

import ctypes
import os
import sys
import winreg
from ctypes import wintypes
from pathlib import Path

UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\CascadeClient"


def enable_taskbar_icon() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Cascade.Client")
    except OSError:
        return
_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_QUERY_LIMITED = 0x1000
_PROCESS_TERMINATE = 0x0001
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def pids_for_image(exe: Path, *, skip_pid: int | None = None) -> list[int]:
    """PIDs whose full image path equals exe. skip_pid is omitted when set."""
    if sys.platform != "win32":
        return []
    try:
        target = Path(exe).resolve()
    except OSError:
        return []
    if not target.is_file():
        return []
    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot == _INVALID_HANDLE:
        return []
    pids: list[int] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            if entry.szExeFile.lower() == target.name.lower():
                pid = int(entry.th32ProcessID)
                if skip_pid is None or pid != int(skip_pid):
                    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
                    if handle:
                        try:
                            buf = ctypes.create_unicode_buffer(32768)
                            size = wintypes.DWORD(len(buf))
                            ok = kernel32.QueryFullProcessImageNameW(
                                handle, 0, buf, ctypes.byref(size)
                            )
                            if ok and Path(buf.value).resolve() == target:
                                pids.append(pid)
                        finally:
                            kernel32.CloseHandle(handle)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


def list_running_exe_paths() -> list[Path]:
    """Unique absolute image paths of running .exe processes. Does not terminate."""
    if sys.platform != "win32":
        return []
    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot == _INVALID_HANDLE:
        return []
    seen: dict[str, Path] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            name = str(entry.szExeFile or "")
            if name.lower().endswith(".exe"):
                pid = int(entry.th32ProcessID)
                handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
                if handle:
                    try:
                        buf = ctypes.create_unicode_buffer(32768)
                        size = wintypes.DWORD(len(buf))
                        ok = kernel32.QueryFullProcessImageNameW(
                            handle, 0, buf, ctypes.byref(size)
                        )
                        if ok:
                            try:
                                path = Path(buf.value).resolve()
                            except OSError:
                                path = None
                            if path is not None and path.is_file():
                                seen[str(path).casefold()] = path
                    finally:
                        kernel32.CloseHandle(handle)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return sorted(seen.values(), key=lambda p: p.name.casefold())


def terminate_pids(pids: list[int]) -> None:
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32
    for pid in pids:
        handle = kernel32.OpenProcess(_PROCESS_TERMINATE, False, int(pid))
        if not handle:
            continue
        try:
            kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


def write_uninstall_registry(
    install_dir: Path,
    version: str,
    *,
    display_name: str,
) -> None:
    dest = Path(install_dir).resolve()
    stub = dest / "Uninstall.cmd"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, display_name)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "DarkM")
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(dest))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, str(stub))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
