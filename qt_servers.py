"""Servers tab: profile list, latency, add, select, delete, and the paste dialog."""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from urllib.parse import urlparse

from PySide6.QtCore import QEvent, QPropertyAnimation, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QHideEvent,
    QMouseEvent,
    QPainter,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from i18n import t as i18n_t
from latency import profile_latency_ms
from qt_motion import BASE_MS, client_area_animation_enabled, ease_out_curve
from qt_paste import PasteFilter, first_vless_line
from qt_tokens import TOKENS, floating_shadow, qss, ui_font
from store import get_language

_ROW_HEIGHT = 56
LATENCY_INTERVAL_MS = 45_000
UNDO_MS = 6_000


def t(key: str) -> str:
    return i18n_t(key, get_language())


def latency_role(ms: float | None) -> str | None:
    """Token role for a real sample. Unknown and failed probes stay unset."""
    if ms is None:
        return None
    value = float(ms)
    if value < 100.0:
        return "positive"
    if value < 250.0:
        return "cyan"
    return "warning"


def _endpoint(body: object) -> tuple[str, int] | None:
    if not isinstance(body, str):
        return None
    text = body.strip()
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme.lower() != "vless":
        return None
    host = parsed.hostname
    port = parsed.port
    if not host or not port:
        return None
    return host, int(port)


def _protocol_kind(item: Mapping[str, object]) -> str:
    """vless, hys2, or empty when the body has no known scheme."""
    body = item.get("body")
    if not isinstance(body, str):
        return ""
    scheme = urlparse(body.strip()).scheme.lower()
    if scheme == "vless":
        return "vless"
    if scheme in {"hysteria2", "hy2"}:
        return "hys2"
    return ""


def _click_is_button(root: QWidget, local_pos) -> bool:
    node = root.childAt(local_pos)
    while node is not None and node is not root:
        if isinstance(node, QPushButton):
            return True
        node = node.parentWidget()
    return False


def _connected_id(controller: object) -> str:
    """Active profile id while a session is held. Empty when nothing is connected."""
    if getattr(controller, "process", None) is None:
        return ""
    settings = getattr(controller, "settings", None)
    if not isinstance(settings, dict):
        return ""
    return str(settings.get("active_id") or "")


def _sheet() -> str:
    ground = TOKENS["ground"]
    return qss() + f"""
QListWidget#profileList {{
    background-color: {ground};
    border: none;
}}
QListWidget#profileList::item {{
    background-color: transparent;
}}
QListWidget#profileList::item:selected {{
    background-color: transparent;
}}
"""


def _quiet_button_qss() -> str:
    return (
        "QPushButton {"
        "background-color: transparent;"
        f"color: {TOKENS['muted']};"
        f"border: 1px solid {TOKENS['border']};"
        "border-radius: 10px;"
        "padding: 6px 12px;"
        "}"
        "QPushButton:focus {"
        f"border: 1px solid {TOKENS['focus']};"
        "}"
        "QPushButton:pressed {"
        f"background-color: {TOKENS['active']};"
        "}"
    )


