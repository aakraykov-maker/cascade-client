"""Tray menu keys and an offscreen tray icon. Does not show a shell icon."""

from __future__ import annotations

import os
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
except ImportError as exc:
    raise SystemExit(f"PySide6 import failed: {exc}") from exc

from i18n import t
from qt_tray import TrayIcon, tray_entries

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def keys(tunnel_up: bool, busy: bool, stopping: bool) -> list[str]:
    return [key for key, _action in tray_entries(tunnel_up=tunnel_up, busy=busy, stopping=stopping)]


def png_bytes(icon: TrayIcon) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap = icon.icon().pixmap(32, 32)
    expect(not pixmap.isNull(), "pixmap")
    expect(pixmap.save(buffer, "PNG"), "png save")
    return bytes(buffer.data())


def row_keys(icon: TrayIcon) -> list[str]:
    menu = icon.contextMenu()
    expect(menu is not None, "context menu")
    menu.aboutToShow.emit()
    rows = [str(action.data()) for action in menu.actions() if not action.isSeparator()]
    return rows


def main() -> int:
    off = keys(False, False, False)
    connecting = keys(False, True, False)
    on = keys(True, False, False)
    stopping = keys(False, False, True)
    expect(off == ["status_off", "tray_open", "tray_connect", "close_quit"], "off branch")
    expect(
        connecting == ["status_connecting", "tray_open", "tray_cancel", "close_quit"],
        "connecting branch",
    )
    expect(on == ["status_on", "tray_open", "tray_disconnect", "close_quit"], "on branch")
    expect(
        stopping == ["status_stopping", "tray_open", "tray_disconnect", "close_quit"],
        "stopping branch",
    )
    expect(tray_entries(tunnel_up=False, busy=False, stopping=False)[0][1] == "", "header is not an action")
    expect(
        [action for _key, action in tray_entries(tunnel_up=True, busy=True, stopping=True)]
        == ["", "open", "toggle", "quit"],
        "action ids",
    )

    src = ROOT.joinpath("qt_tray.py").read_text(encoding="utf-8")
    expect("SetWindowLongPtrW" not in src, "no SetWindowLongPtrW")
    expect("setContextMenu" in src and "aboutToShow" in src, "menu rebuilds on open")
    expect('TOKENS["bad"]' not in src, "quit is not a red row")
    for banned in ("import app", "from app ", "import engine", "from engine", "engine_helper"):
        expect(banned not in src, banned)

    app = QApplication.instance() or QApplication([])
    hits: list[str] = []
    icon = TrayIcon(
        lambda: hits.append("open"),
        lambda: hits.append("toggle"),
        lambda: hits.append("quit"),
        language=lambda: "ru",
    )
    expect(app is not None, "qapp")
    expect(not icon.icon().isNull(), "icon is not null")
    expect(icon.isVisible() is False, "tray stays hidden in this test")

    off_png = png_bytes(icon)
    icon.set_state(tunnel_up=False, busy=True, stopping=False)
    expect(not icon.icon().isNull(), "connecting icon")
    connecting_png = png_bytes(icon)
    icon.set_state(tunnel_up=True, busy=False, stopping=False)
    expect(not icon.icon().isNull(), "on icon")
    on_png = png_bytes(icon)
    icon.set_state(tunnel_up=False, busy=False, stopping=True)
    expect(not icon.icon().isNull(), "stopping icon")
    stopping_png = png_bytes(icon)
    expect(off_png != connecting_png != on_png, "dot changes with state")
    expect(stopping_png == connecting_png, "stopping uses the wait dot")
    icon.set_state(tunnel_up=True, busy=False, stopping=True)
    expect(png_bytes(icon) == on_png, "up tunnel keeps the ok dot")

    icon.activated.emit(QSystemTrayIcon.ActivationReason.Context)
    expect(hits == [], "context click does not open the window")
    icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    icon.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)
    expect(hits == ["open", "open"], "trigger and double-click call on_open")

    icon.set_state(tunnel_up=False, busy=True, stopping=False)
    expect(row_keys(icon) == connecting, "menu follows connecting state")
    menu = icon.contextMenu()
    assert menu is not None
    rows = [action for action in menu.actions() if not action.isSeparator()]
    expect(rows[0].isEnabled() is False, "header disabled")
    expect(rows[0].text() == t("status_connecting", "ru"), "header label")
    expect(rows[1].text() == t("tray_open", "ru"), "open label")
    expect(rows[2].text() == t("tray_cancel", "ru"), "cancel label")
    expect(rows[3].text() == t("close_quit", "ru"), "quit label")
    expect(sum(1 for action in menu.actions() if action.isSeparator()) == 3, "separators")
    rows[0].trigger()
    expect(hits == ["open", "open"], "header has no handler")
    rows[1].trigger()
    rows[2].trigger()
    rows[3].trigger()
    expect(hits == ["open", "open", "open", "toggle", "quit"], "menu actions")

    icon.set_state(tunnel_up=False, busy=False, stopping=False)
    expect(row_keys(icon) == off, "menu rebuilds to off")
    icon.set_state(tunnel_up=True, busy=False, stopping=False)
    expect(row_keys(icon) == on, "menu rebuilds to on")
    icon.set_state(tunnel_up=False, busy=False, stopping=True)
    expect(row_keys(icon) == stopping, "menu rebuilds to stopping")

    print("off", off)
    print("connecting", connecting)
    print("on", on)
    print("stopping", stopping)
    print("qt tray tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
