"""Durations, the shared ease-out, and a faked reduced-motion snap."""

from __future__ import annotations

import ast
import os
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

import qt_motion
from qt_motion import (
    BASE_MS,
    EASE_OUT_CUBIC,
    FAST_MS,
    PRESS_MS,
    PRESS_SCALE,
    SPI_GETCLIENTAREAANIMATION,
    STATE_MS,
    animation_flag,
    ease_out_curve,
)
from qt_power import PowerButton
from qt_tokens import TOKENS

_ROOT = Path(__file__).resolve().parent


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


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


def _send_press(button: PowerButton) -> None:
    local = QPointF(button.width() / 2.0, button.height() / 2.0)
    screen = QPointF(button.mapToGlobal(local.toPoint()))
    left = Qt.MouseButton.LeftButton
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        local,
        local,
        screen,
        left,
        left,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(button, event)


def _send_release(button: PowerButton) -> None:
    local = QPointF(button.width() / 2.0, button.height() / 2.0)
    screen = QPointF(button.mapToGlobal(local.toPoint()))
    event = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        local,
        local,
        screen,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(button, event)


def _state(button: PowerButton, state: str) -> None:
    button.set_state(state, lock_on=False, hovering=False, hold=None, stop_noted=False)


def main() -> int:
    for name in ("qt_motion.py", "qt_power.py"):
        _assert(_inline_imports(_ROOT / name) == [], f"inline import in {name}")
    motion_src = (_ROOT / "qt_motion.py").read_text(encoding="utf-8")
    _assert("SystemParametersInfoW" in motion_src, "SPI reader")
    _assert(SPI_GETCLIENTAREAANIMATION == 0x1042, "SPI_GETCLIENTAREAANIMATION")
    _assert(PRESS_MS == 120, "press duration")
    _assert(FAST_MS == 160, "fast duration")
    _assert(BASE_MS == 200, "base duration")
    _assert(STATE_MS == 280, "state duration")
    _assert(PRESS_SCALE == 0.97, "press scale")
    _assert(EASE_OUT_CUBIC == ((0.23, 1.0), (0.32, 1.0)), "easing points")
    _assert(animation_flag(True, False) is False, "disabled flag snaps")
    _assert(animation_flag(True, True) is True, "enabled flag moves")
    _assert(animation_flag(False, False) is True, "failed SPI keeps motion")

    curve = ease_out_curve()
    _assert(curve.valueForProgress(0.0) == 0.0, "curve start")
    _assert(abs(curve.valueForProgress(1.0) - 1.0) < 1e-6, "curve end")
    midpoint = curve.valueForProgress(0.5)
    _assert(midpoint > 0.85, f"ease-out midpoint {midpoint}")
    quarter = curve.valueForProgress(0.25)
    _assert(quarter > 0.25, f"ease-out quarter {quarter}")
    _assert(quarter < midpoint < 1.0, "curve is increasing")

    app = QApplication.instance() or QApplication([])
    del app
    original = qt_motion.query_client_area_animation
    try:
        qt_motion.query_client_area_animation = lambda: True
        presses: list[str] = []
        button = PowerButton(
            on_press=lambda: presses.append("press"),
            on_release=lambda: presses.append("release"),
        )
        shared = ease_out_curve().valueForProgress(0.5)
        _send_press(button)
        _assert(button.press_motion_ms() == PRESS_MS, "press anim duration")
        _assert(abs(button.press_motion_target() - PRESS_SCALE) < 1e-6, "press target")
        _assert(button.press_motion_running(), "press anim did not start")
        press_curve = button._press_anim.easingCurve().valueForProgress(0.5)
        _assert(abs(press_curve - shared) < 1e-6, "press curve is not the shared curve")
        _assert(presses == ["press"], "press callback waited")
        _send_release(button)
        _assert(button.press_motion_ms() == FAST_MS, "release duration")
        _assert(abs(button.press_motion_target() - 1.0) < 1e-6, "release target")
        _assert(presses == ["press", "release"], "release callback waited")

        _state(button, "connecting")
        _assert(button.state_motion_ms() == BASE_MS, "connect blend duration")
        _assert(button.state_motion_running(), "connect blend did not start")
        _assert(button.halo_active() is False, "halo during connect")
        _assert(button.spin_running(), "connect arc is not spinning")
        _assert(button.shows_spinner() is True, "connect arc hidden")
        state_curve = button._state_anim.easingCurve().valueForProgress(0.5)
        _assert(abs(state_curve - shared) < 1e-6, "state curve is not the shared curve")

        _state(button, "on")
        _assert(button.state_motion_ms() == STATE_MS, "close duration")
        _assert(button.halo_active() is True, "connect halo")
        _assert(button.spin_running() is False, "spin continues into the ring")
        _assert(presses == ["press", "release"], "halo blocked input setup")
        _send_press(button)
        _send_release(button)
        _assert(presses == ["press", "release", "press", "release"], "halo blocked the click")
        _assert(button.halo_active() is True, "click cancelled the halo")

        _state(button, "stopping")
        _assert(button.halo_active() is False, "stop finished the connect halo")
        _assert(button.state_motion_ms() == BASE_MS, "stop blend duration")
        _assert(button._mode == "blend", "stop queued behind the halo")

        qt_motion.query_client_area_animation = lambda: False
        reduced = PowerButton()
        _state(reduced, "connecting")
        _assert(reduced.spin_running() is False, "reduced spin")
        _assert(reduced.painted_arc_angle() == 0, "reduced arc angle")
        _assert(reduced.state_motion_running() is False, "reduced blend ran")
        _assert(reduced.ring_hex().casefold() == TOKENS["blue"].casefold(), "connecting ring")
        _state(reduced, "on")
        _assert(reduced.halo_active() is False, "reduced halo")
        _assert(reduced.state_motion_running() is False, "reduced close ran")
        _assert(reduced.ring_hex().casefold() == TOKENS["cyan"].casefold(), "settled ring")
        _send_press(reduced)
        _assert(reduced.press_scale() == 1.0, "reduced scale travel")
        _assert(reduced.press_motion_running() is False, "reduced press anim")
        _send_release(reduced)
        _assert(reduced.press_scale() == 1.0, "reduced release scale")
    finally:
        qt_motion.query_client_area_animation = original

    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
