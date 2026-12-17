"""Offscreen checks for the Qt window shell. A fake controller, no tunnel."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMainWindow, QPushButton, QWidget

import qt_ui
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

    chip = ui.findChild(QLabel, "updateChip")
    header = ui.findChild(QWidget, "shellHeader")
    _assert(chip is None, "header chip still present")
    _assert(header is None, "header shell still present")
    host.show()
    app.processEvents()

    def _refuse_dialog(*_args, **_kwargs):
        raise SystemExit("update result opened a dialog")

    qt_ui.show_info = _refuse_dialog
    qt_ui.show_error = _refuse_dialog
    ui._finish_update_check(None, False, True)
    app.processEvents()
    _assert(ui.findChild(QLabel, "updateChip") is None, "chip after none")
    _assert(
        ui.settings_page.update_status.text() == t("update_none", "ru"),
        "settings none line",
    )
    _assert(QApplication.activeModalWidget() is None, "none opened a modal")
    _assert(
        t("update_body", "ru") == "Вам доступно обновление клиента. Хотите обновиться сейчас?",
        "startup sentence changed",
    )

    problem = "Сервер не отвечает. Проверьте интернет или попробуйте позже."
    ui.detail_var.set("полный текст детали")
    ui._detail_kind = "error"
    saved: list[str] = []
    ui._on_save_report = lambda: saved.append("save")
    ui.error(problem)
    app.processEvents()
    _assert(QApplication.activeModalWidget() is None, "error opened a modal")
    visible_dialogs = [
        widget.objectName()
        for widget in app.topLevelWidgets()
        if isinstance(widget, QDialog) and widget.isVisible()
    ]
    _assert(visible_dialogs == [], f"visible dialogs {visible_dialogs}")
    block = ui.findChild(QWidget, "inlineError")
    _assert(block is not None and block.isVisible(), "inline error hidden")
    more = block.findChild(QPushButton, "inlineErrorMore")
    save = block.findChild(QPushButton, "inlineErrorSave")
    _assert(more is not None and more.text() == "Подробнее", "more button")
    _assert(save is not None and save.text() == "Сохранить отчёт", "save button")
    detail = block.findChild(QLabel, "inlineErrorDetail")
    _assert(detail is not None and detail.isHidden(), "detail starts open")
    more.click()
    _assert(detail.isVisible(), "detail stayed hidden")
    _assert(detail.text() == "полный текст детали", f"detail {detail.text()!r}")
    save.click()
    _assert(saved == ["save"], "save report action")

    ui._finish_update_check(None, True, True)
    app.processEvents()
    _assert(ui.findChild(QLabel, "updateChip") is None, "chip after failed check")
    _assert(
        ui.settings_page.update_status.text() == t("update_check_failed", "ru"),
        "settings failed line",
    )
    _assert(QApplication.activeModalWidget() is None, "failed check opened a modal")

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
