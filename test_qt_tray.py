"""Tray menu keys and an offscreen tray icon. Does not show a shell icon."""

from __future__ import annotations

import os
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QWidget
except ImportError as exc:
    raise SystemExit(f"PySide6 import failed: {exc}") from exc

from i18n import t
from qt_tray import TrayIcon, tray_entries, tray_tooltip
from qt_ui import CascadeQtUI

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
    return _action_keys(icon)


def _action_keys(icon: TrayIcon) -> list[str]:
    menu = icon.contextMenu()
    expect(menu is not None, "context menu")
    return [str(action.data()) for action in menu.actions() if not action.isSeparator()]


def _toggle_text(icon: TrayIcon) -> str:
    menu = icon.contextMenu()
    expect(menu is not None, "context menu")
    rows = [action for action in menu.actions() if not action.isSeparator()]
    expect(len(rows) >= 3, "toggle row")
    return rows[2].text()


class _Shell:
    """Not a Controller. No helper and no network."""

    def __init__(self) -> None:
        self.settings: dict = {}

    def _post_ui(self, callback) -> None:
        callback()

    def on_connect_press(self) -> None:
        return None

    def on_connect_release(self) -> None:
        return None


def shell_updates_icon(app: QApplication) -> None:
    """A hidden shell told the tunnel is up must leave the off action."""
    del app
    host = QWidget()
    host.resize(400, 640)
    tray = TrayIcon(
        lambda: None,
        lambda: None,
        lambda: None,
        language=lambda: "ru",
    )
    host._qt_tray = tray
    ui = CascadeQtUI(host, _Shell(), skip_update=True)
    host.show()
    host.hide()
    expect(not host.isVisible(), "shell is hidden")
    expect(tray._tunnel_up is False and _action_keys(tray)[2] == "tray_connect", "hidden shell starts on connect")
    expect(_toggle_text(tray) == t("tray_connect", "ru"), "disconnected label")
    off_png = png_bytes(tray)
    ui.draw_connect("on")
    expect(tray._tunnel_up is True and tray._busy is False and tray._stopping is False, "shell did not call set_state")
    expect(_action_keys(tray)[2] == "tray_disconnect", "connected menu still says connect")
    expect("tray_connect" not in _action_keys(tray), "connected menu kept the connect action")
    expect(_toggle_text(tray) == t("tray_disconnect", "ru"), "connected label")
    expect(tray.toolTip() == t("status_on", "ru"), "connected tooltip")
    expect(tray._problem is False, "up tunnel is not a problem")
    on_png = png_bytes(tray)
    expect(on_png != off_png, "shell left the tray icon unchanged")
    ui.set_detail("detail", kind="error")
    expect(tray._problem is False, "problem while the tunnel is up")
    expect(png_bytes(tray) == on_png, "up tunnel keeps the ok dot when the detail is an error")
    ui.draw_connect("off")
    expect(tray._tunnel_up is False and tray._problem is True, "error while down")
    problem_png = png_bytes(tray)
    expect(problem_png != off_png, "problem dot did not change the icon")
    ui.draw_connect("connecting")
    expect(tray._busy is True and tray._stopping is False and tray._tunnel_up is False, "connecting flags")
    expect(png_bytes(tray) != problem_png, "connecting icon did not change")
    ui.draw_connect("switching")
    expect(tray._busy is True and tray._tunnel_up is False and tray._stopping is False, "switching uses the busy branch")
    ui.show_stop_in_progress(clicked=True)
    expect(tray._stopping is True and tray._tunnel_up is False, "stopping flags")
    expect(row_keys(tray) == keys(False, False, True), "shell menu follows stopping")
    ui.set_detail("", kind="")
    ui.draw_connect(False)
    expect(tray._tunnel_up is False and tray._busy is False and tray._stopping is False, "cleared shell left the tunnel up")
    expect(_action_keys(tray)[2] == "tray_connect", "disconnected menu does not say connect")
    expect(_toggle_text(tray) == t("tray_connect", "ru"), "disconnected label after the tunnel drops")
    expect(tray.toolTip() == t("status_off", "ru"), "disconnected tooltip")
    expect(tray._problem is False and png_bytes(tray) == off_png, "cleared detail returns the off icon")
    ui.render_profiles([{"id": "s1", "name": "North"}], "s1")
    ui.draw_connect("on")
    named = f"{t('status_on', 'ru')} · North"
    expect(tray.toolTip() == named, "connected tooltip names the server")
    expect("vless://" not in tray.toolTip(), "tooltip shows a link")
    ui.draw_connect("off")
    expect(tray.toolTip() == t("status_off", "ru"), "off tooltip after a named server")
    expect("North" not in tray.toolTip(), "off tooltip names a server")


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
    expect("_fill_menu()" in src.split("def set_state", 1)[1].split("def _on_activated", 1)[0], "state writes the menu")
    expect("cascade.ico" in src and "_chevron" not in src, "tray uses the program icon")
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

    icon.set_state(tunnel_up=False, busy=False, stopping=False, server_name="North")
    expect(icon.toolTip() == t("status_off", "ru"), "off tooltip drops the server")
    expect(icon.toolTip() == tray_tooltip(
        tunnel_up=False, busy=False, stopping=False, server_name="North", language="ru",
    ), "off helper")
    icon.set_state(tunnel_up=True, busy=False, stopping=False, server_name="North")
    expect(icon.toolTip() == f"{t('status_on', 'ru')} · North", "on tooltip names the server")
    expect("vless://" not in icon.toolTip(), "tooltip shows a link")
    icon.set_state(tunnel_up=False, busy=True, stopping=False, server_name="North")
    expect(icon.toolTip() == t("status_connecting", "ru"), "connecting tooltip is only the state")
    icon.set_state(tunnel_up=False, busy=False, stopping=True, server_name="North")
    expect(icon.toolTip() == t("status_stopping", "ru"), "stopping tooltip is only the state")
    icon.set_state(tunnel_up=False, busy=False, stopping=False, server_name="")

    shell_updates_icon(app)

    print("off", off)
    print("connecting", connecting)
    print("on", on)
    print("stopping", stopping)
    print("qt tray tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