class LatencyDot(QWidget):
    """8px sample mark. Hidden until a number exists."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("latencyDot")
        self.setFixedSize(8, 8)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("background: transparent; border: none;")
        self._color = QColor(TOKENS["positive"])
        self.hide()

    def set_role(self, role: str | None) -> None:
        if role is None:
            self.hide()
            return
        self._color = QColor(TOKENS[role])
        self.show()
        self.update()

    def paintEvent(self, _event: QEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(1, 1, 6, 6)


class ProfileRow(QWidget):
    """One profile: name selects, the trailing button deletes."""

    def __init__(
        self,
        pid: str,
        name: str,
        on_select,
        on_delete,
        on_confirm,
        on_keep,
        parent: QWidget | None = None,
        *,
        protocol: str = "",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("profileRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAccessibleName(name)
        self.setProperty("profileId", pid)
        self.setMinimumHeight(_ROW_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pid = pid
        self._on_select = on_select
        self._ms: float | None = None
        self._protocol = str(protocol or "")

        self._name = QLabel(name, self)
        self._name.setObjectName("profileName")
        self._name.setAccessibleName(name)
        self._name.setTextFormat(Qt.TextFormat.PlainText)
        self._name.setCursor(Qt.CursorShape.PointingHandCursor)
        self._name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._name.installEventFilter(self)

        self._proto_mark = QLabel(self)
        self._proto_mark.setObjectName("profileProtocol")
        self._proto_mark.setTextFormat(Qt.TextFormat.PlainText)
        self._proto_mark.setFont(ui_font(12))
        self._proto_mark.setCursor(Qt.CursorShape.PointingHandCursor)
        self._proto_mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._dot = LatencyDot(self)
        self._dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._latency = QLabel("", self)
        self._latency.setObjectName("profileLatency")
        self._latency.setTextFormat(Qt.TextFormat.PlainText)
        self._latency.setFont(ui_font(12, tabular=True))
        self._latency.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._latency.hide()

        self._question = QLabel(self)
        self._question.setObjectName("deleteConnected")
        self._question.setAccessibleName("delete_connected")
        self._question.setTextFormat(Qt.TextFormat.PlainText)
        self._question.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._question.hide()

        self._delete = self._make_button("delete_config", pid, on_delete)
        self._confirm = self._make_button("confirm_delete", pid, on_confirm)
        self._confirm.hide()
        self._keep = self._make_button("keep_server", pid, on_keep)
        self._keep.hide()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        layout.addWidget(self._name, 1)
        layout.addWidget(self._proto_mark, 0)
        layout.addWidget(self._dot, 0)
        layout.addWidget(self._latency, 0)
        layout.addWidget(self._question, 0)
        layout.addWidget(self._delete, 0)
        layout.addWidget(self._confirm, 0)
        layout.addWidget(self._keep, 0)
        self.set_active(False)
        self.retranslate()

    def _make_button(self, accessible: str, pid: str, callback) -> QPushButton:
        button = QPushButton(self)
        button.setAccessibleName(accessible)
        button.setProperty("profileId", pid)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAutoDefault(False)
        button.setDefault(False)
        button.clicked.connect(lambda _checked=False, profile_id=pid: callback(profile_id))
        return button

    def retranslate(self) -> None:
        self._delete.setText(t("delete_config"))
        self._confirm.setText(t("delete_config"))
        self._keep.setText(t("keep_server"))
        self._question.setText(t("delete_connected"))
        if self._protocol == "hys2":
            self._proto_mark.setText(t("protocol_hys2"))
            self._proto_mark.setAccessibleName("protocol_hys2")
            self._proto_mark.show()
        elif self._protocol == "vless":
            self._proto_mark.setText(t("protocol_vless"))
            self._proto_mark.setAccessibleName("protocol_vless")
            self._proto_mark.show()
        else:
            self._proto_mark.clear()
            self._proto_mark.setAccessibleName("")
            self._proto_mark.hide()
        self.set_latency(self._ms)

    def set_active(self, active: bool) -> None:
        self.setProperty("active", bool(active))
        background = TOKENS["cyan_tint"] if active else TOKENS["raised"]
        edge = TOKENS["cyan"] if active else TOKENS["raised"]
        self.setStyleSheet(
            f"background-color: {background}; border: none; border-left: 3px solid {edge}; border-radius: 12px;"
        )
        self._name.setStyleSheet(
            f"background-color: transparent; color: {TOKENS['text']}; border: none;"
        )
        proto_color = TOKENS["cyan"] if active else TOKENS["muted"]
        self._proto_mark.setStyleSheet(
            f"background-color: transparent; color: {proto_color}; border: none;"
        )
        self._latency.setStyleSheet(
            f"background-color: transparent; color: {TOKENS['text']}; border: none;"
        )
        self._question.setStyleSheet(
            f"background-color: transparent; color: {TOKENS['muted']}; border: none;"
        )
        quiet = _quiet_button_qss()
        self._delete.setStyleSheet(quiet)
        self._confirm.setStyleSheet(quiet)
        self._keep.setStyleSheet(quiet)
        self._dot.setStyleSheet("background: transparent; border: none;")

    def set_latency(self, ms: float | None) -> None:
        self._ms = None if ms is None else float(ms)
        if self._ms is None:
            self._latency.clear()
            self._latency.setAccessibleName("")
            self._latency.hide()
            self._dot.set_role(None)
            return
        shown = max(0, int(round(self._ms)))
        self._latency.setText(t("latency_ms").format(n=shown))
        self._latency.setAccessibleName("latency_ms")
        self._latency.show()
        self._dot.set_role(latency_role(self._ms))

    def set_confirming(self, confirming: bool) -> None:
        self.setProperty("confirming", bool(confirming))
        self._question.setVisible(bool(confirming))
        self._confirm.setVisible(bool(confirming))
        self._keep.setVisible(bool(confirming))
        self._delete.setVisible(not confirming)

    def eventFilter(self, watched: QWidget, event: QEvent) -> bool:
        if watched is self._name and event.type() == QEvent.Type.MouseButtonPress:
            if isinstance(event, QMouseEvent) and event.button() == Qt.MouseButton.LeftButton:
                self._on_select(self._pid)
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not _click_is_button(self, event.pos()):
            self._on_select(self._pid)
            event.accept()
            return
        super().mousePressEvent(event)


class AddLinkDialog(QDialog):
    """Modal paste box. Accept returns the first vless line and nothing else."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("addLinkDialog")
        self.setAccessibleName("add_server")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
        self.setModal(True)
        self.setMinimumWidth(420)
        self._accepted: str | None = None
        self._paste = PasteFilter(self)

        self._hint = QLabel(self)
        self._hint.setObjectName("pasteHint")
        self._hint.setAccessibleName("paste_link")
        self._hint.setWordWrap(True)
        self._hint.setProperty("role", "muted")

        self.linkEdit = QTextEdit(self)
        self.linkEdit.setObjectName("linkEdit")
        self.linkEdit.setAccessibleName("paste_link")
        self.linkEdit.setMinimumHeight(120)
        self.linkEdit.setAcceptRichText(False)

        self._cancel = QPushButton(self)
        self._cancel.setObjectName("cancel")
        self._cancel.setAccessibleName("cancel")
        self._cancel.setAutoDefault(False)
        self._cancel.setDefault(False)
        self._cancel.clicked.connect(self.reject_link)

        self._add = QPushButton(self)
        self._add.setObjectName("add")
        self._add.setAccessibleName("add")
        self._add.setAutoDefault(False)
        self._add.setDefault(False)
        self._add.clicked.connect(self.accept_link)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        buttons.addWidget(self._cancel)
        buttons.addWidget(self._add)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(self._hint)
        layout.addWidget(self.linkEdit, 1)
        layout.addLayout(buttons)
        self.setStyleSheet(_sheet())
        self.retranslate()

    def retranslate(self) -> None:
        self.setWindowTitle(t("add_server"))
        self._hint.setText(t("paste_link"))
        self._cancel.setText(t("cancel"))
        self._add.setText(t("add"))

    def accept_link(self, _checked: bool = False) -> str:
        """Same helper the Add button uses. Does not run a nested modal loop."""
        text = first_vless_line(self.linkEdit.toPlainText())
        self._accepted = text
        self.accept()
        return text

    def reject_link(self, _checked: bool = False) -> None:
        self._accepted = None
        self.reject()

    def accepted_value(self) -> str | None:
        return self._accepted


