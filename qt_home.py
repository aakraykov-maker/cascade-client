"""Home tab: power, reach, and the connection lines. Timings stay on the controller."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from connection import format_session_line, format_speed_line
from i18n import t
from qt_power import PowerButton, status_key
from qt_tokens import TOKENS
from store import get_language

_CONNECT_STATES = frozenset({"off", "on", "connecting", "stopping", "switching"})
_TEXT_WIDTH = 360


def reach_role(*, ok: bool, connecting: bool) -> str:
    """Token role for the reach dot. Connecting is wait; otherwise ok or bad."""
    if connecting:
        return "wait"
    if ok:
        return "ok"
    return "bad"


def _apply_role(widget: QWidget, role: str) -> None:
    widget.setProperty("role", role)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _label(name: str, text: str, *, role: str, bold: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setAccessibleName(text)
    label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
    label.setWordWrap(True)
    label.setFixedWidth(_TEXT_WIDTH)
    font = QFont("Segoe UI")
    font.setPixelSize(16 if bold or role == "" else 14)
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    label.setFont(font)
    _apply_role(label, role)
    return label


class ReachDot(QWidget):
    """16 px reach lamp. It is not a second connection state."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reachDot")
        self.setAccessibleName("reachDot")
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._role = "bad"

    @property
    def role(self) -> str:
        return self._role

    def set_role(self, role: str) -> None:
        self._role = role
        self.update()

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        try:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(TOKENS[self._role]))
            painter.drawEllipse(QRectF(0.5, 0.5, 15.0, 15.0))
        finally:
            painter.end()


