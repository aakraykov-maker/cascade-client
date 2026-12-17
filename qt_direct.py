"""Direct tab: programs, sites, and IP addresses. Rules stay in the controller."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QFileInfo, QObject, QSize, Qt
from PySide6.QtGui import QFont, QGuiApplication, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFileIconProvider,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from i18n import t as i18n_t
from qt_paste import PasteFilter, paste_action
from qt_tokens import TOKENS, qss
from store import get_language

_SEGMENTS = ("programs", "sites", "ips")


def _text(key: str) -> str:
    return i18n_t(key, get_language())


def _direct_qss() -> str:
    """Segment, list, and checkbox rules. Every color is a TOKENS value."""
    surface = TOKENS["surface"]
    text = TOKENS["text"]
    muted = TOKENS["muted"]
    active = TOKENS["active"]
    border = TOKENS["border"]
    focus = TOKENS["focus"]
    return qss() + f"""
QPushButton#bypassPrograms,
QPushButton#bypassSites,
QPushButton#bypassIps,
QPushButton#addProgram,
QPushButton#bypassAdd,
QPushButton#bypassRemove {{
    min-height: 40px;
    padding: 8px 12px;
    border-radius: 10px;
}}
QPushButton#bypassPrograms,
QPushButton#bypassSites,
QPushButton#bypassIps {{
    color: {muted};
    background-color: {surface};
    border: 1px solid {border};
}}
QPushButton#bypassPrograms:checked,
QPushButton#bypassSites:checked,
QPushButton#bypassIps:checked {{
    color: {text};
    background-color: {active};
    border: 1px solid {border};
}}
QPushButton#bypassPrograms:focus,
QPushButton#bypassSites:focus,
QPushButton#bypassIps:focus,
QPushButton#addProgram:focus,
QPushButton#bypassAdd:focus,
QPushButton#bypassRemove:focus,
QLineEdit#bypassEntry:focus {{
    border: 1px solid {focus};
}}
QCheckBox#lanDirect {{
    min-height: 44px;
    spacing: 8px;
    color: {text};
}}
QCheckBox#lanDirect:focus {{
    color: {focus};
}}
"""


class _BypassEntry(QLineEdit):
    """Line edit whose paste insert is delivered once to the page."""

    def __init__(self, on_paste, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._on_paste = on_paste

    def insert(self, text: str) -> None:
        self._on_paste(text)


class _EntryPasteGate(QObject):
    """Consumes a paste key on the entry so the batch runs once."""

    def __init__(self, page: DirectPage) -> None:
        super().__init__(page)
        self._page = page

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        del watched
        if event.type() != QEvent.Type.KeyPress or not isinstance(event, QKeyEvent):
            return False
        action = paste_action(
            int(event.nativeVirtualKey()),
            control=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier),
            shift=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier),
        )
        if action != "paste":
            return False
        self._page.submit_pasted_text(QGuiApplication.clipboard().text())
        return True


class DirectPage(QWidget):
    """Three direct-list segments. The controller owns the saved rules."""

    def __init__(self, controller, parent: QWidget | None = None, *, lan_flag=None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._lan_flag = lan_flag
        self._segment = "programs"
        self._file_icons = QFileIconProvider()
        self.setObjectName("directPage")
        self.setStyleSheet(_direct_qss())

        self._title = QLabel(self)
        self._title.setObjectName("bypassTitle")
        self._title.setWordWrap(True)
        title_font = QFont(self.font())
        title_font.setWeight(QFont.Weight.DemiBold)
        self._title.setFont(title_font)

        self._programs = self._segment_button("bypassPrograms")
        self._sites = self._segment_button("bypassSites")
        self._ips = self._segment_button("bypassIps")
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for button in (self._programs, self._sites, self._ips):
            self._group.addButton(button)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._programs.clicked.connect(lambda: self._show_segment("programs"))
        self._sites.clicked.connect(lambda: self._show_segment("sites"))
        self._ips.clicked.connect(lambda: self._show_segment("ips"))

        self._hint = QLabel(self)
        self._hint.setObjectName("bypassHint")
        self._hint.setWordWrap(True)
        self._hint.setProperty("role", "muted")

        self._entry = _BypassEntry(self.submit_pasted_text, self)
        self._entry.setObjectName("bypassEntry")
        self._entry.setClearButtonEnabled(False)
        self._entry.returnPressed.connect(self.addEntry)
        self._install_paste(self._entry)

        self._add_program = self._action_button("addProgram")
        self._add_program.clicked.connect(self.addProgram)
        self._add_entry = self._action_button("bypassAdd")
        self._add_entry.clicked.connect(self.addEntry)
        self._remove = self._action_button("bypassRemove")
        self._remove.clicked.connect(self.removeSelected)

        self._program_list = self._list("bypassProgramList")
        self._site_list = self._list("bypassSiteList")
        self._ip_list = self._list("bypassIpList")
        self._lists = {
            "programs": self._program_list,
            "sites": self._site_list,
            "ips": self._ip_list,
        }
        self._stack = QStackedWidget(self)
        self._stack.setObjectName("bypassLists")
        self._stack.addWidget(self._program_list)
        self._stack.addWidget(self._site_list)
        self._stack.addWidget(self._ip_list)
        self._stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._stack.setMinimumHeight(160)

        self._empty = QLabel(self)
        self._empty.setObjectName("bypassEmpty")
        self._empty.setWordWrap(True)
        self._empty.setProperty("role", "muted")

        self._lan = QCheckBox(self)
        self._lan.setObjectName("lanDirect")
        self._lan.toggled.connect(self._on_lan)
        self._lan_hint = QLabel(self)
        self._lan_hint.setObjectName("lanDirectHint")
        self._lan_hint.setWordWrap(True)
        self._lan_hint.setProperty("role", "muted")

        segments = QHBoxLayout()
        segments.setSpacing(4)
        segments.setContentsMargins(0, 0, 0, 0)
        segments.addWidget(self._programs)
        segments.addWidget(self._sites)
        segments.addWidget(self._ips)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(self._add_program)
        actions.addWidget(self._add_entry)
        actions.addWidget(self._remove)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        root.addWidget(self._title)
        root.addLayout(segments)
        root.addWidget(self._hint)
        root.addWidget(self._entry)
        root.addLayout(actions)
        root.addWidget(self._empty)
        root.addWidget(self._stack, 1)
        root.addWidget(self._lan)
        root.addWidget(self._lan_hint)

        self.setTabOrder(self._programs, self._sites)
        self.setTabOrder(self._sites, self._ips)
        self.setTabOrder(self._ips, self._entry)
        self.setTabOrder(self._entry, self._add_program)
        self.setTabOrder(self._add_program, self._add_entry)
        self.setTabOrder(self._add_entry, self._remove)
        self.setTabOrder(self._remove, self._stack)
        self.setTabOrder(self._stack, self._lan)

        self._programs.setChecked(True)
        self._show_segment("programs")
        self.retranslate()

    def retranslate(self) -> None:
        self._title.setText(_text("bypass_title"))
        self.setAccessibleName(_text("bypass_title"))
        self._programs.setText(_text("bypass_programs"))
        self._sites.setText(_text("bypass_sites"))
        self._ips.setText(_text("bypass_ips"))
        self._add_program.setText(_text("add_program"))
        self._add_entry.setText(_text("add"))
        self._remove.setText(_text("remove"))
        self._lan.setText(_text("lan_direct"))
        self._lan_hint.setText(_text("lan_direct_hint"))
        for widget, key in (
            (self._programs, "bypass_programs"),
            (self._sites, "bypass_sites"),
            (self._ips, "bypass_ips"),
            (self._add_program, "add_program"),
            (self._add_entry, "add"),
            (self._remove, "remove"),
            (self._program_list, "bypass_programs"),
            (self._site_list, "bypass_sites"),
            (self._ip_list, "bypass_ips"),
            (self._lan, "lan_direct"),
            (self._title, "bypass_title"),
        ):
            widget.setAccessibleName(_text(key))
        self._sync_hint()
        self._sync_empty()

    def addProgram(self) -> None:
        self.controller.add_bypass()

    def addEntry(self) -> None:
        if self._segment not in {"sites", "ips"}:
            return
        text = self._entry.text()
        if not str(text).strip():
            return
        accepted = self.controller.add_bypass_batch(self._segment, text)
        if accepted:
            self._entry.clear()

    def removeSelected(self) -> None:
        if self._segment == "programs":
            self.controller.remove_bypass()
            return
        if self._segment == "sites":
            self.controller.remove_bypass_domain()
            return
        if self._segment == "ips":
            self.controller.remove_bypass_cidr()

    def submit_pasted_text(self, text: str) -> None:
        if self._segment not in {"sites", "ips"}:
            return
        if not str(text):
            return
        self.controller.add_bypass_batch(self._segment, text)

    def render_bypass(self, paths: list[str]) -> None:
        self._fill(self._program_list, paths)

    def render_bypass_domains(self, items: list[str]) -> None:
        self._fill(self._site_list, items)

    def render_bypass_cidrs(self, items: list[str]) -> None:
        self._fill(self._ip_list, items)

    def selected_bypass(self) -> str:
        if self._segment != "programs":
            return ""
        return self._current_text(self._program_list)

    def selected_bypass_domain(self) -> str:
        if self._segment != "sites":
            return ""
        return self._current_text(self._site_list)

    def selected_bypass_cidr(self) -> str:
        if self._segment != "ips":
            return ""
        return self._current_text(self._ip_list)

    def set_lan_direct(self, enabled: bool) -> None:
        self._lan.blockSignals(True)
        self._lan.setChecked(bool(enabled))
        self._lan.blockSignals(False)

    def _segment_button(self, name: str) -> QPushButton:
        button = QPushButton(self)
        button.setObjectName(name)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setDefault(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        return button

    def _action_button(self, name: str) -> QPushButton:
        button = QPushButton(self)
        button.setObjectName(name)
        button.setAutoDefault(False)
        button.setDefault(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return button

    def _list(self, name: str) -> QListWidget:
        widget = QListWidget(self)
        widget.setObjectName(name)
        widget.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        widget.setIconSize(QSize(20, 20))
        return widget

    def _install_paste(self, entry: QLineEdit) -> None:
        paste_filter = PasteFilter(entry)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.removeEventFilter(paste_filter)
        entry.installEventFilter(paste_filter)
        gate = _EntryPasteGate(self)
        entry.installEventFilter(gate)
        self._paste_filter = paste_filter
        self._paste_gate = gate

    def _show_segment(self, name: str) -> None:
        if name not in _SEGMENTS:
            name = "programs"
        self._segment = name
        self._stack.setCurrentIndex(_SEGMENTS.index(name))
        self._add_program.setVisible(name == "programs")
        self._add_entry.setVisible(name != "programs")
        self._entry.setVisible(name != "programs")
        button = {"programs": self._programs, "sites": self._sites, "ips": self._ips}[name]
        button.setChecked(True)
        self._sync_hint()
        self._sync_empty()

    def _sync_hint(self) -> None:
        if self._segment == "sites":
            key = "bypass_sites_hint"
        elif self._segment == "ips":
            key = "bypass_ips_hint"
        else:
            key = "bypass_hint"
        hint = _text(key)
        self._hint.setText(hint)
        self._hint.setAccessibleName(hint)
        self._entry.setPlaceholderText(hint if self._segment != "programs" else "")
        entry_key = "bypass_sites" if self._segment == "sites" else "bypass_ips"
        self._entry.setAccessibleName(_text(entry_key))

    def _sync_empty(self) -> None:
        current = self._lists[self._segment]
        key = "bypass_empty" if self._segment == "programs" else "bypass_empty_rules"
        label = _text(key)
        self._empty.setText(label)
        self._empty.setAccessibleName(label)
        self._empty.setVisible(current.count() == 0)

    def _fill(self, widget: QListWidget, items: list[str]) -> None:
        widget.clear()
        programs = widget is self._program_list
        for item in items:
            text = str(item).strip()
            if not text:
                continue
            if programs:
                row = QListWidgetItem(self._file_icons.icon(QFileInfo(text)), text)
            else:
                row = QListWidgetItem(text)
            widget.addItem(row)
        self._sync_empty()

    def _current_text(self, widget: QListWidget) -> str:
        item = widget.currentItem()
        if item is None:
            return ""
        return item.text()

    def _on_lan(self, checked: bool) -> None:
        flag = self._lan_flag
        if flag is not None:
            setter = getattr(flag, "set", None)
            if callable(setter):
                setter(bool(checked))
        self.controller.on_lan_direct()