class ServersPage(QWidget):
    """Profile list for the Servers tab. The controller owns link errors."""

    _latency_ready = Signal(int, object)

    def __init__(self, controller: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self.setObjectName("serversPage")
        self.setAccessibleName("nav_servers")
        self._profiles: list[dict[str, object]] = []
        self._active_id = ""
        self._latency: dict[str, float | None] = {}
        self._latency_gen = 0
        self._pending_id: str | None = None
        self._confirming: str | None = None
        self._toast_hiding = False

        self._title = QLabel(self)
        self._title.setObjectName("serversTitle")
        self._title.setAccessibleName("configs")

        self.addProfile = QPushButton("+", self)
        self.addProfile.setObjectName("addProfile")
        self.addProfile.setAccessibleName("add")
        self.addProfile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.addProfile.setMinimumSize(44, 44)
        self.addProfile.setAutoDefault(False)
        self.addProfile.clicked.connect(self._on_add)

        self.emptyLabel = QLabel(self)
        self.emptyLabel.setObjectName("emptyProfiles")
        self.emptyLabel.setAccessibleName("empty_profiles")
        self.emptyLabel.setWordWrap(True)
        self.emptyLabel.setProperty("role", "muted")

        self.pasteClipboard = QPushButton(self)
        self.pasteClipboard.setObjectName("pasteClipboard")
        self.pasteClipboard.setAccessibleName("paste_clipboard")
        self.pasteClipboard.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pasteClipboard.setAutoDefault(False)
        self.pasteClipboard.setDefault(False)
        self.pasteClipboard.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pasteClipboard.setMinimumHeight(40)
        self.pasteClipboard.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.pasteClipboard.setFont(ui_font(14))
        self.pasteClipboard.clicked.connect(self.paste_from_clipboard)
        self.pasteClipboard.setStyleSheet(
            "QPushButton {"
            f"background-color: {TOKENS['surface']};"
            f"color: {TOKENS['cyan']};"
            f"border: 1px solid {TOKENS['border']};"
            "border-radius: 10px;"
            "padding: 8px 16px;"
            "min-height: 40px;"
            "}"
            "QPushButton:focus {"
            f"border: 1px solid {TOKENS['focus']};"
            "}"
            "QPushButton:pressed {"
            f"background-color: {TOKENS['active']};"
            "}"
        )

        self.profileList = QListWidget(self)
        self.profileList.setObjectName("profileList")
        self.profileList.setAccessibleName("configs")
        self.profileList.setAlternatingRowColors(False)
        self.profileList.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.profileList.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.profileList.setSpacing(8)

        self.latencyTimer = QTimer(self)
        self.latencyTimer.setInterval(LATENCY_INTERVAL_MS)
        self.latencyTimer.timeout.connect(self._probe_latency)

        self.undoTimer = QTimer(self)
        self.undoTimer.setInterval(UNDO_MS)
        self.undoTimer.setSingleShot(True)
        self.undoTimer.timeout.connect(self._commit_delete)

        self._build_toast()
        self._latency_ready.connect(self._apply_latency)

        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(self._title, 1)
        header.addWidget(self.addProfile, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addLayout(header)
        layout.addWidget(self.emptyLabel)
        layout.addWidget(self.pasteClipboard)
        layout.addWidget(self.profileList, 1)
        self.setStyleSheet(_sheet())
        self.addProfile.setStyleSheet(
            "QPushButton {"
            f"background-color: {TOKENS['surface']};"
            f"color: {TOKENS['text']};"
            f"border: 1px solid {TOKENS['border']};"
            "border-radius: 10px;"
            "min-width: 44px;"
            "min-height: 44px;"
            "}"
            "QPushButton:focus {"
            f"border: 1px solid {TOKENS['focus']};"
            "}"
            "QPushButton:pressed {"
            f"background-color: {TOKENS['active']};"
            "}"
        )
        self._title.setStyleSheet(
            f"color: {TOKENS['text']}; background-color: transparent; border: none; font-size: 16px; font-weight: 600;"
        )
        self.emptyLabel.setStyleSheet(
            f"color: {TOKENS['muted']}; background-color: transparent; border: none;"
        )
        self.retranslate()

    def _build_toast(self) -> None:
        self.undoToast = QWidget(self)
        self.undoToast.setObjectName("undoToast")
        self.undoToast.hide()
        outer = QVBoxLayout(self.undoToast)
        outer.setContentsMargins(16, 8, 16, 20)
        outer.setSpacing(0)

        self.undoCard = QWidget(self.undoToast)
        self.undoCard.setObjectName("undoCard")
        self.undoCard.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.undoCard.setStyleSheet(
            f"background-color: {TOKENS['surface']}; border: none; border-radius: 12px;"
        )
        floating_shadow(self.undoCard)
        card = QHBoxLayout(self.undoCard)
        card.setContentsMargins(14, 10, 10, 10)
        card.setSpacing(12)

        self._undo_label = QLabel(self.undoCard)
        self._undo_label.setObjectName("undoLabel")
        self._undo_label.setAccessibleName("undo_deleted")
        self._undo_label.setTextFormat(Qt.TextFormat.PlainText)
        self._undo_label.setStyleSheet(
            f"background: transparent; color: {TOKENS['text']}; border: none;"
        )

        self._undo_button = QPushButton(self.undoCard)
        self._undo_button.setObjectName("undoButton")
        self._undo_button.setAccessibleName("undo")
        self._undo_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._undo_button.setAutoDefault(False)
        self._undo_button.setDefault(False)
        self._undo_button.setMinimumHeight(36)
        self._undo_button.setStyleSheet(
            "QPushButton {"
            "background-color: transparent;"
            f"color: {TOKENS['cyan']};"
            "border: none;"
            "border-radius: 10px;"
            "padding: 6px 12px;"
            "}"
            "QPushButton:focus {"
            f"border: 1px solid {TOKENS['focus']};"
            "}"
            "QPushButton:pressed {"
            f"background-color: {TOKENS['active']};"
            "}"
        )
        self._undo_button.clicked.connect(self._undo_delete)
        card.addWidget(self._undo_label, 1)
        card.addWidget(self._undo_button, 0)
        outer.addWidget(self.undoCard)

        self._toast_opacity = QGraphicsOpacityEffect(self.undoToast)
        self._toast_opacity.setOpacity(0.0)
        self.undoToast.setGraphicsEffect(self._toast_opacity)
        self.toastFade = QPropertyAnimation(self._toast_opacity, b"opacity", self)
        self.toastFade.setDuration(BASE_MS)
        self.toastFade.setEasingCurve(ease_out_curve())
        self.toastFade.finished.connect(self._on_toast_fade)
        self.undoToast.setStyleSheet("background: transparent; border: none;")

    def retranslate(self) -> None:
        self._title.setText(t("configs"))
        self.emptyLabel.setText(t("empty_profiles"))
        self.pasteClipboard.setText(t("paste_clipboard"))
        self.pasteClipboard.setAccessibleName("paste_clipboard")
        self.addProfile.setText("+")
        self.addProfile.setAccessibleName("add")
        self.profileList.setAccessibleName("configs")
        self._undo_label.setText(t("undo_deleted"))
        self._undo_button.setText(t("undo"))
        for row in self.profileList.findChildren(ProfileRow):
            row.retranslate()
        self._sync_empty_action()

    def current_name(self, profiles: Sequence[Mapping[str, object]], active_id: str) -> str:
        wanted = str(active_id or "")
        for item in profiles:
            if str(item.get("id") or "") != wanted:
                continue
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
            return t("default_name")
        return t("no_config")

    def active_server_name(self) -> str:
        """Selected profile label. Empty when nothing is selected."""
        wanted = str(self._active_id or "")
        if not wanted:
            return ""
        for item in self._profiles:
            if str(item.get("id") or "") != wanted:
                continue
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
            return t("default_name")
        return ""

    def render_profiles(self, profiles: Sequence[Mapping[str, object]] | None, active_id: str) -> None:
        stored = [dict(item) for item in list(profiles or [])]
        incoming = {str(item.get("id") or "") for item in stored}
        self._profiles = stored
        self._active_id = str(active_id or "")
        if self._pending_id and self._pending_id not in incoming:
            self._pending_id = None
            self.undoTimer.stop()
            self._dismiss_toast()
        if self._confirming and self._confirming not in incoming:
            self._confirming = None
        self._clear_rows()
        visible = [
            item
            for item in stored
            if str(item.get("id") or "") != self._pending_id
        ]
        self.emptyLabel.setVisible(not visible)
        chosen: QListWidgetItem | None = None
        for item in visible:
            pid = str(item.get("id") or "")
            name = item.get("name")
            label = name.strip() if isinstance(name, str) and name.strip() else t("default_name")
            row = ProfileRow(
                pid,
                label,
                self._on_select,
                self._on_delete,
                self._on_confirm,
                self._on_keep,
                self.profileList,
                protocol=_protocol_kind(item),
            )
            active = pid == self._active_id and pid != ""
            row.set_active(active)
            if pid in self._latency:
                row.set_latency(self._latency[pid])
            row.set_confirming(pid == self._confirming)
            entry = QListWidgetItem()
            entry.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            entry.setData(Qt.ItemDataRole.UserRole, pid)
            entry.setSizeHint(QSize(0, _ROW_HEIGHT))
            self.profileList.addItem(entry)
            self.profileList.setItemWidget(entry, row)
            if active:
                chosen = entry
        self.profileList.setCurrentItem(chosen)
        self._fit_rows()
        self._sync_empty_action()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._fit_rows()
        self._place_toast()
        if self.latencyTimer.isActive():
            return
        self.latencyTimer.start()
        QTimer.singleShot(0, self._probe_latency)

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self.latencyTimer.stop()
        self._latency_gen += 1

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_rows()
        self._place_toast()

    def _fit_rows(self) -> None:
        width = self.profileList.viewport().width()
        if width <= 0:
            return
        for index in range(self.profileList.count()):
            item = self.profileList.item(index)
            if item is None:
                continue
            item.setSizeHint(QSize(width, _ROW_HEIGHT))
            widget = self.profileList.itemWidget(item)
            if widget is not None:
                widget.setFixedWidth(width)

    def _place_toast(self) -> None:
        toast = self.undoToast
        hint = toast.sizeHint()
        width = max(hint.width(), 260)
        height = hint.height()
        toast.resize(width, height)
        x = max(8, (self.width() - width) // 2)
        y = max(8, self.height() - height - 8)
        toast.move(x, y)
        if toast.isVisible():
            toast.raise_()

    def ask_link(self) -> str | None:
        dialog = AddLinkDialog(self)
        code = dialog.exec()
        text = dialog.accepted_value()
        dialog.deleteLater()
        if code != QDialog.DialogCode.Accepted:
            return None
        return text

    def _clear_rows(self) -> None:
        list_widget = self.profileList
        for index in range(list_widget.count()):
            item = list_widget.item(index)
            if item is None:
                continue
            widget = list_widget.itemWidget(item)
            if widget is not None:
                list_widget.removeItemWidget(item)
                widget.setParent(None)
                widget.deleteLater()
        list_widget.clear()

    def _row(self, pid: str) -> ProfileRow | None:
        for row in self.profileList.findChildren(ProfileRow):
            if row.property("profileId") == pid:
                return row
        return None

    def _is_connected_row(self, pid: str) -> bool:
        return bool(pid) and pid == _connected_id(self._controller)

    def _sync_empty_action(self) -> None:
        self.pasteClipboard.setVisible(not self._profiles)

    def paste_from_clipboard(self, _checked: bool = False) -> None:
        """First vless line from the clipboard, through the same add path."""
        clip = QGuiApplication.clipboard()
        raw = clip.text() if clip is not None else ""
        line = first_vless_line(raw if isinstance(raw, str) else "")
        self._controller.import_raw_link(line)

    def _on_add(self, _checked: bool = False) -> None:
        self._controller.import_link()

    def _on_select(self, pid: str) -> None:
        pid = str(pid or "")
        if not pid:
            return
        self._controller.select_profile(pid)

    def _on_delete(self, pid: str) -> None:
        if self._is_connected_row(pid):
            self._confirming = pid
            self.render_profiles(self._profiles, self._active_id)
            return
        self._begin_undo(pid)

    def _on_confirm(self, pid: str) -> None:
        if self._confirming != pid:
            return
        self._confirming = None
        self._begin_undo(pid)

    def _on_keep(self, _pid: str) -> None:
        self._confirming = None
        self.render_profiles(self._profiles, self._active_id)

    def _begin_undo(self, pid: str) -> None:
        if self._pending_id and self._pending_id != pid:
            self._commit_delete()
        self._confirming = None
        self._pending_id = pid
        self.render_profiles(self._profiles, self._active_id)
        self._present_toast()
        self.undoTimer.start()

    def _undo_delete(self, _checked: bool = False) -> None:
        if not self._pending_id:
            return
        self.undoTimer.stop()
        self._pending_id = None
        self._dismiss_toast()
        self.render_profiles(self._profiles, self._active_id)

    def _commit_delete(self) -> None:
        self.undoTimer.stop()
        pid = self._pending_id
        self._pending_id = None
        self._undo_button.setEnabled(False)
        self._dismiss_toast()
        if not pid:
            return
        self._controller.delete_profile(pid)
        if self._still_listed(pid) and not self._is_connected_row(pid):
            self.render_profiles(self._profiles, self._active_id)

    def _still_listed(self, pid: str) -> bool:
        settings = getattr(self._controller, "settings", None)
        if not isinstance(settings, dict):
            return False
        profiles = settings.get("profiles")
        if not isinstance(profiles, list):
            return False
        return any(
            isinstance(item, dict) and str(item.get("id") or "") == pid
            for item in profiles
        )

    def _present_toast(self) -> None:
        self._toast_hiding = False
        self._undo_button.setEnabled(True)
        self._undo_label.setText(t("undo_deleted"))
        self._undo_button.setText(t("undo"))
        self.undoToast.setVisible(True)
        self.undoToast.raise_()
        self._place_toast()
        self.toastFade.stop()
        if not client_area_animation_enabled():
            self._toast_opacity.setOpacity(1.0)
            return
        self._toast_opacity.setOpacity(0.0)
        self.toastFade.setStartValue(0.0)
        self.toastFade.setEndValue(1.0)
        self.toastFade.start()

    def _dismiss_toast(self) -> None:
        if not self.undoToast.isVisible():
            return
        self.toastFade.stop()
        if not client_area_animation_enabled():
            self._toast_opacity.setOpacity(0.0)
            self.undoToast.hide()
            return
        self._toast_hiding = True
        self.toastFade.setStartValue(float(self._toast_opacity.opacity()))
        self.toastFade.setEndValue(0.0)
        self.toastFade.start()

    def _on_toast_fade(self) -> None:
        if not self._toast_hiding:
            return
        self._toast_hiding = False
        self.undoToast.hide()

    def _probe_latency(self) -> None:
        if not self.isVisible():
            return
        jobs: list[tuple[str, str, int, str]] = []
        for item in self._profiles:
            pid = str(item.get("id") or "")
            if not pid or pid == self._pending_id:
                continue
            endpoint = _endpoint(item.get("body"))
            if endpoint is None:
                continue
            host, port = endpoint
            jobs.append((pid, host, port, _protocol_kind(item)))
        self._latency_gen += 1
        generation = self._latency_gen
        if not jobs:
            return

        def work() -> None:
            measured = [
                (pid, profile_latency_ms(host, port, kind))
                for pid, host, port, kind in jobs
            ]
            self._latency_ready.emit(generation, measured)

        threading.Thread(target=work, daemon=True).start()

    def _apply_latency(self, generation: int, measured: object) -> None:
        if generation != self._latency_gen or not self.isVisible():
            return
        if not isinstance(measured, list):
            return
        for item in measured:
            if not isinstance(item, tuple) or len(item) != 2:
                continue
            pid, ms = item
            if not isinstance(pid, str):
                continue
            value = None if ms is None else float(ms)
            self._latency[pid] = value
            row = self._row(pid)
            if row is not None:
                row.set_latency(value)
