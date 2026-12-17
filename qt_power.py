"""Flat power button. Draws state, lock, spinner, and hold; timings stay outside."""

from __future__ import annotations

from PySide6.QtCore import (
    Property,
    QAbstractAnimation,
    QEasingCurve,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

import qt_motion
from qt_icons import paint_icon
from qt_tokens import TOKENS

_BOX = 196
_CIRCLE = 168
_HOLD = 190
_SPIN_STEP = 8
# Same pulse as the existing arc: 8 degrees, 40 ms. Not a second spinner.
_SPIN_TURN_MS = int(360 / _SPIN_STEP * 40)
_ARC_SPAN = 110.0

_LOOK: dict[str, tuple[str, str, bool]] = {
    "off": ("control", "muted", False),
    "connecting": ("wait", "wait", True),
    "on": ("accent", "accent", False),
    "stopping": ("control", "wait", True),
    "switching": ("accent", "accent", True),
}

_COLOR = {name: QColor(value) for name, value in TOKENS.items()}


def hide_connect_spinner(*, lock_active: bool, hovering: bool) -> bool:
    """During the connect lock, hover shows only the lock; leave restores the spinner."""
    return bool(lock_active) and bool(hovering)


def status_key(state: str, *, stop_noted: bool) -> str:
    """i18n key for the connection line. Stopping after a repeat press is noted."""
    if state == "stopping" and stop_noted:
        return "stop_in_progress"
    return f"status_{state}"


def spin_angle(pulse: int, reduced_motion: bool) -> int:
    """Spinner position in degrees. Reduced motion keeps the arc still."""
    if reduced_motion:
        return 0
    return (int(pulse) * _SPIN_STEP) % 360


def _clamp_hold(hold: float | None) -> float | None:
    if hold is None:
        return None
    value = float(hold)
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def _mix(start: QColor, end: QColor, progress: float) -> QColor:
    amount = 0.0 if progress < 0.0 else 1.0 if progress > 1.0 else progress
    return QColor(
        round(start.red() + (end.red() - start.red()) * amount),
        round(start.green() + (end.green() - start.green()) * amount),
        round(start.blue() + (end.blue() - start.blue()) * amount),
    )


class PowerButton(QWidget):
    """Self-drawn round power control. Reports press, release, and hover."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        on_press=None,
        on_release=None,
        on_hover=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("powerButton")
        self.setMinimumSize(44, 44)
        self.resize(_BOX, _BOX)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.on_press = on_press
        self.on_release = on_release
        self.on_hover = on_hover
        self._state = "off"
        self._lock_on = False
        self._hovering = False
        self._hold: float | None = None
        self._stop_noted = False
        self._pulse = 0
        self._reduced_motion = False
        self._pressed = False
        self._press_scale = 1.0
        self._mode = ""
        self._state_t = 1.0
        self._motion_gen = 0
        self._active_gen = 0
        self._close_angle = 0
        self._ring_from = QColor(_COLOR["control"])
        self._ring_to = QColor(_COLOR["control"])
        self._ring_color = QColor(_COLOR["control"])

        self._press_anim = QPropertyAnimation(self, b"pressScale", self)
        self._press_anim.setDuration(qt_motion.PRESS_MS)
        self._press_anim.setEasingCurve(qt_motion.ease_out_curve())
        self._spin_anim = QPropertyAnimation(self, b"pulsePosition", self)
        self._spin_anim.setStartValue(0.0)
        self._spin_anim.setEndValue(float(360 / _SPIN_STEP))
        self._spin_anim.setDuration(_SPIN_TURN_MS)
        self._spin_anim.setLoopCount(-1)
        self._spin_anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.Linear))
        self._state_anim = QVariantAnimation(self)
        self._state_anim.setEasingCurve(qt_motion.ease_out_curve())
        self._state_anim.valueChanged.connect(self._on_state_tick)
        self._state_anim.finished.connect(self._on_state_finished)

    def sizeHint(self) -> QSize:
        return QSize(_BOX, _BOX)

    def minimumSizeHint(self) -> QSize:
        return QSize(44, 44)

    def getPressScale(self) -> float:
        return self._press_scale

    def setPressScale(self, value: float) -> None:
        self._press_scale = float(value)
        self.update()

    def getPulsePosition(self) -> float:
        return float(self._pulse)

    def setPulsePosition(self, value: float) -> None:
        self._pulse = int(value)
        self.update()

    pressScale = Property(float, getPressScale, setPressScale)
    pulsePosition = Property(float, getPulsePosition, setPulsePosition)

    def set_state(
        self,
        state: str,
        *,
        lock_on: bool,
        hovering: bool,
        hold: float | None,
        stop_noted: bool,
    ) -> None:
        previous = self._state
        self._state = state
        self._lock_on = bool(lock_on)
        self._hovering = bool(hovering)
        self._hold = _clamp_hold(hold)
        self._stop_noted = bool(stop_noted)
        if state != previous:
            self._retarget(previous)
        self._sync_spin()
        self.update()

    def set_pulse(self, pulse: int, *, reduced_motion: bool) -> None:
        self._pulse = int(pulse)
        self._reduced_motion = bool(reduced_motion)
        self._sync_spin()
        self.update()

    def press_scale(self) -> float:
        return self._press_scale

    def press_motion_ms(self) -> int:
        return int(self._press_anim.duration())

    def press_motion_target(self) -> float:
        value = self._press_anim.endValue()
        if value is None:
            return self._press_scale
        return float(value)

    def state_motion_ms(self) -> int:
        return int(self._state_anim.duration())

    def press_motion_running(self) -> bool:
        return self._press_anim.state() == QAbstractAnimation.State.Running

    def state_motion_running(self) -> bool:
        return self._state_anim.state() == QAbstractAnimation.State.Running

    def spin_running(self) -> bool:
        return self._spin_anim.state() == QAbstractAnimation.State.Running

    def halo_active(self) -> bool:
        return self._mode == "close" and not self._reduced()

    def painted_arc_angle(self) -> int:
        if self._mode == "close" and not self._reduced():
            return int(self._close_angle) % 360
        return spin_angle(self._pulse, self._reduced())

    def ring_hex(self) -> str:
        color = _COLOR["ink"] if self._pressed else self._displayed_ring()
        return color.name(QColor.NameFormat.HexRgb)

    @property
    def state(self) -> str:
        return self._state

    @property
    def lock_on(self) -> bool:
        return self._lock_on

    @property
    def hovering(self) -> bool:
        return self._hovering

    @property
    def hold(self) -> float | None:
        return self._hold

    @property
    def stop_noted(self) -> bool:
        return self._stop_noted

    def shows_spinner(self) -> bool:
        look = _LOOK.get(self._state)
        busy = bool(look[2]) if look is not None else False
        if not busy:
            return False
        return not self._spinner_hidden()

    def _reduced(self) -> bool:
        if self._reduced_motion:
            return True
        return not qt_motion.client_area_animation_enabled()

    def _spinner_hidden(self) -> bool:
        return hide_connect_spinner(lock_active=self._lock_on, hovering=self._hovering)

    def _ring_role(self) -> str:
        look = _LOOK.get(self._state, _LOOK["off"])
        return look[0]

    def _displayed_ring(self) -> QColor:
        if self._mode == "close":
            return _mix(_COLOR["blue"], _COLOR["cyan"], self._state_t)
        if self._mode == "blend":
            return _mix(self._ring_from, self._ring_to, self._state_t)
        return QColor(self._ring_color)

    def _retarget(self, previous: str) -> None:
        """Replace any in-flight state motion. A connect halo does not finish first."""
        current = QColor(self._displayed_ring())
        target = QColor(_COLOR[self._ring_role()])
        mode = "close" if previous == "connecting" and self._state == "on" else "blend"
        self._begin(mode, current, target)

    def _scale(self) -> float:
        side = float(min(self.width(), self.height()))
        if side <= 0:
            return 0.0
        if side >= _BOX:
            return 1.0
        return side / _BOX

    def _disc(self, diameter: float) -> QRectF:
        drawn = diameter * self._scale()
        x = (self.width() - drawn) / 2.0
        y = (self.height() - drawn) / 2.0
        return QRectF(x, y, drawn, drawn)

    def _move_press(self, target: float, duration: int) -> None:
        if self._reduced():
            self._press_anim.stop()
            self.setPressScale(1.0)
            return
        self._press_anim.stop()
        self._press_anim.setDuration(duration)
        self._press_anim.setEasingCurve(qt_motion.ease_out_curve())
        self._press_anim.setStartValue(self._press_scale)
        self._press_anim.setEndValue(target)
        self._press_anim.start()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._move_press(qt_motion.PRESS_SCALE, qt_motion.PRESS_MS)
            if self.on_press is not None:
                self.on_press()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = False
            self._move_press(1.0, qt_motion.FAST_MS)
            if self.on_release is not None:
                self.on_release()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        if self.on_hover is not None:
            self.on_hover(True)

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        if self.on_hover is not None:
            self.on_hover(False)

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, painter: QPainter) -> None:
        scale = self._scale()
        if scale <= 0:
            return
        painter.fillRect(self.rect(), _COLOR["ground"])
        painter.save()
        if self._press_scale != 1.0:
            center = self.rect().center()
            painter.translate(center)
            painter.scale(self._press_scale, self._press_scale)
            painter.translate(-center)
        try:
            if self._hold is not None:
                self._paint_hold(painter, scale)
            if self._mode == "close" and not self._reduced():
                self._paint_close(painter, scale)
            else:
                self._paint_settled(painter, scale)
            if self._lock_on:
                self._paint_lock(painter, scale)
        finally:
            painter.restore()

    def _paint_settled(self, painter: QPainter, scale: float) -> None:
        look = _LOOK.get(self._state, _LOOK["off"])
        _ring_role, mark_role, _busy = look
        ring_color = _COLOR["ink"] if self._pressed else self._displayed_ring()
        mark_color = _COLOR["blue"] if self._state == "connecting" else _COLOR[mark_role]
        ring_width = (4.0 if self._state == "on" else 3.0) + (1.0 if self._pressed else 0.0)
        pen = QPen(ring_color)
        pen.setWidthF(ring_width * scale)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(self._disc(_CIRCLE))
        if self.shows_spinner():
            self._paint_spinner(painter, scale, mark_color)
        elif not self._lock_on:
            self._paint_power_mark(painter, scale, mark_color)

    def _paint_hold(self, painter: QPainter, scale: float) -> None:
        # Linear with the controller's 3 s progress. The ring is not a second timer.
        track = QPen(_COLOR["line"])
        track.setWidthF(3.0 * scale)
        track.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(track)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        disc = self._disc(_HOLD)
        painter.drawEllipse(disc)
        progress = self._hold if self._hold is not None else 0.0
        if progress <= 0.0:
            return
        arc = QPen(_COLOR["accent"])
        arc.setWidthF(3.0 * scale)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        span = -360 * 16 if progress >= 1.0 else -int(round(progress * 360 * 16))
        painter.drawArc(disc, 90 * 16, span)

    def _paint_spinner(
        self,
        painter: QPainter,
        scale: float,
        color: QColor,
        *,
        diameter: float | None = None,
        span: float = _ARC_SPAN,
        angle: int | None = None,
    ) -> None:
        pen = QPen(color)
        pen.setWidthF(4.0 * scale)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if angle is None:
            angle = spin_angle(self._pulse, self._reduced())
        if diameter is None:
            diameter = _CIRCLE * 0.42
        disc = self._disc(diameter)
        if span >= 359.0:
            painter.drawEllipse(disc)
            return
        painter.drawArc(disc, int(angle) * 16, int(round(span * 16)))

    def _paint_close(self, painter: QPainter, scale: float) -> None:
        progress = self._state_t
        faded = QColor(self._ring_from)
        faded.setAlphaF(max(0.0, 1.0 - progress))
        pen = QPen(_COLOR["ink"] if self._pressed else faded)
        pen.setWidthF((3.0 + (1.0 if self._pressed else 0.0)) * scale)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(self._disc(_CIRCLE))
        color = _COLOR["ink"] if self._pressed else _mix(_COLOR["blue"], _COLOR["cyan"], progress)
        span = _ARC_SPAN + (360.0 - _ARC_SPAN) * progress
        diameter = _CIRCLE * (0.42 + 0.58 * progress)
        self._paint_spinner(
            painter,
            scale,
            color,
            diameter=diameter,
            span=span,
            angle=self._close_angle,
        )
        self._paint_halo(painter, scale, progress)
        painter.save()
        painter.setOpacity(progress)
        self._paint_power_mark(painter, scale, _COLOR["cyan"])
        painter.restore()

    def _paint_halo(self, painter: QPainter, scale: float, progress: float) -> None:
        color = QColor(_COLOR["cyan"])
        color.setAlphaF(max(0.0, (1.0 - progress) * 0.45))
        pen = QPen(color)
        pen.setWidthF(10.0 * scale)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(self._disc(_CIRCLE * (1.0 + 0.08 * progress)))

    def _paint_power_mark(self, painter: QPainter, scale: float, color: QColor) -> None:
        del scale
        icon = self._disc(_CIRCLE * 0.34)
        paint_icon(painter, "power", color.name(QColor.NameFormat.HexRgb), icon)

    def _paint_lock(self, painter: QPainter, scale: float) -> None:
        pen = QPen(_COLOR["ink"])
        pen.setWidthF(max(2.0, 3.0 * scale))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        circle = self._disc(_CIRCLE)
        body_w = circle.width() * 0.22
        body_h = circle.width() * 0.16
        center = circle.center()
        body = QRectF(
            center.x() - body_w / 2.0,
            center.y() - body_h * 0.15,
            body_w,
            body_h,
        )
        painter.drawRoundedRect(body, 4.0 * scale, 4.0 * scale)
        shackle_w = body_w * 0.62
        shackle_h = body_h * 1.15
        shackle = QRectF(
            center.x() - shackle_w / 2.0,
            body.top() - shackle_h / 2.0,
            shackle_w,
            shackle_h,
        )
        painter.drawArc(shackle, 0, 180 * 16)

    def _sync_spin(self) -> None:
        busy = self._state in {"connecting", "stopping", "switching"}
        if busy and not self._reduced():
            if self._spin_anim.state() != QAbstractAnimation.State.Running:
                self._spin_anim.start()
            return
        self._spin_anim.stop()

    def _on_state_tick(self, value: object) -> None:
        if self._active_gen != self._motion_gen:
            return
        self._state_t = float(value)
        self.update()

    def _on_state_finished(self) -> None:
        if self._active_gen != self._motion_gen:
            return
        if self._state_anim.currentTime() < self._state_anim.duration():
            return
        self._ring_color = QColor(self._ring_to)
        self._mode = ""
        self._state_t = 1.0
        self.update()

    def _begin(self, mode: str, current: QColor, target: QColor) -> None:
        self._motion_gen += 1
        self._active_gen = -1
        self._state_anim.stop()
        if self._reduced():
            self._mode = ""
            self._state_t = 1.0
            self._ring_color = QColor(target)
            self._ring_to = QColor(target)
            return
        if mode == "close":
            self._close_angle = spin_angle(self._pulse, False)
        self._active_gen = self._motion_gen
        self._ring_from = QColor(current)
        self._ring_to = QColor(target)
        self._mode = mode
        self._state_t = 0.0
        duration = qt_motion.STATE_MS if mode == "close" else qt_motion.BASE_MS
        self._state_anim.setDuration(duration)
        self._state_anim.setEasingCurve(qt_motion.ease_out_curve())
        self._state_anim.setStartValue(0.0)
        self._state_anim.setEndValue(1.0)
        self._state_anim.start()
