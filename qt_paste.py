"""Paste by Windows virtual key, and the first vless line of a blob.

Ctrl+V on the Russian layout still reports virtual key 0x56. The letter that
layout produces is ignored. The clipboard text is not logged.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QGuiApplication, QKeyEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QMenu, QTextEdit

from i18n import t as i18n_t
from store import get_language

_VK_V = 0x56
_VK_INSERT = 0x2D
_VK_APPS = 0x5D


def t(key: str) -> str:
    return i18n_t(key, get_language())


def paste_action(vk: int, *, control: bool, shift: bool) -> str | None:
    code = int(vk)
    if code == _VK_V and control:
        return "paste"
    if code == _VK_INSERT and shift:
        return "paste"
    if code == _VK_APPS:
        return "menu"
    return None


def first_vless_line(raw: str) -> str:
    for line in raw.splitlines():
        text = line.strip().strip('"').strip("'")
        folded = text.lower()
        if folded.startswith(("vless://", "hysteria2://", "hy2://")):
            return text
    return raw.strip()


class PasteFilter(QObject):
    """Application-wide key and context-menu filter for line and text editors."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._menu: QMenu | None = None
        self._menu_editor: QLineEdit | QTextEdit | None = None
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ContextMenu and isinstance(event, QContextMenuEvent):
            editor = self._editor(watched)
            if editor is None:
                return False
            return self._open_menu(editor, self._menu_pos(editor, event))
        if event.type() != QEvent.Type.KeyPress or not isinstance(event, QKeyEvent):
            return False
        action = paste_action(
            int(event.nativeVirtualKey()),
            control=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier),
            shift=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier),
        )
        if action is None:
            return False
        editor = self._editor(watched)
        if editor is None:
            return False
        if action == "paste":
            self._paste_into(editor)
            return True
        if action == "menu":
            return self._open_menu(editor, self._caret_global(editor))
        return False

    def _editor(self, obj: QObject | None) -> QLineEdit | QTextEdit | None:
        current = obj
        while current is not None:
            if isinstance(current, (QLineEdit, QTextEdit)):
                return current
            parent = current.parent()
            current = parent if isinstance(parent, QObject) else None
        return None

    def _paste_into(self, editor: QLineEdit | QTextEdit) -> None:
        text = QGuiApplication.clipboard().text()
        if not text:
            return
        if isinstance(editor, QLineEdit):
            editor.insert(text)
            return
        editor.insertPlainText(text)

    def _caret_global(self, editor: QLineEdit | QTextEdit) -> QPoint:
        rect = editor.cursorRect()
        if rect.isValid():
            return editor.mapToGlobal(rect.bottomLeft())
        return editor.mapToGlobal(QPoint(8, max(8, editor.height() // 2)))

    def _menu_pos(self, editor: QLineEdit | QTextEdit, event: QContextMenuEvent) -> QPoint:
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            return self._caret_global(editor)
        return event.globalPos()

    def _open_menu(self, editor: QLineEdit | QTextEdit, global_pos: QPoint) -> bool:
        if QApplication.activePopupWidget() is not None:
            return True
        editor.setFocus(Qt.FocusReason.PopupFocusReason)
        menu = QMenu(editor)
        action = menu.addAction(t("paste"))
        self._menu = menu
        self._menu_editor = editor
        action.triggered.connect(self._paste_from_menu)
        menu.popup(global_pos)
        return True

    def _paste_from_menu(self, *_args: object) -> None:
        editor = self._menu_editor
        if isinstance(editor, (QLineEdit, QTextEdit)):
            self._paste_into(editor)
