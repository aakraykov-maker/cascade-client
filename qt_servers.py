"""Servers tab: profile list, add, select, delete, and the paste dialog."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from i18n import t as i18n_t
from qt_paste import PasteFilter, first_vless_line
from qt_tokens import TOKENS, qss
from store import get_language

_ROW_HEIGHT = 56


def t(key: str) -> str:
    return i18n_t(key, get_language())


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


class ProfileRow(QWidget):
    """One profile: name selects, the trailing button deletes."""

    def __init__(self, pid: str, name: str, on_select, on_delete, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("profileRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAccessibleName(name)
        self.setProperty("profileId", pid)
        self.setMinimumHeight(_ROW_HEIGHT)
        self._pid = pid
        self._on_select = on_select

        self._name = QLabel(name, self)
        self._name.setObjectName("profileName")
        self._name.setAccessibleName(name)
        self._name.setTextFormat(Qt.TextFormat.PlainText)
        self._name.installEventFilter(self)

        self._delete = QPushButton(t("delete_config"), self)
        self._delete.setObjectName("deleteProfile")
        self._delete.setAccessibleName("delete_config")
        self._delete.setProperty("profileId", pid)
        self._delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self._delete.setAutoDefault(False)
        self._delete.setDefault(False)
        self._delete.clicked.connect(lambda _checked=False, profile_id=pid: on_delete(profile_id))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        layout.addWidget(self._name, 1)
        layout.addWidget(self._delete, 0)
        self.set_active(False)

    def set_active(self, active: bool) -> None:
        self.setProperty("active", bool(active))
        background = TOKENS["active"] if active else TOKENS["raised"]
        self.setStyleSheet(
            f"background-color: {background}; border: none; border-radius: 12px;"
        )
        self._name.setStyleSheet(
            f"background-color: transparent; color: {TOKENS['text']}; border: none;"
        )
        self._delete.setStyleSheet(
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
        )

    def eventFilter(self, watched: QWidget, event: QEvent) -> bool:
        if watched is self._name and event.type() == QEvent.Type.MouseButtonPress:
            if isinstance(event, QMouseEvent) and event.button() == Qt.MouseButton.LeftButton:
                self._on_select(self._pid)
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_select(self._pid)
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

    def __init__(self, controller: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self.setObjectName("serversPage")
        self.setAccessibleName("nav_servers")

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

        self.profileList = QListWidget(self)
        self.profileList.setObjectName("profileList")
        self.profileList.setAccessibleName("configs")
        self.profileList.setAlternatingRowColors(False)
        self.profileList.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.profileList.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.profileList.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(self._title, 1)
        header.addWidget(self.addProfile, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addLayout(header)
        layout.addWidget(self.emptyLabel)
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
        )
        self._title.setStyleSheet(
            f"color: {TOKENS['text']}; background-color: transparent; border: none; font-size: 16px; font-weight: 600;"
        )
        self.emptyLabel.setStyleSheet(
            f"color: {TOKENS['muted']}; background-color: transparent; border: none;"
        )
        self.retranslate()

    def retranslate(self) -> None:
        self._title.setText(t("configs"))
        self.emptyLabel.setText(t("empty_profiles"))
        self.addProfile.setText("+")
        self.addProfile.setAccessibleName("add")
        self.profileList.setAccessibleName("configs")
        for button in self.profileList.findChildren(QPushButton):
            if button.accessibleName() == "delete_config":
                button.setText(t("delete_config"))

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

    def render_profiles(self, profiles: Sequence[Mapping[str, object]] | None, active_id: str) -> None:
        self._clear_rows()
        rows = list(profiles or [])
        wanted = str(active_id or "")
        self.emptyLabel.setVisible(not rows)
        chosen: QListWidgetItem | None = None
        for item in rows:
            pid = str(item.get("id") or "")
            name = item.get("name")
            label = name.strip() if isinstance(name, str) and name.strip() else t("default_name")
            row = ProfileRow(pid, label, self._on_select, self._on_delete, self.profileList)
            active = pid == wanted and pid != ""
            row.set_active(active)
            entry = QListWidgetItem()
            entry.setData(Qt.ItemDataRole.UserRole, pid)
            entry.setSizeHint(QSize(0, _ROW_HEIGHT))
            self.profileList.addItem(entry)
            self.profileList.setItemWidget(entry, row)
            if active:
                chosen = entry
        self.profileList.setCurrentItem(chosen)
        self._fit_rows()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._fit_rows()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_rows()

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

    def _on_add(self, _checked: bool = False) -> None:
        self._controller.import_link()

    def _on_select(self, pid: str) -> None:
        self._controller.select_profile(pid)

    def _on_delete(self, pid: str) -> None:
        self._controller.delete_profile(pid)
