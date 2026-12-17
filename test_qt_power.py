"""Offscreen checks for the flat power button."""

from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

import qt_power
from qt_power import PowerButton, spin_angle, status_key
from ui import hide_connect_spinner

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


def _send_click(button: PowerButton) -> None:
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


def _send_hover(button: PowerButton, inside: bool) -> None:
    local = QPointF(button.width() / 2.0, button.height() / 2.0)
    screen = QPointF(button.mapToGlobal(local.toPoint()))
    if inside:
        event = QEnterEvent(local, local, screen)
    else:
        event = QEvent(QEvent.Type.Leave)
    QApplication.sendEvent(button, event)


def main() -> int:
    source = _ROOT / "qt_power.py"
    imported = _imports_of(source)
    _assert("app" not in imported, "qt_power imports app")
    _assert("engine" not in imported, "qt_power imports engine")
    _assert("engine_helper" not in imported, "qt_power imports engine_helper")
    _assert("PySide6" in imported, "qt_power does not import PySide6")
    _assert("ui" in imported, "qt_power does not import ui")
    _assert("qt_tokens" in imported, "qt_power does not import qt_tokens")
    _assert(_inline_imports(source) == [], "import is not at module top")
    text = source.read_text(encoding="utf-8")
    _assert("setStyleSheet" not in text, "stylesheet is set from this widget")
    _assert(re.search(r"#[0-9A-Fa-f]{3,8}\b", text) is None, "hex color literal in qt_power")

    app = QApplication.instance() or QApplication([])
    del app

    presses: list[str] = []
    releases: list[str] = []
    hovers: list[bool] = []
    button = PowerButton(
        on_press=lambda: presses.append("press"),
        on_release=lambda: releases.append("release"),
        on_hover=hovers.append,
    )
    _assert(button.objectName() == "powerButton", "objectName")
    _assert(button.minimumWidth() >= 44 and button.minimumHeight() >= 44, "minimum size")
    hint = button.sizeHint()
    _assert(168 <= qt_power._CIRCLE <= 196, "circle diameter")
    _assert(hint.width() == 196 and hint.height() == 196, "placeable size")
    _assert("clicked" not in type(button).__dict__, "clicked signal")

    seen: list[tuple[bool, bool]] = []
    original = qt_power.hide_connect_spinner

    def spy(*, lock_active: bool, hovering: bool) -> bool:
        seen.append((bool(lock_active), bool(hovering)))
        return original(lock_active=lock_active, hovering=hovering)

    qt_power.hide_connect_spinner = spy
    try:
        button.set_state(
            "connecting",
            lock_on=True,
            hovering=True,
            hold=None,
            stop_noted=False,
        )
        _assert(button.shows_spinner() is False, "hover during lock still shows spinner")
        _assert((True, True) in seen, "hide_connect_spinner was not consulted")
        _assert(
            hide_connect_spinner(lock_active=True, hovering=True) is True,
            "helper does not hide on lock hover",
        )
        button.set_state(
            "connecting",
            lock_on=True,
            hovering=False,
            hold=0.5,
            stop_noted=False,
        )
        _assert(button.shows_spinner() is True, "spinner hidden without hover")
        _assert(button.hold == 0.5, "hold 0.5 was not stored")
    finally:
        qt_power.hide_connect_spinner = original

    _assert(spin_angle(15, True) == 0, "reduced motion angle")
    _assert(spin_angle(15, False) == 120, "motion angle")
    button.set_pulse(15, reduced_motion=True)
    _assert(status_key("stopping", stop_noted=True) == "stop_in_progress", "stop noted key")
    _assert(status_key("stopping", stop_noted=False) == "status_stopping", "stopping key")
    _assert(status_key("off", stop_noted=False) == "status_off", "off key")
    _assert(status_key("on", stop_noted=True) == "status_on", "on key")
    _assert(status_key("connecting", stop_noted=False) == "status_connecting", "connecting key")
    _assert(status_key("switching", stop_noted=False) == "status_switching", "switching key")

    for state in ("off", "connecting", "on", "stopping", "switching"):
        button.set_state(
            state,
            lock_on=state == "connecting",
            hovering=False,
            hold=0.25 if state == "stopping" else None,
            stop_noted=state == "stopping",
        )
        button.grab()

    presses.clear()
    releases.clear()
    _send_click(button)
    _assert(presses == ["press"], f"press calls: {presses}")
    _assert(releases == ["release"], f"release calls: {releases}")
    _assert(presses.count("press") == 1 and releases.count("release") == 1, "release also clicked")

    hovers.clear()
    _send_hover(button, True)
    _send_hover(button, False)
    _assert(hovers == [True, False], f"hover callback: {hovers}")

    _assert("app" not in sys.modules, "app was imported")
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
