"""Offscreen checks for the home tab. A fake controller, no tunnel."""

from __future__ import annotations

import ast
import os
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel

from connection import format_session_line, format_speed_line
from i18n import t
from qt_home import HomePage, reach_role
from store import get_language

_ROOT = Path(__file__).resolve().parent
_FORBIDDEN = ("app", "engine", "engine_helper", "latency")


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


class _Controller:
    def __init__(self) -> None:
        self.presses: list[str] = []
        self.releases: list[str] = []
        self.lock = False

    def on_connect_press(self, _event=None) -> None:
        self.presses.append("press")

    def on_connect_release(self, _event=None) -> None:
        self.releases.append("release")

    def connect_lock_active(self) -> bool:
        return self.lock


def _send_click(button) -> None:
    local = QPointF(button.width() / 2.0, button.height() / 2.0)
    screen = QPointF(button.mapToGlobal(local.toPoint()))
    left = Qt.MouseButton.LeftButton
    none = Qt.KeyboardModifier.NoModifier
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        local,
        local,
        screen,
        left,
        left,
        none,
    )
    release = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        local,
        local,
        screen,
        left,
        Qt.MouseButton.NoButton,
        none,
    )
    QApplication.sendEvent(button, press)
    QApplication.sendEvent(button, release)


def _send_hover(button, inside: bool) -> None:
    local = QPointF(button.width() / 2.0, button.height() / 2.0)
    screen = QPointF(button.mapToGlobal(local.toPoint()))
    if inside:
        event = QEnterEvent(local, local, screen)
    else:
        event = QEvent(QEvent.Type.Leave)
    QApplication.sendEvent(button, event)


def main() -> int:
    source = _ROOT / "qt_home.py"
    imported = _imports_of(source)
    for name in _FORBIDDEN:
        _assert(name not in imported, f"qt_home imports {name}")
    _assert(_inline_imports(source) == [], "import is not at module top")
    text = source.read_text(encoding="utf-8")
    _assert("tcp_connect_latency_ms" not in text, "latency call in qt_home")
    _assert("QTimer" not in text, "home owns a timer")
    _assert("setStyleSheet" not in text, "stylesheet is set from this widget")

    lang = get_language()
    _assert(reach_role(ok=True, connecting=True) == "wait", "connecting reach role")
    _assert(reach_role(ok=True, connecting=False) == "ok", "ok reach role")
    _assert(reach_role(ok=False, connecting=False) == "bad", "bad reach role")

    app = QApplication.instance() or QApplication([])
    del app
    controller = _Controller()
    page = HomePage(controller)
    _assert(page.objectName() == "homePage", "page objectName")
    _assert(page.accessibleName() != "", "page accessibleName")
    _assert(isinstance(page.statusLabel, QLabel), "statusLabel is not a QLabel")
    _assert(page.statusLabel.objectName() == "statusLabel", "status objectName")
    _assert(page.detailLabel.objectName() == "detailLabel", "detail objectName")
    _assert(page.speedLabel.objectName() == "speedLabel", "speed objectName")
    _assert(page.sessionLabel.objectName() == "sessionLabel", "session objectName")
    _assert(page.configNameLabel.objectName() == "configNameLabel", "config objectName")
    _assert(page.reachDot.objectName() == "reachDot", "reach objectName")
    _assert(page.reachDot.width() == 16 and page.reachDot.height() == 16, "reach size")
    _assert(page.reachDot.accessibleName() != "", "reach accessibleName")
    _assert(page.statusLabel.text() == t("status_off", lang), "idle status")
    controller._boot_pending = True
    page.refresh_status()
    _assert(page.statusLabel.text() == t("status_processing", lang), "boot wait status")
    _assert(page.statusLabel.text() == "Обработка" or lang != "ru", "russian boot wait is Обработка")
    page.draw_connect("connecting")
    _assert(page.statusLabel.text() == t("status_connecting", lang), "boot wait does not hide connecting")
    page.draw_connect("on")
    _assert(page.statusLabel.text() == t("status_on", lang), "boot wait does not hide connected")
    page.draw_connect("off")
    controller._boot_pending = False
    page.refresh_status()
    _assert(page.statusLabel.text() == t("status_off", lang), "idle status after boot")
    _assert(page.speedLabel.text() == format_speed_line(0, 0, lang), "idle speed")
    _assert(page.sessionLabel.text() == format_session_line(0, 0, 0, lang), "idle session")
    _assert(page.configNameLabel.text() == t("no_config", lang), "idle config")
    _assert(page.reachDot.role == "bad", "idle reach")

    _send_click(page.power)
    _assert(controller.presses == ["press"], "press was not recorded")
    _assert(controller.releases == ["release"], "release was not recorded")
    _send_hover(page.power, True)
    _assert(page.power.hovering is True, "hover was not passed into the button")
    _send_hover(page.power, False)
    _assert(page.power.hovering is False, "hover leave was not passed into the button")

    page.draw_connect("connecting")
    _assert(page.statusLabel.text() == t("status_connecting", lang), "connecting status")
    _assert(page.statusLabel.accessibleName() == page.statusLabel.text(), "status accessible")
    _assert(page.reachDot.role == "wait", "connecting reach")
    controller.lock = True
    page.draw_connect("connecting")
    _assert(page.power.lock_on is True, "lock was not read from the controller")
    _assert(page.power.state == "connecting", "button state")

    page.set_traffic("a", "b")
    _assert(page.speedLabel.text() == "a", "speed text")
    _assert(page.sessionLabel.text() == "b", "session text")

    page.show_stop_in_progress(True)
    _assert(page.power.stop_noted is True, "stop noted")
    _assert(page.statusLabel.text() == t("stop_in_progress", lang), "stop in progress")
    page.show_connect_hold_ring(0.4)
    _assert(page.power.hold == 0.4, "hold ring")
    page.hide_connect_hold_ring()
    _assert(page.power.hold is None, "hold ring hidden")

    page.set_reach_lamp(True, connecting=False)
    _assert(page.reachDot.role == "ok", "reach ok")
    page.set_reach_lamp(False, connecting=False)
    _assert(page.reachDot.role == "bad", "reach bad")
    page.set_detail("detail", kind="error")
    _assert(page.detailLabel.text() == "detail", "detail text")
    _assert(page.detailLabel.property("role") == "bad", "detail role")
    page.set_config_name("Office")
    _assert(page.configNameLabel.text() == "Office", "config name")

    print("qt_home ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
