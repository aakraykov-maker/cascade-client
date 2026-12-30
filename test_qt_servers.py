"""Offscreen checks for the Servers tab. No tunnel and no real profile."""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsDropShadowEffect,
    QLabel,
    QListWidget,
    QPushButton,
    QTextEdit,
    QWidget,
)

import qt_servers
from i18n import t as i18n_t
from qt_motion import BASE_MS
from qt_paste import PasteFilter, first_vless_line
from qt_servers import UNDO_MS, AddLinkDialog, ServersPage, latency_role
from store import get_language

DUMMY = "vless://paste-selftest-not-a-real-link"
NORTH = "vless://probe@example.invalid:443#North"
SOUTH = "vless://probe@down.invalid:443#South"
_ROOT = Path(__file__).resolve().parent
_PROBE_CALLS: list[str] = []


def t(key: str) -> str:
    return i18n_t(key, get_language())


def _stub_latency(host: str, port: int, protocol: str = "", timeout: float = 2.0) -> float | None:
    del port, timeout, protocol
    _PROBE_CALLS.append(str(host))
    if str(host) == "down.invalid":
        return None
    if str(host) == "example.invalid":
        return 42.0
    return None


def _check(condition: bool, message: str) -> None:
    if not condition:
        print(message, file=sys.stderr)
        raise SystemExit(1)


class FakeController:
    def __init__(self) -> None:
        self.selected: list[str] = []
        self.deleted: list[str] = []
        self.imported = 0
        self.pasted: list[str] = []
        self.page: ServersPage | None = None

    def select_profile(self, pid: str) -> None:
        self.selected.append(pid)

    def delete_profile(self, pid: str) -> None:
        self.deleted.append(pid)

    def import_link(self) -> None:
        self.imported += 1

    def import_raw_link(self, raw: str) -> None:
        self.pasted.append(raw)
        page = self.page
        if page is None or not str(raw).lower().startswith("vless://"):
            return
        page.render_profiles([{"id": "pasted", "name": "North"}], "pasted")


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


def _button(root: QWidget, accessible: str, pid: str | None = None) -> QPushButton | None:
    for button in root.findChildren(QPushButton):
        if button.accessibleName() != accessible:
            continue
        if pid is not None and button.property("profileId") != pid:
            continue
        return button
    return None


def _settle(minimum: int) -> None:
    last = -1
    stable = 0
    for _ in range(40):
        QTest.qWait(25)
        if len(_PROBE_CALLS) == last and len(_PROBE_CALLS) >= minimum:
            stable += 1
            if stable >= 2:
                return
        else:
            stable = 0
            last = len(_PROBE_CALLS)
    _check(False, "probe did not settle")


def _row(page: ServersPage, pid: str):
    for widget in page.profileList.findChildren(QLabel, "profileName"):
        row = widget.parent()
        if row is not None and row.property("profileId") == pid:
            return row
    return None


def _latency_text(row: QWidget) -> str:
    label = row.findChild(QLabel, "profileLatency")
    _check(label is not None, "latency label missing")
    return label.text()


