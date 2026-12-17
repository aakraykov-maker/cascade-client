"""Offscreen checks for the Direct tab. Uses a fake controller and example.com."""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QListWidget, QPushButton

from i18n import t as i18n_t
from qt_direct import DirectPage
from qt_paste import PasteFilter
from store import get_language

_ROOT = Path(__file__).resolve().parent


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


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


def _key_paste() -> QKeyEvent:
    return QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_unknown,
        Qt.KeyboardModifier.ControlModifier,
        0,
        0x56,
        0,
        "",
    )


class _Flag:
    def __init__(self) -> None:
        self.values: list[bool] = []

    def set(self, value: bool) -> None:
        self.values.append(bool(value))


class _Controller:
    def __init__(self, flag: _Flag | None = None) -> None:
        self.flag = flag
        self.calls: list[tuple] = []

    def add_bypass(self) -> None:
        self.calls.append(("add_bypass",))

    def remove_bypass(self) -> None:
        self.calls.append(("remove_bypass",))

    def add_bypass_batch(self, kind: str, text: str) -> bool:
        self.calls.append(("add_bypass_batch", kind, text))
        return True

    def remove_bypass_domain(self) -> None:
        self.calls.append(("remove_bypass_domain",))

    def remove_bypass_cidr(self) -> None:
        self.calls.append(("remove_bypass_cidr",))

    def on_lan_direct(self) -> None:
        seen = None if self.flag is None else list(self.flag.values)
        self.calls.append(("on_lan_direct", seen))


def _lang_text(key: str) -> str:
    return i18n_t(key, get_language())


def _show(page: DirectPage) -> None:
    page.resize(480, 640)
    page.show()
    QApplication.processEvents()


