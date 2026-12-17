"""Tray icon and a state-dependent menu. Keys come from i18n; colors from TOKENS."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from i18n import DEFAULT_LANG, t
from qt_tokens import TOKENS

_ACTION_OPEN = "open"
_ACTION_TOGGLE = "toggle"
_ACTION_QUIT = "quit"


def tray_entries(*, tunnel_up: bool, busy: bool, stopping: bool) -> list[tuple[str, str]]:
    """Menu rows as (i18n key, action id). The header action id is empty."""
    if tunnel_up:
        header = "status_on"
    elif stopping:
        header = "status_stopping"
    elif busy:
        header = "status_connecting"
    else:
        header = "status_off"
    if tunnel_up or stopping:
        toggle = "tray_disconnect"
    elif busy:
        toggle = "tray_cancel"
    else:
        toggle = "tray_connect"
    return [
        (header, ""),
        ("tray_open", _ACTION_OPEN),
        (toggle, _ACTION_TOGGLE),
        ("close_quit", _ACTION_QUIT),
    ]


def _dot_color(*, tunnel_up: bool, busy: bool, stopping: bool) -> QColor:
    if tunnel_up:
        name = "ok"
    elif busy or stopping:
        name = "wait"
    else:
        name = "muted"
    return QColor(TOKENS[name])


def _chevron(painter: QPainter, unit: float, ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> None:
    painter.drawLine(QPointF(ax * unit, ay * unit), QPointF(bx * unit, by * unit))
    painter.drawLine(QPointF(bx * unit, by * unit), QPointF(cx * unit, cy * unit))


def _paint_mark(size: int, ink: QColor, dot: QColor) -> QPixmap:
    """Two chevrons in ink, plus a state dot. Drawn to stay readable at 16px."""
    unit = size / 16.0
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(ink)
        pen.setWidthF(max(1.75, 1.65 * unit))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        _chevron(painter, unit, 2, 4, 7, 8, 2, 12)
        _chevron(painter, unit, 6, 4, 11, 8, 6, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot)
        radius = max(2.0, 2.15 * unit)
        center = 13.15 * unit
        painter.drawEllipse(QPointF(center, center), radius, radius)
    finally:
        painter.end()
    return pixmap


def build_tray_icon(*, tunnel_up: bool, busy: bool, stopping: bool) -> QIcon:
    ink = QColor(TOKENS["ink"])
    dot = _dot_color(tunnel_up=tunnel_up, busy=busy, stopping=stopping)
    icon = QIcon()
    for size in (16, 20, 24, 32):
        icon.addPixmap(_paint_mark(size, ink, dot))
    return icon


def _menu_qss() -> str:
    ground = TOKENS["ground"]
    ink = TOKENS["ink"]
    muted = TOKENS["muted"]
    line = TOKENS["line"]
    return f"""
QMenu {{
    background-color: {ground};
    color: {ink};
    border: 1px solid {line};
    font-family: "Segoe UI";
    font-size: 14px;
    padding: 4px 0;
}}
QMenu::item {{
    padding: 6px 18px;
    background-color: transparent;
    color: {ink};
}}
QMenu::item:selected {{
    background-color: {line};
    color: {ink};
}}
QMenu::item:disabled {{
    color: {muted};
    background-color: transparent;
}}
QMenu::separator {{
    height: 1px;
    background-color: {line};
    margin: 4px 8px;
}}
"""


def _default_language() -> str:
    return DEFAULT_LANG


class TrayIcon(QSystemTrayIcon):
    """Monochrome mark plus a state dot. The menu is rebuilt each time it opens."""

    def __init__(
        self,
        on_open: Callable[[], None],
        on_toggle: Callable[[], None],
        on_quit: Callable[[], None],
        *,
        language: Callable[[], str] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_open = on_open
        self._on_toggle = on_toggle
        self._on_quit = on_quit
        self._language = language or _default_language
        self._tunnel_up = False
        self._busy = False
        self._stopping = False
        self._menu = QMenu()
        self._menu.setStyleSheet(_menu_qss())
        self._menu.aboutToShow.connect(self._fill_menu)
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)
        self.set_state(tunnel_up=False, busy=False, stopping=False)

    def set_state(self, *, tunnel_up: bool, busy: bool, stopping: bool) -> None:
        self._tunnel_up = bool(tunnel_up)
        self._busy = bool(busy)
        self._stopping = bool(stopping)
        self.setIcon(
            build_tray_icon(
                tunnel_up=self._tunnel_up,
                busy=self._busy,
                stopping=self._stopping,
            )
        )
        header = tray_entries(
            tunnel_up=self._tunnel_up,
            busy=self._busy,
            stopping=self._stopping,
        )[0][0]
        self.setToolTip(t(header, self._language()))

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._on_open()

    def _fill_menu(self) -> None:
        menu = self._menu
        menu.clear()
        lang = self._language()
        handlers = {
            _ACTION_OPEN: self._on_open,
            _ACTION_TOGGLE: self._on_toggle,
            _ACTION_QUIT: self._on_quit,
        }
        entries = tray_entries(
            tunnel_up=self._tunnel_up,
            busy=self._busy,
            stopping=self._stopping,
        )
        for key, action_id in entries:
            if not action_id:
                header = QAction(t(key, lang), menu)
                header.setData(key)
                header.setEnabled(False)
                menu.addAction(header)
                menu.addSeparator()
                continue
            if action_id in {_ACTION_TOGGLE, _ACTION_QUIT}:
                menu.addSeparator()
            action = QAction(t(key, lang), menu)
            action.setData(key)
            handler = handlers[action_id]
            action.triggered.connect(lambda _checked=False, call=handler: call())
            menu.addAction(action)
