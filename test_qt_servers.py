"""Offscreen checks for the Servers tab. No tunnel and no real profile."""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QPushButton, QTextEdit

from i18n import t as i18n_t
from qt_paste import PasteFilter, first_vless_line
from qt_servers import AddLinkDialog, ServersPage
from store import get_language

DUMMY = "vless://paste-selftest-not-a-real-link"
_ROOT = Path(__file__).resolve().parent


def t(key: str) -> str:
    return i18n_t(key, get_language())


def _check(condition: bool, message: str) -> None:
    if not condition:
        print(message, file=sys.stderr)
        raise SystemExit(1)


class FakeController:
    def __init__(self) -> None:
        self.selected: list[str] = []
        self.deleted: list[str] = []
        self.imported = 0

    def select_profile(self, pid: str) -> None:
        self.selected.append(pid)

    def delete_profile(self, pid: str) -> None:
        self.deleted.append(pid)

    def import_link(self) -> None:
        self.imported += 1


def _imports_of(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module.split(".")[0])
    return names


def _inline_imports(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for child in ast.walk(node):
            if child is node:
                continue
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                lines.append(child.lineno)
    return lines


def _row(page: ServersPage, pid: str):
    for widget in page.profileList.findChildren(QLabel, "profileName"):
        row = widget.parent()
        if row is not None and row.property("profileId") == pid:
            return row
    return None


def main() -> int:
    _check(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "platform is not offscreen")
    source = (_ROOT / "qt_servers.py").read_text(encoding="utf-8")
    modules = _imports_of(_ROOT / "qt_servers.py")
    for banned in ("app", "engine", "engine_helper"):
        _check(banned not in modules, f"imports {banned}")
    _check(_inline_imports(_ROOT / "qt_servers.py") == [], "inline import")
    _check("vless://" not in source, "source contains a vless link")

    app = QApplication.instance() or QApplication([])
    controller = FakeController()
    page = ServersPage(controller)
    listed = page.profileList
    _check(isinstance(listed, QListWidget), "profileList is not a QListWidget")
    _check(listed.objectName() == "profileList", "profileList object name")
    _check(page.addProfile.objectName() == "addProfile", "add button object name")
    _check(page.addProfile.text() == "+", "add button text")

    profiles = [
        {"id": "p1", "name": "North"},
        {"id": "p2", "name": ""},
    ]
    page.render_profiles(profiles, "p2")
    page.resize(420, 560)
    page.show()
    app.processEvents()

    _check(page.profileList is listed, "render replaced the list widget")
    _check(page.profileList.count() == 2, f"row count {page.profileList.count()}")
    current = page.profileList.currentItem()
    _check(current is not None, "no current row")
    _check(current.data(Qt.ItemDataRole.UserRole) == "p2", "active row is not p2")
    active_row = _row(page, "p2")
    idle_row = _row(page, "p1")
    _check(active_row is not None and idle_row is not None, "missing profile row")
    _check(active_row.property("active") is True, "active row is not marked")
    _check(idle_row.property("active") is False, "idle row is marked active")
    active_name = active_row.findChild(QLabel, "profileName")
    idle_name = idle_row.findChild(QLabel, "profileName")
    _check(active_name is not None and active_name.text() == t("default_name"), "empty name")
    _check(idle_name is not None and idle_name.text() == "North", "named row")
    _check(page.current_name(profiles, "p2") == t("default_name"), "current_name default")
    _check(page.current_name(profiles, "p1") == "North", "current_name North")
    _check(page.current_name(profiles, "missing") == t("no_config"), "current_name missing")
    _check(page.current_name([], "p1") == t("no_config"), "current_name empty")
    _check(not page.emptyLabel.isVisible(), "empty hint visible with rows")

    QTest.mouseClick(idle_name, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.selected == ["p1"], f"select recorded {controller.selected}")

    delete_p2 = None
    for button in page.profileList.findChildren(QPushButton):
        if button.accessibleName() == "delete_config" and button.property("profileId") == "p2":
            delete_p2 = button
    _check(delete_p2 is not None, "delete button missing")
    _check(delete_p2.text() == t("delete_config"), "delete button text")
    QTest.mouseClick(delete_p2, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == ["p2"], f"delete recorded {controller.deleted}")
    _check(controller.selected == ["p1"], f"delete also selected {controller.selected}")

    QTest.mouseClick(page.addProfile, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.imported == 1, f"import recorded {controller.imported}")
    _check(controller.selected == ["p1"], "add selected a row")

    page.render_profiles([], "")
    app.processEvents()
    _check(page.profileList is listed, "empty render destroyed the list widget")
    _check(page.findChild(QListWidget, "profileList") is listed, "empty list not found")
    _check(page.profileList.count() == 0, "empty list still has rows")
    _check(page.emptyLabel.isVisible(), "empty hint hidden")
    _check(page.emptyLabel.text() == t("empty_profiles"), "empty hint text")
    _check(page.profileList.findChildren(QLabel, "profileName") == [], "name labels survived clear")

    quoted = f'"{DUMMY}"'
    dialog = AddLinkDialog()
    _check(dialog.objectName() == "addLinkDialog", "dialog object name")
    editor = dialog.findChild(QTextEdit, "linkEdit")
    _check(editor is dialog.linkEdit, "linkEdit missing")
    _check(any(isinstance(child, PasteFilter) for child in dialog.children()), "PasteFilter not on dialog")
    _check(
        not bool(dialog.windowFlags() & Qt.WindowType.WindowStaysOnTopHint),
        "dialog is topmost",
    )
    dialog.linkEdit.setPlainText(quoted)
    for label in dialog.findChildren(QLabel):
        _check(DUMMY not in label.text(), "raw link in a label")
    _check(DUMMY not in dialog.windowTitle(), "raw link in the title")
    _check(dialog.findChild(QPushButton, "add").text() == t("add"), "add label")
    _check(dialog.findChild(QPushButton, "cancel").text() == t("cancel"), "cancel label")
    got = dialog.accept_link()
    _check(got == first_vless_line(quoted) == DUMMY, f"accept helper returned {got!r}")
    _check(dialog.result() == AddLinkDialog.DialogCode.Accepted, "accept helper did not accept")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
