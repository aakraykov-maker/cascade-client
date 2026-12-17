"""Offscreen checks for the Qt window shell. A fake controller, no tunnel."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget

import store
import version
from i18n import t
from qt_ui import CascadeQtUI
from store import APP_NAME, get_language

_ROOT = Path(__file__).resolve().parent


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


def _expected_tab(key: str) -> str:
    text = t(key, get_language())
    if key in {"nav_home", "nav_settings"}:
        parts = text.split()
        if len(parts) > 1 and not parts[0].isalnum():
            return " ".join(parts[1:])
    return text


class _Fake:
    """Not a Controller. No helper and no network."""

    def __init__(self) -> None:
        self.settings: dict = {}

    def _post_ui(self, callback) -> None:
        callback()

    def on_connect_press(self) -> None:
        return None

    def on_connect_release(self) -> None:
        return None


def main() -> int:
    previous_language = store._language_cache
    store._language_cache = "ru"
    try:
        return _run()
    finally:
        store._language_cache = previous_language


def _run() -> int:
    _assert(QMainWindow.__name__ == "QMainWindow", "Qt widgets missing")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    _assert(app is not None, "QApplication missing")

    host = QWidget()
    controller = _Fake()
    _assert(type(controller).__name__ != "Controller", "fake is a Controller")
    _assert(not hasattr(controller, "helper"), "fake has a helper")

    ui = CascadeQtUI(host, controller, skip_update=True)
    _assert(isinstance(ui, QWidget), "shell is not a QWidget")
    _assert(not isinstance(ui, QMainWindow), "shell is a QMainWindow")
    _assert(ui.tabs.objectName() == "mainTabs", "mainTabs missing")

    expected_title = f"{APP_NAME}  ver. {version.APP_VERSION}"
    _assert(host.windowTitle() == expected_title, f"title {host.windowTitle()!r}")
    flags = host.windowFlags()
    _assert(not (flags & Qt.WindowType.WindowStaysOnTopHint), "window stays on top")

    ui.set_traffic_values(0, 0, 0, 0, 0)

    keys = ("nav_home", "nav_servers", "nav_direct", "nav_settings")
    _assert(ui.tabs.count() == 4, "expected four tabs")
    for index, key in enumerate(keys):
        label = ui.tabs.tabText(index)
        _assert(label == _expected_tab(key), f"tab {index} is {label!r}")

    ui.tabs.setCurrentWidget(ui.servers)
    ui.render_profiles([], "")
    host.show()
    app.processEvents()
    empty = ui.servers.emptyLabel
    _assert(empty.text() == t("empty_profiles", get_language()), f"empty text {empty.text()!r}")
    _assert(not empty.isHidden(), "empty profiles hidden")
    _assert(empty.isVisible(), "empty profiles not shown")

    source = (_ROOT / "qt_ui.py").read_text(encoding="utf-8")
    for needle in ("begin_update_check", "begin_update_apply", "2500"):
        _assert(needle in source, f"qt_ui.py missing {needle}")
    for banned in ("WindowStaysOnTopHint", "SetWindowLongPtrW", "PasteFilter"):
        _assert(banned not in source, f"qt_ui.py contains {banned}")

    page = ui.settings_page
    _assert(page.check_updates.text() == t("check_updates", "ru"), "updates built in Russian")
    _assert(page.autostart.text() == t("autostart", "ru"), "autostart built in Russian")
    store._language_cache = "en"
    ui.retranslate()
    _assert(page.check_updates.text() == t("check_updates", "en"), "updates stayed Russian")
    _assert(page.autostart.text() == t("autostart", "en"), "autostart stayed Russian")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
