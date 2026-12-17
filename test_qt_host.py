"""Offscreen checks for QtWindowHost.

QT_QPA_PLATFORM=offscreen may report winId 0. A real HWND is only available
on the Windows platform. This test does not open a visible window.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from engine import icon_path
from qt_host import QtWindowHost


def _source_text() -> str:
    return Path(__file__).with_name("qt_host.py").read_text(encoding="utf-8")


def _assert_no_forbidden_window_api(source: str) -> None:
    for banned in (
        "WindowStaysOnTopHint",
        "SetWindowLongPtrW",
        "SetProcessDpiAwarenessContext",
        "QSystemTrayIcon",
    ):
        if banned in source:
            raise AssertionError(f"qt_host.py contains {banned}")
    if "Qt.Tool" in source or "WindowType.Tool" in source:
        raise AssertionError("qt_host.py sets the Tool window flag")


def _assert_runtime_flags(host: QtWindowHost) -> None:
    flags = host.widget.windowFlags()
    if flags & Qt.WindowType.WindowStaysOnTopHint:
        raise AssertionError("window is topmost")
    kind = flags & Qt.WindowType.WindowType_Mask
    if kind == Qt.WindowType.Tool:
        raise AssertionError("window is a tool window")


def main() -> int:
    _assert_no_forbidden_window_api(_source_text())
    app = QApplication([])
    host = QtWindowHost()
    _assert_runtime_flags(host)
    host.apply_icon()
    icon_file = icon_path()
    if icon_file is not None and host.widget.windowIcon().isNull():
        raise AssertionError("apply_icon left a null window icon")
    if not callable(getattr(host, "apply_icon", None)):
        raise AssertionError("apply_icon is missing; Controller would call Tk iconbitmap")
    if host.owns_tray is not False or host.ui_class is not None or host.scheduler_class is not None:
        raise AssertionError("launcher attributes do not start empty")

    host.deiconify()
    hwnd = host.winfo_id()
    if not isinstance(hwnd, int):
        raise AssertionError(f"winfo_id returned {type(hwnd).__name__}")
    if hwnd < 0:
        raise AssertionError(f"winfo_id returned {hwnd}")
    if hwnd == 0:
        print("winfo_id=0 under offscreen; a real HWND is only available on the Windows platform")
    else:
        print(f"winfo_id={hwnd}")
    if host.state() != "normal" or not host.winfo_viewable():
        raise AssertionError(f"show left state={host.state()!r} viewable={host.winfo_viewable()}")

    host.withdraw()
    if host.state() != "withdrawn":
        raise AssertionError(f"withdraw left state={host.state()!r}")
    if host.winfo_viewable():
        raise AssertionError("withdraw left the window viewable")
    if QApplication.instance() is not app or app.closingDown():
        raise AssertionError("withdraw quit the application")

    host.iconify()
    if host.state() != "iconic":
        raise AssertionError(f"iconify left state={host.state()!r}")
    if host.winfo_viewable():
        raise AssertionError("iconify left the window viewable")
    host.update_idletasks()
    if host.state() != "iconic":
        raise AssertionError("update_idletasks cleared iconic")

    host.state("normal")
    if host.state() != "normal" or not host.winfo_viewable():
        raise AssertionError("state('normal') did not show the window")
    host.lift()
    host.focus_force()
    host.update_idletasks()

    closed: list[str] = []
    host.bind_close(lambda: closed.append("close"))
    accepted = host.widget.close()
    if accepted:
        raise AssertionError("close was accepted")
    if closed != ["close"]:
        raise AssertionError(f"close callback log={closed!r}")
    if host.state() != "withdrawn":
        raise AssertionError(f"close left state={host.state()!r}")
    if QApplication.instance() is not app or app.closingDown():
        raise AssertionError("close quit the application")

    log: list[str] = []
    host.bind_unmap(lambda: log.append("unmap"))
    host.bind_map(lambda: log.append("map"))
    host.deiconify()
    if log != ["map"] or host.state() != "normal":
        raise AssertionError(f"restore log={log!r} state={host.state()!r}")
    log.clear()
    host.iconify()
    if log != ["unmap"] or host.state() != "iconic":
        raise AssertionError(f"minimize log={log!r} state={host.state()!r}")
    log.clear()
    host.deiconify()
    if log != ["map"] or host.state() != "normal":
        raise AssertionError(f"second restore log={log!r} state={host.state()!r}")

    host.owns_tray = True
    host.ui_class = int
    host.scheduler_class = str
    if host.owns_tray is not True or host.ui_class is not int or host.scheduler_class is not str:
        raise AssertionError("launcher attributes are not assignable")

    host.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())