def _check_connected(app: QApplication) -> None:
    controller = FakeController()
    controller.process = object()
    controller.settings = {"active_id": "p2"}
    page = ServersPage(controller)
    page.render_profiles(
        [{"id": "p1", "name": "North"}, {"id": "p2", "name": "South"}],
        "p2",
    )
    page.resize(420, 560)
    page.show()
    app.processEvents()
    north = _row(page, "p1")
    south = _row(page, "p2")
    _check(north is not None and south is not None, "connected rows missing")
    north_name = north.findChild(QLabel, "profileName")
    QTest.mouseClick(north_name, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.selected == ["p1"], "select while connected did not switch")
    _check(controller.deleted == [], "select disconnected")

    delete_north = _button(page, "delete_config", "p1")
    _check(delete_north is not None, "idle delete missing")
    QTest.mouseClick(delete_north, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == [], "idle delete skipped the undo window")
    _check(_row(page, "p1") is None, "idle row stayed during undo")
    _check(_button(page, "confirm_delete", "p1") is None, "idle delete asked for confirm")
    undo = page.findChild(QPushButton, "undoButton")
    QTest.mouseClick(undo, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(_row(page, "p1") is not None, "undo did not restore the idle server")
    _check(controller.deleted == [], "undo of an idle server deleted it")

    delete_south = _button(page, "delete_config", "p2")
    _check(delete_south is not None and delete_south.isVisible(), "connected delete missing")
    QTest.mouseClick(delete_south, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == [], "connected delete ran before confirm")
    _check(not page.undoTimer.isActive(), "confirm started the undo window")
    _check(_row(page, "p2") is not None, "confirm removed the connected row")
    question = _row(page, "p2").findChild(QLabel, "deleteConnected")
    _check(question is not None and question.isVisible(), "inline confirm hidden")
    _check(question.text() == t("delete_connected"), "inline confirm text")
    keep = _button(page, "keep_server", "p2")
    _check(keep is not None and keep.isVisible(), "keep button missing")
    QTest.mouseClick(keep, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == [], "cancel deleted the connected server")
    kept = _row(page, "p2")
    _check(kept is not None, "cancel removed the connected server")
    _check(kept.property("confirming") is False, "cancel left the confirm open")
    _check(not page.undoTimer.isActive(), "cancel started the undo window")

    delete_south = _button(page, "delete_config", "p2")
    QTest.mouseClick(delete_south, Qt.MouseButton.LeftButton)
    app.processEvents()
    confirm = _button(page, "confirm_delete", "p2")
    _check(confirm is not None and confirm.isVisible(), "confirm button missing")
    QTest.mouseClick(confirm, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == [], "confirm deleted before the undo window")
    _check(_row(page, "p2") is None, "confirmed row stayed in the list")
    _check(page.undoTimer.isActive(), "confirm did not start the undo window")
    QTest.mouseClick(page.findChild(QPushButton, "undoButton"), Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(_row(page, "p2") is not None, "undo did not restore the connected server")
    _check(controller.deleted == [], "undo disconnected the server")

    delete_south = _button(page, "delete_config", "p2")
    QTest.mouseClick(delete_south, Qt.MouseButton.LeftButton)
    app.processEvents()
    QTest.mouseClick(_button(page, "confirm_delete", "p2"), Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == [], "undo window called delete")
    page.undoTimer.timeout.emit()
    app.processEvents()
    _check(controller.deleted == ["p2"], "confirmed delete did not commit")
    page.hide()
    app.processEvents()


def _check_latency(app: QApplication) -> None:
    _check(latency_role(None) is None, "unknown latency role")
    _check(latency_role(42) == "positive", "fast latency role")
    _check(latency_role(180) == "cyan", "mid latency role")
    _check(latency_role(400) == "warning", "slow latency role")
    _PROBE_CALLS.clear()
    _check(qt_servers.profile_latency_ms is _stub_latency, "latency stub was replaced")
    controller = FakeController()
    page = ServersPage(controller)
    profiles = [
        {"id": "p1", "name": "North", "body": NORTH},
        {"id": "p2", "name": "South", "body": SOUTH},
        {"id": "p3", "name": "Plain"},
    ]
    page.render_profiles(profiles, "p1")
    page.resize(420, 560)
    QTest.qWait(80)
    _check(_PROBE_CALLS == [], "hidden tab probed")
    _check(not page.latencyTimer.isActive(), "timer armed while hidden")
    page.latencyTimer.timeout.emit()
    QTest.qWait(80)
    _check(_PROBE_CALLS == [], "hidden timeout probed")

    page.show()
    _settle(2)
    _check(page.latencyTimer.isActive(), "visible tab did not arm the timer")
    _check(page.latencyTimer.interval() == 45_000, "latency interval is not 45 seconds")
    _check(_PROBE_CALLS == ["example.invalid", "down.invalid"], "visible probe set")
    north = _row(page, "p1")
    south = _row(page, "p2")
    plain = _row(page, "p3")
    _check(_latency_text(north) == t("latency_ms").format(n=42), "latency number")
    _check(north.findChild(QWidget, "latencyDot").isVisible(), "latency dot hidden")
    _check(_latency_text(south) == "", "failed probe is not quiet")
    _check(not south.findChild(QWidget, "latencyDot").isVisible(), "failed probe drew a dot")
    _check(_latency_text(plain) == "", "missing endpoint is not quiet")
    _check(not plain.findChild(QWidget, "latencyDot").isVisible(), "missing endpoint drew a dot")
    watched = page.profileList.findChildren(QLabel)
    undo_label = page.findChild(QLabel, "undoLabel")
    if undo_label is not None:
        watched.append(undo_label)
    for label in watched:
        text = label.text()
        _check("vless://" not in text, "row shows a link")
        _check("example.invalid" not in text, "row shows an endpoint")
        _check("down.invalid" not in text, "row shows an endpoint")
        _check("error" not in text.casefold(), "latency shows an error")

    seen = len(_PROBE_CALLS)
    page.hide()
    app.processEvents()
    _check(not page.latencyTimer.isActive(), "leaving the tab left the timer running")
    _settle(seen)
    frozen = len(_PROBE_CALLS)
    page.latencyTimer.timeout.emit()
    QTest.qWait(80)
    _check(len(_PROBE_CALLS) == frozen, "hidden tab probed again")

    page.show()
    _settle(frozen + 2)
    _check(len(_PROBE_CALLS) == frozen + 2, "reopening the tab did not measure once")
    page.latencyTimer.timeout.emit()
    _settle(frozen + 4)
    _check(len(_PROBE_CALLS) == frozen + 4, "the 45 second tick did not measure")
    page.hide()
    app.processEvents()


def main() -> int:
    _check(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "platform is not offscreen")
    source = (_ROOT / "qt_servers.py").read_text(encoding="utf-8")
    modules = _imports_of(_ROOT / "qt_servers.py")
    for banned in ("app", "engine", "engine_helper"):
        _check(banned not in modules, f"imports {banned}")
    _check("latency" in modules, "latency helper is not imported")
    _check(_inline_imports(_ROOT / "qt_servers.py") == [], "inline import")
    _check("vless://" not in source, "source contains a vless link")

    app = QApplication.instance() or QApplication([])
    qt_servers.profile_latency_ms = _stub_latency
    _check(qt_servers.profile_latency_ms is _stub_latency, "latency stub was not installed")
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
    QTest.qWait(40)
    _check(_PROBE_CALLS == [], "probe ran without an endpoint")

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
    paste = page.findChild(QPushButton, "pasteClipboard")
    _check(paste is not None and not paste.isVisible(), "empty-state paste stayed with servers")

    QTest.mouseClick(idle_row, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.selected == ["p1"], f"select recorded {controller.selected}")
    proto_idle = idle_row.findChild(QLabel, "profileProtocol")
    _check(proto_idle is not None and not proto_idle.isVisible(), "row without a link shows a protocol")

    delete_p2 = None
    for button in page.profileList.findChildren(QPushButton):
        if button.accessibleName() == "delete_config" and button.property("profileId") == "p2":
            delete_p2 = button
    _check(delete_p2 is not None, "delete button missing")
    _check(delete_p2.text() == t("delete_config"), "delete button text")
    list_box = page.profileList.geometry()
    QTest.mouseClick(delete_p2, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == [], "delete ran before the undo window")
    _check(controller.selected == ["p1"], f"delete also selected {controller.selected}")
    _check(_row(page, "p2") is None, "row left the list only after commit")
    _check(page.undoTimer.isActive(), "undo timer is not running")
    _check(page.undoTimer.isSingleShot(), "undo timer repeats")
    _check(page.undoTimer.interval() == UNDO_MS == 6000, "undo is not 6 seconds")
    _check(page.profileList.geometry() == list_box, "toast pushed the list")
    toast = page.findChild(QWidget, "undoToast")
    card = page.findChild(QWidget, "undoCard")
    _check(toast is not None and toast.isVisible(), "undo toast hidden")
    _check(toast.parent() is page, "toast is not a floating child of the page")
    _check(page.layout() is not None and page.layout().indexOf(toast) < 0, "toast is in the layout")
    _check(not page.profileList.isAncestorOf(toast), "toast is inside the list")
    _check(isinstance(card.graphicsEffect(), QGraphicsDropShadowEffect), "toast has no shadow")
    _check(page.toastFade.duration() == BASE_MS, "toast fade duration")
    undo = page.findChild(QPushButton, "undoButton")
    _check(undo is not None and undo.text() == t("undo"), "undo label")
    QTest.mouseClick(undo, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == [], "undo deleted the server")
    _check(not page.undoTimer.isActive(), "undo left the timer running")
    restored = _row(page, "p2")
    _check(restored is not None, "undo did not restore the row")
    delete_p2 = _button(page, "delete_config", "p2")
    _check(delete_p2 is not None, "delete button missing after undo")
    QTest.mouseClick(delete_p2, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.deleted == [], "second delete ran before the undo window")
    page.undoTimer.timeout.emit()
    app.processEvents()
    _check(controller.deleted == ["p2"], f"delete recorded {controller.deleted}")
    _check(not page.undoTimer.isActive(), "commit left the undo timer running")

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
    paste = page.findChild(QPushButton, "pasteClipboard")
    _check(paste is not None and paste.isVisible(), "empty-state paste missing")
    _check(paste.text() == t("paste_clipboard"), "empty-state paste label")
    _check(paste.accessibleName() == "paste_clipboard", "empty-state paste name")
    controller.page = page
    clip = QGuiApplication.clipboard()
    previous = clip.text()
    blob = f'"{DUMMY}"\nsecond line'
    try:
        clip.setText(blob)
        QTest.mouseClick(paste, Qt.MouseButton.LeftButton)
        app.processEvents()
    finally:
        clip.setText(previous)
    _check(controller.imported == 1, "clipboard paste opened the add dialog")
    _check(controller.pasted == [first_vless_line(blob)], "clipboard line was not stored")
    _check(page.profileList.count() == 1, "clipboard paste did not create a server")
    _check(not paste.isVisible(), "empty-state paste stayed after a server existed")
    _check(page.current_name(page._profiles, "pasted") == "North", "pasted server name")
    for label in page.findChildren(QLabel):
        _check(DUMMY not in label.text(), "clipboard paste showed the pasted line")

    _check_connected(app)
    _check_latency(app)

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

    hy2_body = (
        "hysteria2://00000000-0000-4000-8000-000000000099@example.invalid:41821/"
        "?insecure=1#mylaptop"
    )
    page.render_profiles(
        [
            {"id": "v1", "name": "North", "body": NORTH},
            {"id": "u1", "name": "mylaptop", "body": hy2_body},
        ],
        "u1",
    )
    app.processEvents()
    udp_row = _row(page, "u1")
    tcp_row = _row(page, "v1")
    _check(udp_row is not None and tcp_row is not None, "udp render missing rows")
    _check(udp_row.findChild(QLabel, "profileName").text() == "mylaptop", "hy2 name is not the fragment")
    udp_mark = udp_row.findChild(QLabel, "profileProtocol")
    tcp_mark = tcp_row.findChild(QLabel, "profileProtocol")
    _check(udp_mark is not None and udp_mark.isVisible(), "hys2 mark hidden")
    _check(udp_mark.text() == t("protocol_hys2"), "hys2 mark text")
    _check(udp_mark.accessibleName() == "protocol_hys2", "hys2 mark name")
    _check(tcp_mark is not None and tcp_mark.isVisible(), "vless mark hidden")
    _check(tcp_mark.text() == t("protocol_vless"), "vless mark text")
    _check(tcp_mark.accessibleName() == "protocol_vless", "vless mark name")
    _check(udp_row.property("active") is True, "hy2 row is not the active profile")
    _check(tcp_row.property("active") is False, "vless row stayed marked active")
    QTest.mouseClick(tcp_row, Qt.MouseButton.LeftButton)
    app.processEvents()
    _check(controller.selected[-1:] == ["v1"], "protocol row click did not select")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
