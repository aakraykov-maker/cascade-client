"""Tray icon and a state-dependent menu. Keys come from i18n; colors from TOKENS."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from i18n import DEFAULT_LANG, t
from qt_tokens import TOKENS, floating_shadow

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


def _dot_color(*, tunnel_up: bool, busy: bool, stopping: bool, problem: bool) -> QColor:
    """Off is faint, connecting is blue, on is cyan, a problem is negative."""
    if tunnel_up:
        name = "cyan"
    elif busy or stopping:
        name = "blue"
    elif problem:
        name = "negative"
    else:
        name = "faint"
    return QColor(TOKENS[name])


def _install_root() -> Path:
    """Same roots as the window icon: bundled tree, else the exe, else this folder."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass)
            if (bundled / "bin" / "sing-box.exe").is_file():
                return bundled
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _program_icon() -> QIcon | None:
    """The title-bar / exe icon. No drawn substitute."""
    path = _install_root() / "assets" / "cascade.ico"
    if not path.is_file():
        return None
    icon = QIcon(str(path))
    if icon.isNull():
        return None
    return icon


def _base_pixmap(icon: QIcon, size: int) -> QPixmap:
    """One native frame at this pixel size. 16 and 32 come from the ico itself."""
    frames = [edge.width() for edge in icon.availableSizes() if edge.width() == edge.height() and edge.width() > 0]
    if size in frames:
        pixmap = icon.pixmap(QSize(size, size), 1.0)
        pixmap.setDevicePixelRatio(1.0)
        if pixmap.width() == size and pixmap.height() == size:
            return pixmap
    larger = [edge for edge in frames if edge > size]
    source = min(larger) if larger else (max(frames) if frames else size)
    pixmap = icon.pixmap(QSize(source, source), 1.0)
    pixmap.setDevicePixelRatio(1.0)
    if pixmap.width() == size and pixmap.height() == size:
        return pixmap
    scaled = QPixmap(size, size)
    scaled.setDevicePixelRatio(1.0)
    scaled.fill(Qt.GlobalColor.transparent)
    painter = QPainter(scaled)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(0, 0, size, size, pixmap)
    finally:
        painter.end()
    return scaled


def _paint_mark(size: int, dot: QColor) -> QPixmap:
    """Program icon plus a state dot in the empty corner. Native pixels, no upscale."""
    pixmap = QPixmap(size, size)
    pixmap.setDevicePixelRatio(1.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        program = _program_icon()
        if program is not None:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            painter.drawPixmap(0, 0, _base_pixmap(program, size))
        unit = size / 16.0
        radius = max(3.0, 3.225 * unit)
        margin = 0.75 * unit
        center = size - margin - radius
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot)
        painter.drawEllipse(QPointF(center, center), radius, radius)
    finally:
        painter.end()
    return pixmap


def build_tray_icon(
    *,
    tunnel_up: bool,
    busy: bool,
    stopping: bool,
    problem: bool = False,
) -> QIcon:
    dot = _dot_color(
        tunnel_up=tunnel_up,
        busy=busy,
        stopping=stopping,
        problem=problem,
    )
    icon = QIcon()
    for size in (16, 20, 24, 32):
        icon.addPixmap(_paint_mark(size, dot))
    return icon


def _menu_qss() -> str:
    raised = TOKENS["raised"]
    text = TOKENS["text"]
    faint = TOKENS["faint"]
    border = TOKENS["border"]
    active = TOKENS["active"]
    rule = TOKENS["rule"]
    return f"""
QMenu {{
    background-color: {raised};
    color: {text};
    border: 1px solid {border};
    border-radius: 12px;
    font-family: "Segoe UI Variable", "Segoe UI";
    font-size: 14px;
    padding: 4px;
}}
QMenu::item {{
    padding: 8px 16px;
    border-radius: 8px;
    background-color: transparent;
    color: {text};
}}
QMenu::item:selected {{
    background-color: {active};
    color: {text};
}}
QMenu::item:disabled {{
    color: {faint};
    background-color: transparent;
}}
QMenu::separator {{
    height: 1px;
    background-color: {rule};
    margin: 4px 8px;
}}
"""


def tray_tooltip(
    *,
    tunnel_up: bool,
    busy: bool,
    stopping: bool,
    server_name: str,
    language: str,
) -> str:
    """State word, plus the active server only while the tunnel is up."""
    header = tray_entries(tunnel_up=tunnel_up, busy=busy, stopping=stopping)[0][0]
    state = t(header, language)
    name = str(server_name or "").strip()
    if tunnel_up and name:
        return f"{state} · {name}"
    return state


def _default_language() -> str:
    return DEFAULT_LANG


class TrayIcon(QSystemTrayIcon):
    """Program icon plus a state dot. The menu is rewritten whenever the state changes."""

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
        self._problem = False
        self._server_name = ""
        self._menu = QMenu()
        self._menu.setStyleSheet(_menu_qss())
        floating_shadow(self._menu)
        self._menu.aboutToShow.connect(self._fill_menu)
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)
        self.set_state(tunnel_up=False, busy=False, stopping=False)

    def set_state(
        self,
        *,
        tunnel_up: bool,
        busy: bool,
        stopping: bool,
        problem: bool = False,
        server_name: str | None = None,
    ) -> None:
        self._tunnel_up = bool(tunnel_up)
        self._busy = bool(busy)
        self._stopping = bool(stopping)
        self._problem = bool(problem)
        if server_name is not None:
            self._server_name = str(server_name).strip()
        self.setIcon(
            build_tray_icon(
                tunnel_up=self._tunnel_up,
                busy=self._busy,
                stopping=self._stopping,
                problem=self._problem,
            )
        )
        self.setToolTip(
            tray_tooltip(
                tunnel_up=self._tunnel_up,
                busy=self._busy,
                stopping=self._stopping,
                server_name=self._server_name,
                language=self._language(),
            )
        )
        self._fill_menu()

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
