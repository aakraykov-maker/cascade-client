"""Qt widgets for the Cascade client window."""

from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from i18n import t
from store import get_language
from theme_tokens import CYAN, ELECTRIC, OBSIDIAN_RAISED, POWER_SIZE_PX, TEXT


class PowerButton(QPushButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("power_button")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(POWER_SIZE_PX, POWER_SIZE_PX)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._glow = 0.35
        self._mode = "off"
        self._anim = QPropertyAnimation(self, b"glow", self)
        self._anim.setDuration(900)
        self._anim.setStartValue(0.28)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._anim.setLoopCount(-1)

    def get_glow(self) -> float:
        return self._glow

    def set_glow(self, value: float) -> None:
        self._glow = float(value)
        self.update()

    glow = Property(float, get_glow, set_glow)

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        if mode == "connecting":
            if self._anim.state() != QPropertyAnimation.State.Running:
                self._anim.start()
        else:
            self._anim.stop()
            self._glow = 1.0 if mode == "on" else 0.35
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(8, 8, -8, -8)
        ring = QColor(CYAN)
        if self._mode == "on":
            ring = QColor(CYAN)
        elif self._mode == "connecting":
            ring = QColor(ELECTRIC)
        else:
            ring = QColor(CYAN)
        ring.setAlpha(int(80 + 175 * self._glow))
        painter.setPen(QPen(ring, 6))
        painter.setBrush(QColor(OBSIDIAN_RAISED))
        painter.drawEllipse(rect)
        painter.setPen(QPen(QColor(TEXT), 2))
        cx, cy = rect.center().x(), rect.center().y()
        painter.drawLine(cx, cy - 22, cx, cy + 6)
        painter.drawArc(rect.adjusted(28, 28, -28, -28), 50 * 16, 260 * 16)
        painter.end()


class PasteLine(QLineEdit):
    pasted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("paste_line")
        self.setPlaceholderText(t("paste_link", get_language()))
        paste_act = self.addAction(t("paste", get_language()))
        paste_act.triggered.connect(self.paste_now)
        self._shortcut_paste = QShortcut(QKeySequence.StandardKey.Paste, self)
        self._shortcut_paste.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._shortcut_paste.activated.connect(self.paste_now)
        self._shortcut_shift = QShortcut(QKeySequence("Shift+Ins"), self)
        self._shortcut_shift.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._shortcut_shift.activated.connect(self.paste_now)
        self._shortcut_ctrl_v = QShortcut(QKeySequence("Ctrl+V"), self)
        self._shortcut_ctrl_v.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._shortcut_ctrl_v.activated.connect(self.paste_now)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def paste_now(self) -> None:
        self.paste()
        self.pasted.emit(self.text())

    def _menu(self, pos) -> None:
        menu = QMenu(self)
        act = menu.addAction(t("paste", get_language()))
        chosen = menu.exec(self.mapToGlobal(pos))
        if chosen is act:
            self.paste_now()


class ErrorRow(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("error_row")
        self._detail = ""
        layout = QHBoxLayout(self)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.more = QPushButton(t("more_details", get_language()))
        self.more.setObjectName("more_details")
        self.more.clicked.connect(self.copy_detail)
        layout.addWidget(self.message, 1)
        layout.addWidget(self.more)
        self.hide()

    def show_error(self, short: str, detail: str) -> None:
        self._detail = detail
        self.message.setText(short)
        self.show()

    def clear(self) -> None:
        self._detail = ""
        self.message.clear()
        self.hide()

    def copy_detail(self) -> None:
        QApplication.clipboard().setText(self._detail)


class UpdateBanner(QFrame):
    accepted = Signal()
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("banner")
        layout = QHBoxLayout(self)
        self.label = QLabel(t("update_body", get_language()))
        self.label.setWordWrap(True)
        self.yes = QPushButton(t("update_now", get_language()))
        self.later = QPushButton(t("update_later", get_language()))
        self.yes.clicked.connect(self.accepted.emit)
        self.later.clicked.connect(self._later)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.yes)
        layout.addWidget(self.later)
        self.hide()

    def show_offer(self) -> None:
        self.label.setText(t("update_body", get_language()))
        self.yes.show()
        self.later.show()
        self.show()

    def show_installing(self) -> None:
        self.label.setText(t("update_installing", get_language()))
        self.yes.hide()
        self.later.hide()
        self.show()

    def _later(self) -> None:
        self.hide()
        self.dismissed.emit()


class UndoBar(QFrame):
    undone = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        self.label = QLabel("")
        btn = QPushButton(t("undo", get_language()))
        btn.setObjectName("undo_btn")
        btn.clicked.connect(self.undone.emit)
        layout.addWidget(self.label, 1)
        layout.addWidget(btn)
        self.hide()


class NavColumn(QWidget):
    changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(168)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 16, 8, 16)
        self.buttons: list[QPushButton] = []
        keys = ("nav_home", "nav_servers", "nav_direct", "nav_settings")
        for index, key in enumerate(keys):
            btn = QPushButton(t(key, get_language()))
            btn.setObjectName("nav_btn")
            btn.setProperty("selected", index == 0)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda checked=False, i=index: self.changed.emit(i))
            layout.addWidget(btn)
            self.buttons.append(btn)
        layout.addStretch(1)

    def set_index(self, index: int) -> None:
        for i, btn in enumerate(self.buttons):
            btn.setProperty("selected", i == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