class HomePage(QWidget):
    """Power button, reach dot, and the lines under them. No connect timer."""

    def __init__(self, controller: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("homePage")
        self._connect_state = "off"
        self._stop_noted = False
        self._hovering = False
        self._hold: float | None = None
        self._reach_ok = False
        self._reach_connecting = False
        self._detail_kind = ""
        self._traffic_numbers: tuple[int, int, int, int, int] | None = (0, 0, 0, 0, 0)
        self._config_name = ""

        self._holder = QWidget(self)
        self._holder.setFixedSize(196, 196)
        self.power = PowerButton(
            self._holder,
            on_press=controller.on_connect_press,
            on_release=controller.on_connect_release,
            on_hover=self._on_hover,
        )
        self.power.setGeometry(0, 0, 196, 196)
        self.reachDot = ReachDot(self._holder)
        self.reachDot.move(174, 22)

        lang = self._lang()
        self.statusLabel = _label("statusLabel", t("status_off", lang), role="", bold=True)
        self.detailLabel = _label("detailLabel", "", role="muted")
        self.speedLabel = _label("speedLabel", format_speed_line(0, 0, lang), role="")
        self.sessionLabel = _label(
            "sessionLabel",
            format_session_line(0, 0, 0, lang),
            role="muted",
        )
        self.configNameLabel = _label("configNameLabel", t("no_config", lang), role="muted")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 10, 24, 16)
        layout.setSpacing(0)
        layout.addWidget(self._holder, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(4)
        layout.addWidget(self.statusLabel, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(2)
        layout.addWidget(self.detailLabel, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(6)
        layout.addWidget(self.speedLabel, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(2)
        layout.addWidget(self.sessionLabel, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(12)
        layout.addWidget(self.configNameLabel, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)

        self._apply_button()
        self._apply_status()
        self._apply_reach()
        self._apply_names()

    def _lang(self) -> str:
        return get_language()

    def _on_hover(self, hovering: bool) -> None:
        self._hovering = bool(hovering)
        self._apply_button()

    def _lock_on(self) -> bool:
        if self._connect_state != "connecting":
            return False
        ask = getattr(self.controller, "connect_lock_active", None)
        if not callable(ask):
            return False
        return bool(ask())

    def _apply_button(self) -> None:
        self.power.set_state(
            self._connect_state,
            lock_on=self._lock_on(),
            hovering=self._hovering,
            hold=self._hold,
            stop_noted=self._stop_noted,
        )

    def _set_text(self, label: QLabel, text: str) -> None:
        label.setText(text)
        label.setAccessibleName(text)

    def _apply_status(self) -> None:
        lang = self._lang()
        key = status_key(self._connect_state, stop_noted=self._stop_noted)
        self._set_text(self.statusLabel, t(key, lang))
        if self._connect_state == "on":
            role = "ok"
        elif self._connect_state in {"connecting", "stopping", "switching"}:
            role = "wait"
        else:
            role = ""
        _apply_role(self.statusLabel, role)
        if self._connect_state == "on" or self._connect_state == "stopping":
            button_key = "tray_disconnect"
        elif self._connect_state in {"connecting", "switching"}:
            button_key = "tray_cancel"
        else:
            button_key = "tray_connect"
        self.power.setAccessibleName(t(button_key, lang))

    def _apply_reach(self) -> None:
        self.reachDot.set_role(
            reach_role(ok=self._reach_ok, connecting=self._reach_connecting)
        )

    def _apply_detail_role(self) -> None:
        if self._detail_kind == "error":
            role = "bad"
        elif self._detail_kind == "ok":
            role = "ok"
        else:
            role = "muted"
        _apply_role(self.detailLabel, role)

    def _show_formatted_traffic(self) -> None:
        numbers = self._traffic_numbers
        if numbers is None:
            return
        down_bps, up_bps, sess_down, sess_up, seconds = numbers
        lang = self._lang()
        self._set_text(self.speedLabel, format_speed_line(down_bps, up_bps, lang))
        self._set_text(
            self.sessionLabel,
            format_session_line(sess_down, sess_up, seconds, lang),
        )

    def _apply_config(self) -> None:
        lang = self._lang()
        shown = self._config_name.strip() or t("no_config", lang)
        self._set_text(self.configNameLabel, shown)

    def _apply_names(self) -> None:
        self.setAccessibleName(t("nav_home", self._lang()))

    def retranslate(self) -> None:
        self._apply_status()
        self._apply_detail_role()
        self._show_formatted_traffic()
        self._apply_config()
        self._apply_names()

    def set_detail(self, text: str, *, kind: str = "") -> None:
        self._detail_kind = kind
        self._set_text(self.detailLabel, text)
        self._apply_detail_role()

    def set_traffic(self, speed: str, session: str) -> None:
        self._traffic_numbers = None
        self._set_text(self.speedLabel, speed)
        self._set_text(self.sessionLabel, session)

    def set_traffic_values(
        self,
        down_bps: int,
        up_bps: int,
        sess_down: int,
        sess_up: int,
        seconds: int,
    ) -> None:
        self._traffic_numbers = (
            int(down_bps),
            int(up_bps),
            int(sess_down),
            int(sess_up),
            int(seconds),
        )
        self._show_formatted_traffic()

    def set_reach_lamp(self, ok: bool, connecting: bool | None = None) -> None:
        self._reach_ok = bool(ok)
        if connecting is None:
            connecting = self._connect_state == "connecting"
        self._reach_connecting = bool(connecting)
        self._apply_reach()

    def draw_connect(self, state: bool | str) -> None:
        if isinstance(state, bool):
            normalized = "on" if state else "off"
        else:
            normalized = state
        if normalized not in _CONNECT_STATES:
            normalized = "off"
        if normalized != "stopping":
            self._stop_noted = False
        self._connect_state = normalized
        self._reach_connecting = normalized in {"connecting", "switching"}
        self._apply_button()
        self._apply_status()
        self._apply_reach()

    def show_stop_in_progress(self, clicked: bool) -> None:
        self._stop_noted = bool(clicked)
        if self._connect_state != "stopping":
            self.draw_connect("stopping")
            return
        self._apply_button()
        self._apply_status()

    def show_connect_hold_ring(self, progress: float) -> None:
        self._hold = float(progress)
        self._apply_button()

    def hide_connect_hold_ring(self) -> None:
        self._hold = None
        self._apply_button()

    def set_config_name(self, name: str) -> None:
        self._config_name = name
        self._apply_config()
