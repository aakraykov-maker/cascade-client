"""Single GUI mutex. Does not start a tunnel or the installed client."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

os.environ["CASCADE_SKIP_TUN"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

import app as appmod
import gui_instance
import gui_main
import helper_main
import qt_ui
import store
import updater_main
from qt_host import QtWindowHost
from qt_scheduler import QtScheduler
from qt_ui import CascadeQtUI

ROOT = Path(__file__).resolve().parent
_ERROR_CLASS_ALREADY_EXISTS = 1410
_WS_POPUP = 0x80000000
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_PM_REMOVE = 0x0001
_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(
    _LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HCURSOR),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _close_handle(handle: int) -> None:
    kernel32 = ctypes.windll.kernel32
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(handle)


class _TrayListen:
    def __init__(self, class_name: str) -> None:
        self.seen: list[int] = []
        self._class_name = class_name
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.DefWindowProcW.restype = _LRESULT
        user32.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        hinst = kernel32.GetModuleHandleW(None)
        show = gui_instance.register_show_message()

        def wndproc(hwnd, msg, wparam, lparam):
            if show and int(msg) == show:
                self.seen.append(int(msg))
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc = _WNDPROC(wndproc)
        wndclass = _WNDCLASSW()
        wndclass.lpfnWndProc = self._proc
        wndclass.hInstance = hinst
        wndclass.lpszClassName = class_name
        self._wndclass = wndclass
        self._hinst = hinst
        kernel32.SetLastError(0)
        atom = int(user32.RegisterClassW(ctypes.byref(wndclass)) or 0)
        if not atom:
            err = int(kernel32.GetLastError() or 0)
            expect(err in {0, _ERROR_CLASS_ALREADY_EXISTS}, f"register class {err}")
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        self.hwnd = user32.CreateWindowExW(
            _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE,
            class_name,
            "CascadeTrayTest",
            _WS_POPUP,
            0,
            0,
            0,
            0,
            None,
            None,
            hinst,
            None,
        )
        expect(bool(self.hwnd), "test tray window")

    def pump(self) -> None:
        user32 = ctypes.windll.user32
        user32.PeekMessageW.restype = wintypes.BOOL
        user32.PeekMessageW.argtypes = [
            ctypes.POINTER(_MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.DispatchMessageW.restype = _LRESULT
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
        msg = _MSG()
        for _ in range(32):
            if not user32.PeekMessageW(ctypes.byref(msg), self.hwnd, 0, 0, _PM_REMOVE):
                break
            user32.DispatchMessageW(ctypes.byref(msg))

    def close(self) -> None:
        user32 = ctypes.windll.user32
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        user32.UnregisterClassW(self._class_name, self._hinst)


def test_names_and_untouched_modules() -> None:
    expect(gui_instance.MUTEX_NAME == "Local\\DarkM.CascadeClient.GUI", "mutex name")
    expect(gui_instance.SHOW_MESSAGE == "DarkM.CascadeClient.Show", "show message")
    expect(gui_instance.TRAY_CLASS == "CascadeClientTrayWnd", "tray class")
    expect(gui_instance.AFTER_UPDATE_WAIT_SEC == 10.0, "after-update wait")
    expect(gui_instance.SHUTDOWN_WAIT_SEC == 30.0, "shutdown relaunch wait")
    gui_src = ROOT.joinpath("gui_main.py").read_text(encoding="utf-8")
    expect(gui_src.count("claim_gui_mutex") == 2, "mutex only on the gui entry")
    app_src = ROOT.joinpath("app.py").read_text(encoding="utf-8")
    expect("claim_gui_mutex" not in app_src, "app does not claim the mutex")
    expect("def main(" not in app_src, "gui main left app.py")
    for name in ("engine.py", "engine_helper.py", "connection.py", "version.py"):
        text = ROOT.joinpath(name).read_text(encoding="utf-8")
        expect("claim_gui_mutex" not in text, name)
        expect("DarkM.CascadeClient.GUI" not in text, name)
    for name in ("helper_main.py", "updater_main.py", "cascade_entry.py"):
        text = ROOT.joinpath(name).read_text(encoding="utf-8")
        expect("claim_gui_mutex" not in text, name)
        expect("import tkinter" not in text, name)


def test_entries_skip_mutex() -> None:
    saved_argv = sys.argv[:]
    saved_claim = gui_main.claim_gui_mutex
    saved_launch = gui_main.try_launch_qt
    saved_serve = helper_main.serve
    saved_install = helper_main.install_helper_elevated
    saved_teardown = helper_main.teardown_vpn_session
    saved_stop = helper_main.stop_helper_process
    saved_apply = updater_main.apply_main
    hits: list[tuple[str, float]] = []

    def claim_bomb(*, after_update: bool) -> int:
        raise AssertionError(f"mutex taken after_update={after_update}")

    def launch_bomb(_argv: list[str]) -> bool:
        raise AssertionError("Qt started")

    try:
        gui_main.claim_gui_mutex = claim_bomb
        gui_main.try_launch_qt = launch_bomb
        helper_main.serve = lambda: 31
        helper_main.install_helper_elevated = lambda: 32
        helper_main.teardown_vpn_session = lambda timeout=20.0: hits.append(("teardown", timeout))
        helper_main.stop_helper_process = lambda timeout=25.0: hits.append(("stop", timeout))
        updater_main.apply_main = lambda argv=None: 34

        sys.argv = ["Cascade.exe", "--engine-helper"]
        expect(helper_main.main() == 31, "engine-helper")
        sys.argv = ["Cascade.exe", "--install-helper"]
        expect(helper_main.main() == 32, "install-helper")
        sys.argv = ["Cascade.exe", "--stop-helper"]
        expect(helper_main.main() == 0, "stop-helper")
        expect(hits == [("teardown", 20.0), ("stop", 25.0)], "stop-helper stubs")
        sys.argv = ["Cascade.exe", "--apply-payload", "zip"]
        expect(updater_main.main() == 34, "apply-payload")
        sys.argv = ["Cascade.exe", "--apply-extracted", "dir"]
        expect(updater_main.main() == 34, "apply-extracted")
        sys.argv = ["Cascade.exe", "--apply-other"]
        expect(updater_main.main() == 2, "unknown apply")
    finally:
        sys.argv = saved_argv
        gui_main.claim_gui_mutex = saved_claim
        gui_main.try_launch_qt = saved_launch
        helper_main.serve = saved_serve
        helper_main.install_helper_elevated = saved_install
        helper_main.teardown_vpn_session = saved_teardown
        helper_main.stop_helper_process = saved_stop
        updater_main.apply_main = saved_apply


def test_main_second_instance_exits_0() -> None:
    saved_argv = sys.argv[:]
    saved_claim = gui_main.claim_gui_mutex
    saved_launch = gui_main.try_launch_qt
    seen: list[bool] = []

    def claim(*, after_update: bool) -> int:
        seen.append(after_update)
        return 0

    def launch_bomb(_argv: list[str]) -> bool:
        raise AssertionError("Qt started")

    try:
        gui_main.claim_gui_mutex = claim
        gui_main.try_launch_qt = launch_bomb
        sys.argv = ["Cascade.exe"]
        expect(gui_main.main() == 0, "plain second instance exits 0")
        sys.argv = ["Cascade.exe", "--after-update"]
        expect(gui_main.main() == 0, "after-update second instance exits 0")
        expect(seen == [False, True], f"after-update flag {seen}")
    finally:
        sys.argv = saved_argv
        gui_main.claim_gui_mutex = saved_claim
        gui_main.try_launch_qt = saved_launch


def _use_private_names(tag: str) -> tuple[str, str, str, str]:
    return (
        gui_instance.MUTEX_NAME,
        gui_instance.TRAY_CLASS,
        f"Local\\DarkM.CascadeClient.GUI.{tag}.{os.getpid()}",
        f"CascadeClientTrayWnd{tag}{os.getpid()}",
    )


def test_second_instance_posts_show() -> None:
    saved_mutex, saved_class, mutex_name, tray_class = _use_private_names("Show")
    gui_instance.MUTEX_NAME = mutex_name
    gui_instance.TRAY_CLASS = tray_class
    window: _TrayListen | None = None
    owner = 0
    try:
        window = _TrayListen(tray_class)
        owner = gui_instance.claim_gui_mutex(after_update=False)
        expect(owner != 0, "first instance owns the mutex")
        second = gui_instance.claim_gui_mutex(after_update=False)
        expect(second == 0, "already running returns exit 0")
        window.pump()
        show = gui_instance.register_show_message()
        expect(window.seen == [show], f"Show posted, saw {window.seen}")
    finally:
        if owner:
            _close_handle(owner)
        if window is not None:
            window.close()
        gui_instance.MUTEX_NAME = saved_mutex
        gui_instance.TRAY_CLASS = saved_class


def test_after_update_retries() -> None:
    saved_mutex, saved_class, mutex_name, tray_class = _use_private_names("Retry")
    gui_instance.MUTEX_NAME = mutex_name
    gui_instance.TRAY_CLASS = tray_class
    first = 0
    second = 0
    released = threading.Event()
    try:
        first = gui_instance.claim_gui_mutex(after_update=False)
        expect(first != 0, "holder owns the mutex")

        def drop() -> None:
            time.sleep(0.2)
            _close_handle(first)
            released.set()

        threading.Thread(target=drop, daemon=True).start()
        started = time.monotonic()
        second = gui_instance.claim_gui_mutex(after_update=True)
        elapsed = time.monotonic() - started
        expect(second != 0, "after-update took the mutex once it was free")
        expect(elapsed >= 0.1, "waiter retried instead of returning immediately")
        expect(elapsed < gui_instance.AFTER_UPDATE_WAIT_SEC, "waiter did not burn the whole window")
    finally:
        if second:
            _close_handle(second)
        if first and not released.is_set():
            _close_handle(first)
        gui_instance.MUTEX_NAME = saved_mutex
        gui_instance.TRAY_CLASS = saved_class


def test_relaunch_waits_when_tray_gone() -> None:
    saved_mutex, saved_class, mutex_name, tray_class = _use_private_names("QuitWait")
    gui_instance.MUTEX_NAME = mutex_name
    gui_instance.TRAY_CLASS = tray_class
    first = 0
    second = 0
    released = threading.Event()
    try:
        first = gui_instance.claim_gui_mutex(after_update=False)
        expect(first != 0, "holder owns the mutex")
        expect(not gui_instance._tray_window_exists(), "no tray means shutdown wait")

        def drop() -> None:
            time.sleep(0.2)
            _close_handle(first)
            released.set()

        threading.Thread(target=drop, daemon=True).start()
        started = time.monotonic()
        second = gui_instance.claim_gui_mutex(after_update=False)
        elapsed = time.monotonic() - started
        expect(second != 0, "relaunch took the mutex once the quitting instance exited")
        expect(elapsed >= 0.1, "relaunch retried instead of returning immediately")
        expect(elapsed < gui_instance.SHUTDOWN_WAIT_SEC, "relaunch did not burn the whole window")
    finally:
        if second:
            _close_handle(second)
        if first and not released.is_set():
            _close_handle(first)
        gui_instance.MUTEX_NAME = saved_mutex
        gui_instance.TRAY_CLASS = saved_class


def _controller_with_show_window():
    store.save_settings = lambda _settings: None  # type: ignore[assignment]
    qt_ui.save_settings = store.save_settings  # type: ignore[assignment]
    appmod.save_settings = store.save_settings  # type: ignore[assignment]
    QApplication.instance() or QApplication([])
    host = QtWindowHost()
    host.ui_class = CascadeQtUI
    host.scheduler_class = QtScheduler
    host.owns_tray = True
    host.ensure_tray = lambda _controller: None
    host.remove_tray = lambda: None
    return host, appmod.Controller(host)


def test_wndproc_sets_show_only() -> None:
    host, application = _controller_with_show_window()
    try:
        expect(bool(application._tray_hwnd), "tray hwnd")
        expect(application._show_msg == gui_instance.register_show_message(), "registered show id")
        application._tray_cmd = ""

        def tk_bomb(*_args, **_kwargs):
            raise AssertionError("Tk called from wndproc")

        host.after = tk_bomb  # type: ignore[attr-defined]
        host.update = tk_bomb  # type: ignore[method-assign]
        host.update_idletasks = tk_bomb  # type: ignore[method-assign]
        result = application._tray_wndproc_ref(
            application._tray_hwnd, application._show_msg, 0, 0
        )
        expect(result == 0, "show returns 0")
        expect(application._tray_cmd == "show", "wndproc only queues show")
    finally:
        application._destroy_tray_hwnd()
        application.sched.cancel_all()
        host.destroy()


def main() -> int:
    test_names_and_untouched_modules()
    test_entries_skip_mutex()
    test_main_second_instance_exits_0()
    test_second_instance_posts_show()
    test_after_update_retries()
    test_relaunch_waits_when_tray_gone()
    test_wndproc_sets_show_only()
    print("gui instance tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
