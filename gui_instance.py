"""One GUI process. Helper, apply, and selftest entries must not call this."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

MUTEX_NAME = "Local\\DarkM.CascadeClient.GUI"
SHOW_MESSAGE = "DarkM.CascadeClient.Show"
TRAY_CLASS = "CascadeClientTrayWnd"
AFTER_UPDATE_WAIT_SEC = 10.0
SHUTDOWN_WAIT_SEC = 30.0

_ERROR_ALREADY_EXISTS = 183
_RETRY_PAUSE_SEC = 0.05


def register_show_message() -> int:
    user32 = ctypes.windll.user32
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    return int(user32.RegisterWindowMessageW(SHOW_MESSAGE) or 0)


def claim_gui_mutex(*, after_update: bool) -> int:
    """Owned mutex handle, or 0 after the running GUI was asked to show."""
    handle = _create_mutex(MUTEX_NAME)
    if handle:
        return handle
    wait_sec = AFTER_UPDATE_WAIT_SEC if after_update else 0.0
    if not _tray_window_exists():
        wait_sec = max(wait_sec, SHUTDOWN_WAIT_SEC)
    deadline = time.monotonic() + wait_sec
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        time.sleep(min(_RETRY_PAUSE_SEC, max(0.0, remaining)))
        handle = _create_mutex(MUTEX_NAME)
        if handle:
            return handle
    _signal_existing(TRAY_CLASS)
    return 0


def _tray_window_exists() -> bool:
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    return bool(user32.FindWindowW(TRAY_CLASS, None))


def _create_mutex(name: str) -> int:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.SetLastError(0)
    raw = kernel32.CreateMutexW(None, True, name)
    err = int(kernel32.GetLastError() or 0)
    handle = int(raw or 0)
    if not handle:
        raise OSError(err, "CreateMutexW failed")
    if err == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return 0
    return handle


def _signal_existing(tray_class: str) -> None:
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    hwnd = user32.FindWindowW(tray_class, None)
    if not hwnd:
        return
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value:
        user32.AllowSetForegroundWindow.restype = wintypes.BOOL
        user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
        user32.AllowSetForegroundWindow(int(pid.value))
    message = register_show_message()
    if not message:
        return
    user32.PostMessageW.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostMessageW(hwnd, message, 0, 0)
