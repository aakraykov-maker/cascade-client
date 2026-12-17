"""Flat power button. Draws state, lock, spinner, and hold; timings stay outside."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from qt_tokens import TOKENS
from ui import hide_connect_spinner

_BOX = 196
_CIRCLE = 176
_HOLD = 190
_SPIN_STEP = 8

_LOOK: dict[str, tuple[str, str, bool]] = {
    "off": ("line", "muted", False),
    "connecting": ("wait", "wait", True),
    "on": ("ok", "ok", False),
    "stopping": ("line", "wait", True),
    "switching": ("accent", "accent", True),
}

_COLOR = {name: QColor(value) for name, value in TOKENS.items()}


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

    def sizeHint(self) -> QSize:
        return QSize(_BOX, _BOX)

    def minimumSizeHint(self) -> QSize:
        return QSize(44, 44)

    def set_state(
        self,
        state: str,
        *,
        lock_on: bool,
        hovering: bool,
        hold: float | None,
        stop_noted: bool,
    ) -> None:
        self._state = state
        self._lock_on = bool(lock_on)
        self._hovering = bool(hovering)
        self._hold = _clamp_hold(hold)
        self._stop_noted = bool(stop_noted)
        self.update()

    def set_pulse(self, pulse: int, *, reduced_motion: bool) -> None:
        self._pulse = int(pulse)
        self._reduced_motion = bool(reduced_motion)
        self.update()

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

    def _spinner_hidden(self) -> bool:
        return hide_connect_spinner(lock_active=self._lock_on, hovering=self._hovering)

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

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
            if self.on_press is not None:
                self.on_press()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = False
            self.update()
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
        look = _LOOK.get(self._state, _LOOK["off"])
        ring_role, mark_role, _busy = look
        ring_color = _COLOR["ink"] if self._pressed else _COLOR[ring_role]
        mark_color = _COLOR[mark_role]
        ring_width = (4.0 if self._state == "on" else 3.0) + (1.0 if self._pressed else 0.0)

        if self._hold is not None:
            self._paint_hold(painter, scale)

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
        if self._lock_on:
            self._paint_lock(painter, scale)

    def _paint_hold(self, painter: QPainter, scale: float) -> None:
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

    def _paint_spinner(self, painter: QPainter, scale: float, color: QColor) -> None:
        pen = QPen(color)
        pen.setWidthF(4.0 * scale)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        angle = spin_angle(self._pulse, self._reduced_motion)
        painter.drawArc(self._disc(_CIRCLE * 0.42), angle * 16, 110 * 16)

    def _paint_power_mark(self, painter: QPainter, scale: float, color: QColor) -> None:
        pen = QPen(color)
        pen.setWidthF(4.0 * scale)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        icon = self._disc(_CIRCLE * 0.42)
        painter.drawArc(icon, 125 * 16, 290 * 16)
        center = icon.center()
        painter.drawLine(
            QPointF(center.x(), icon.top() - 6.0 * scale),
            QPointF(center.x(), center.y()),
        )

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