def main() -> int:
    source = _ROOT / "qt_direct.py"
    imported = _imports_of(source)
    _assert("app" not in imported, "qt_direct imports app")
    _assert("engine" not in imported, "qt_direct imports engine")
    _assert("engine_helper" not in imported, "qt_direct imports engine_helper")
    _assert("qt_tokens" in imported, "qt_direct does not import qt_tokens")
    _assert("qt_paste" in imported, "qt_direct does not import qt_paste")
    _assert(_inline_imports(source) == [], "import is not at module top")
    text = source.read_text(encoding="utf-8")
    _assert(re.search(r"#[0-9A-Fa-f]{3,8}\b", text) is None, "hex color literal in qt_direct")

    app = QApplication.instance() or QApplication([])
    del app

    controller = _Controller()
    page = DirectPage(controller)
    _show(page)
    _assert(page.objectName() == "directPage", "page objectName")
    _assert(page.accessibleName() == _lang_text("bypass_title"), "page accessible name")

    programs = page.findChild(QPushButton, "bypassPrograms")
    sites = page.findChild(QPushButton, "bypassSites")
    ips = page.findChild(QPushButton, "bypassIps")
    program_list = page.findChild(QListWidget, "bypassProgramList")
    site_list = page.findChild(QListWidget, "bypassSiteList")
    ip_list = page.findChild(QListWidget, "bypassIpList")
    entry = page.findChild(QLineEdit, "bypassEntry")
    empty = page.findChild(QLabel, "bypassEmpty")
    _assert(programs is not None and sites is not None and ips is not None, "segment buttons")
    _assert(program_list is not None and site_list is not None and ip_list is not None, "lists")
    _assert(entry is not None and empty is not None, "entry and empty label")
    assert programs is not None
    assert sites is not None
    assert ips is not None
    assert program_list is not None
    assert site_list is not None
    assert ip_list is not None
    assert entry is not None
    assert empty is not None

    _assert(programs.text() == _lang_text("bypass_programs"), "programs label")
    _assert(sites.text() == _lang_text("bypass_sites"), "sites label")
    _assert(ips.text() == _lang_text("bypass_ips"), "ips label")
    _assert(programs.accessibleName() == _lang_text("bypass_programs"), "programs accessible")
    _assert(program_list.isVisible(), "programs list starts visible")
    _assert(not site_list.isVisible(), "sites list starts hidden")
    _assert(not ip_list.isVisible(), "ips list starts hidden")
    _assert(not entry.isVisible(), "entry hidden on programs")
    _assert(empty.isVisible(), "empty label visible")
    _assert(empty.text() == _lang_text("bypass_empty"), "programs empty text")
    _assert(page.selected_bypass() == "", "no program row")
    _assert(page.selected_bypass_domain() == "", "no site row")
    _assert(page.selected_bypass_cidr() == "", "no ip row")

    _assert(any(isinstance(item, PasteFilter) for item in entry.children()), "PasteFilter on the entry")

    sites.click()
    QApplication.processEvents()
    _assert(site_list.isVisible(), "sites list visible")
    _assert(not program_list.isVisible(), "programs list hidden on sites")
    _assert(not ip_list.isVisible(), "ips list hidden on sites")
    _assert(entry.isVisible(), "entry visible on sites")
    _assert(empty.text() == _lang_text("bypass_empty_rules"), "sites empty text")
    _assert(empty.isVisible(), "sites empty label")

    clip = QGuiApplication.clipboard()
    previous = clip.text()
    try:
        clip.setText("example.com")
        QApplication.sendEvent(entry, _key_paste())
        QApplication.processEvents()
        other = QLineEdit()
        other.show()
        QApplication.sendEvent(other, _key_paste())
        QApplication.processEvents()
        _assert(other.text() != "example.com", "paste filter is not on the whole window")
    finally:
        clip.setText(previous)
    batch = [call for call in controller.calls if call[0] == "add_bypass_batch"]
    _assert(batch == [("add_bypass_batch", "sites", "example.com")], "one sites paste")
    _assert(entry.text() == "", "paste does not leave text in the entry")

    ips.click()
    QApplication.processEvents()
    _assert(ip_list.isVisible(), "ips list visible")
    _assert(not site_list.isVisible(), "sites list hidden on ips")
    _assert(empty.text() == _lang_text("bypass_empty_rules"), "ips empty text")
    page.removeSelected()
    _assert(("remove_bypass_cidr",) in controller.calls, "ips remove")

    sites.click()
    page.removeSelected()
    _assert(("remove_bypass_domain",) in controller.calls, "sites remove")

    page.render_bypass_domains(["example.com"])
    QApplication.processEvents()
    _assert(not empty.isVisible(), "sites list no longer empty")
    site_list.setCurrentRow(0)
    _assert(page.selected_bypass_domain() == "example.com", "selected site row")
    _assert(page.selected_bypass() == "", "program accessor stays empty")
    _assert(page.selected_bypass_cidr() == "", "ip accessor stays empty")

    programs.click()
    QApplication.processEvents()
    _assert(program_list.isVisible(), "back to programs")
    _assert(empty.text() == _lang_text("bypass_empty"), "programs empty again")
    _assert(page.selected_bypass_domain() == "", "hidden site row is not selected")
    page.addProgram()
    page.removeSelected()
    _assert(("add_bypass",) in controller.calls, "add program")
    _assert(("remove_bypass",) in controller.calls, "remove program")

    lan = page.findChild(QCheckBox, "lanDirect")
    _assert(lan is not None, "lan checkbox")
    assert lan is not None
    _assert(lan.text() == _lang_text("lan_direct"), "lan label")
    _assert(lan.accessibleName() == _lang_text("lan_direct"), "lan accessible")
    before = len(controller.calls)
    lan.click()
    QApplication.processEvents()
    _assert(controller.calls[before:] == [("on_lan_direct", None)], "lan calls controller")

    flag = _Flag()
    flagged = _Controller(flag)
    flagged_page = DirectPage(flagged, lan_flag=flag)
    _show(flagged_page)
    flagged_lan = flagged_page.findChild(QCheckBox, "lanDirect")
    _assert(flagged_lan is not None, "flagged lan checkbox")
    assert flagged_lan is not None
    flagged_lan.click()
    QApplication.processEvents()
    _assert(flag.values == [True], "flag set")
    _assert(flagged.calls == [("on_lan_direct", [True])], "controller sees the flag already set")

    page.retranslate()
    _assert(programs.text() == _lang_text("bypass_programs"), "retranslate programs")

    print("qt direct tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
