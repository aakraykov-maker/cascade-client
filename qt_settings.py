"""Settings page, modal dialogs, and the four-stage update overlay."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from client_log import write_report_zip
from i18n import t as i18n_t
from qt_tokens import TOKENS, qss, ui_font
from store import APP_NAME, get_language, set_language
from ui import version_text

_UPDATE_MARK = "cascade-update-full-window"
_STAGES = ("download", "verify", "install", "restart")


def t(key: str) -> str:
    return i18n_t(key, get_language())


def _flat_style() -> str:
    ground = TOKENS["ground"]
    ink = TOKENS["ink"]
    line = TOKENS["line"]
    accent = TOKENS["accent"]
    return qss() + (
        "QCheckBox {"
        " background-color: transparent;"
        f" color: {ink};"
        " spacing: 8px;"
        "}"
        "QCheckBox:focus {"
        f" border: 1px solid {accent};"
        "}"
        "QProgressBar {"
        f" background-color: {ground};"
        f" border: 1px solid {line};"
        " border-radius: 4px;"
        " min-height: 8px;"
        " max-height: 8px;"
        "}"
        "QProgressBar::chunk {"
        f" background-color: {accent};"
        " border-radius: 4px;"
        "}"
        "QScrollArea#settingsScroll {"
        " background: transparent;"
        " border: none;"
        "}"
        "QWidget#settingsBody {"
        " background: transparent;"
        "}"
        "QFrame[role=\"section\"] {"
        f" background-color: {TOKENS['surface']};"
        f" border: 1px solid {TOKENS['rule']};"
        " border-radius: 16px;"
        "}"
        "QWidget#languageSegment {"
        f" background-color: {TOKENS['surface']};"
        f" border: 1px solid {TOKENS['border']};"
        " border-radius: 10px;"
        "}"
        "QPushButton#languageRu, QPushButton#languageEn {"
        " background-color: transparent;"
        f" color: {TOKENS['muted']};"
        " border: 1px solid transparent;"
        " border-radius: 8px;"
        " min-height: 32px;"
        " padding: 6px 12px;"
        "}"
        "QPushButton#languageRu:checked, QPushButton#languageEn:checked {"
        f" background-color: {TOKENS['active']};"
        f" color: {TOKENS['text']};"
        "}"
        "QPushButton#languageRu:focus, QPushButton#languageEn:focus {"
        f" border: 1px solid {TOKENS['focus']};"
        "}"
        "QCheckBox#autostartCheck, QCheckBox#autoconnectCheck {"
        " min-height: 36px;"
        " spacing: 8px;"
        "}"
    )


def _name(widget: QWidget, object_name: str, accessible: str) -> None:
    widget.setObjectName(object_name)
    widget.setAccessibleName(accessible)


def _host(parent: QWidget | None) -> QWidget | None:
    if parent is not None:
        return parent
    app = QApplication.instance()
    if app is None:
        return None
    return app.activeWindow()


def _prepare(dialog: QDialog) -> None:
    dialog.setModal(True)
    if dialog.parentWidget() is not None:
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
    else:
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setStyleSheet(_flat_style())
    dialog.setMinimumWidth(360)


def about_button_text() -> str:
    text = t("about_qt")
    start = text.find("«")
    end = text.find("»", start + 1)
    if start >= 0 and end > start:
        return text[start + 1 : end]
    for word in text.replace(";", " ").replace(".", " ").split():
        if word == "About":
            return word
    return text


def about_text() -> str:
    return f"{t('about_qt')}\n{version_text()}"


def _license_bases() -> tuple[Path, ...]:
    frozen = bool(getattr(sys, "frozen", False)) or hasattr(sys, "_MEIPASS")
    if not frozen:
        return (Path(__file__).resolve().parent,)
    bases: list[Path] = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        bases.append(Path(bundle).resolve())
    exe_dir = Path(sys.executable).resolve().parent
    if exe_dir not in bases:
        bases.append(exe_dir)
    return tuple(bases)


def open_license(path: str | Path) -> None:
    target = Path(path)
    if not str(target).strip():
        return
    chosen = target
    if not target.is_absolute():
        joined = [base / target for base in _license_bases()]
        chosen = next(
            (item for item in joined if item.is_file()),
            joined[0] if joined else target,
        )
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(chosen.resolve())))


def _body_label(parent: QWidget, text: str, object_name: str) -> QLabel:
    label = QLabel(text, parent)
    label.setWordWrap(True)
    _name(label, object_name, text)
    return label


def _push(parent: QWidget, text: str, object_name: str) -> QPushButton:
    button = QPushButton(text, parent)
    _name(button, object_name, text)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.setAutoDefault(False)
    return button


def update_offer_dialog(parent: QWidget | None = None) -> QDialog:
    dialog = QDialog(_host(parent))
    _name(dialog, "updateOfferDialog", t("update_title"))
    dialog.setWindowTitle(t("update_title"))
    _prepare(dialog)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(16)
    layout.addWidget(_body_label(dialog, t("update_body"), "updateOfferBody"))
    row = QHBoxLayout()
    row.addStretch(1)
    no_button = _push(dialog, t("update_no"), "updateOfferNo")
    yes_button = _push(dialog, t("update_yes"), "updateOfferYes")
    yes_button.setDefault(True)
    no_button.clicked.connect(dialog.reject)
    yes_button.clicked.connect(dialog.accept)
    row.addWidget(no_button)
    row.addWidget(yes_button)
    layout.addLayout(row)
    return dialog


def ask_update_offer(parent: QWidget | None = None) -> bool:
    dialog = update_offer_dialog(parent)
    return dialog.exec() == QDialog.DialogCode.Accepted


def ask_yes_dialog(parent: QWidget | None, text: str) -> QDialog:
    dialog = QDialog(_host(parent))
    _name(dialog, "askYesDialog", APP_NAME)
    dialog.setWindowTitle(APP_NAME)
    _prepare(dialog)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(16)
    layout.addWidget(_body_label(dialog, text, "askYesBody"))
    row = QHBoxLayout()
    row.addStretch(1)
    no_button = _push(dialog, t("update_no"), "askYesNo")
    yes_button = _push(dialog, t("update_yes"), "askYesYes")
    yes_button.setDefault(True)
    no_button.clicked.connect(dialog.reject)
    yes_button.clicked.connect(dialog.accept)
    row.addWidget(no_button)
    row.addWidget(yes_button)
    layout.addLayout(row)
    return dialog


def ask_yes(text: str, parent: QWidget | None = None) -> bool:
    dialog = ask_yes_dialog(parent, text)
    return dialog.exec() == QDialog.DialogCode.Accepted


def notice_dialog(parent: QWidget | None, text: str, object_name: str) -> QDialog:
    dialog = QDialog(_host(parent))
    _name(dialog, object_name, APP_NAME)
    dialog.setWindowTitle(APP_NAME)
    _prepare(dialog)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(16)
    layout.addWidget(_body_label(dialog, text, f"{object_name}Body"))
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok, dialog)
    ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
    if ok_button is not None:
        _name(ok_button, f"{object_name}Ok", ok_button.text() or "OK")
        ok_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    buttons.accepted.connect(dialog.accept)
    layout.addWidget(buttons)
    return dialog


def info(text: str, parent: QWidget | None = None) -> None:
    notice_dialog(parent, text, "infoDialog").exec()


def error(text: str, parent: QWidget | None = None) -> None:
    notice_dialog(parent, text, "errorDialog").exec()


def ask_exe(parent: QWidget | None = None) -> str:
    path, _chosen = QFileDialog.getOpenFileName(
        _host(parent),
        t("exe_dialog"),
        "",
        f"{t('exe_filter')} (*.exe)",
    )
    return path or ""


def close_choice_dialog(parent: QWidget | None = None) -> QDialog:
    dialog = QDialog(_host(parent))
    dialog._choice = ""
    _name(dialog, "closeChoiceDialog", t("close_choice"))
    dialog.setWindowTitle(APP_NAME)
    _prepare(dialog)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(16)
    layout.addWidget(_body_label(dialog, t("close_choice"), "closeChoiceBody"))
    row = QHBoxLayout()
    row.addStretch(1)
    tray_button = _push(dialog, t("close_tray"), "closeChoiceTray")
    quit_button = _push(dialog, t("close_quit"), "closeChoiceQuit")
    quit_button.setDefault(True)

    def choose(value: str) -> None:
        dialog._choice = value
        dialog.accept()

    def dismiss() -> None:
        dialog._choice = ""

    tray_button.clicked.connect(lambda: choose("tray"))
    quit_button.clicked.connect(lambda: choose("quit"))
    dialog.rejected.connect(dismiss)
    row.addWidget(tray_button)
    row.addWidget(quit_button)
    layout.addLayout(row)
    return dialog


def ask_close_choice(parent: QWidget | None = None) -> str:
    dialog = close_choice_dialog(parent)
    dialog.exec()
    return str(getattr(dialog, "_choice", "") or "")


def confirm_vpn_off_dialog(parent: QWidget | None = None) -> QDialog:
    dialog = QDialog(_host(parent))
    dialog._yes = False
    _name(dialog, "vpnOffDialog", t("vpn_off_confirm"))
    dialog.setWindowTitle(APP_NAME)
    _prepare(dialog)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(16)
    layout.addWidget(_body_label(dialog, t("vpn_off_confirm"), "vpnOffBody"))
    row = QHBoxLayout()
    row.addStretch(1)
    cancel_button = _push(dialog, t("cancel"), "vpnOffCancel")
    quit_button = _push(dialog, t("close_quit"), "vpnOffQuit")
    quit_button.setDefault(True)

    def accept() -> None:
        dialog._yes = True
        dialog.accept()

    def dismiss() -> None:
        dialog._yes = False

    cancel_button.clicked.connect(dialog.reject)
    quit_button.clicked.connect(accept)
    dialog.rejected.connect(dismiss)
    row.addWidget(cancel_button)
    row.addWidget(quit_button)
    layout.addLayout(row)
    return dialog


def confirm_vpn_off(parent: QWidget | None = None) -> bool:
    dialog = confirm_vpn_off_dialog(parent)
    dialog.exec()
    return bool(getattr(dialog, "_yes", False))


def about_dialog(parent: QWidget | None = None, path: str | Path | None = None) -> QDialog:
    dialog = QDialog(_host(parent))
    title = about_button_text()
    _name(dialog, "aboutDialog", title)
    dialog.setWindowTitle(title)
    _prepare(dialog)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(16)
    body = about_text()
    layout.addWidget(_body_label(dialog, body, "aboutBody"))
    row = QHBoxLayout()
    row.addStretch(1)
    if path:
        license_name = Path(path).name or title
        license_button = _push(dialog, license_name, "openLicense")
        license_button.clicked.connect(lambda: open_license(path))
        row.addWidget(license_button)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok, dialog)
    ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
    if ok_button is not None:
        _name(ok_button, "aboutOk", ok_button.text() or "OK")
        ok_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    buttons.accepted.connect(dialog.accept)
    row.addWidget(buttons)
    layout.addLayout(row)
    return dialog


def show_about(parent: QWidget | None = None, path: str | Path | None = None) -> None:
    about_dialog(parent, path).exec()


def save_report(parent: QWidget) -> None:
    chosen, _selected = QFileDialog.getSaveFileName(
        parent,
        t("save_report"),
        "cascade-report.zip",
        "ZIP (*.zip)",
    )
    if not chosen:
        return
    try:
        write_report_zip(Path(chosen))
    except OSError:
        info(t("save_report_failed"), parent)
        return
    info(t("save_report_done"), parent)


class UpdateOverlay(QWidget):
    """Full-parent cover for download, verify, install, and restart."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_flat_style())
        _name(self, "updateOverlay", t("update_title"))
        self._steps: dict[str, QLabel] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 40, 28, 40)
        layout.setSpacing(12)
        title = QLabel(t("update_title"), self)
        _name(title, "updateTitle", t("update_title"))
        layout.addWidget(title)
        self.mark_label = QLabel(_UPDATE_MARK, self)
        _name(self.mark_label, "updateFullWindowMark", _UPDATE_MARK)
        self.mark_label.hide()
        layout.addWidget(self.mark_label)
        self.stage_label = QLabel("", self)
        self.stage_label.setWordWrap(True)
        _name(self.stage_label, "updateStage", t("update_stage_download"))
        self.stage_label.setProperty("role", "reach")
        layout.addWidget(self.stage_label)
        self.progress = QProgressBar(self)
        self.progress.setTextVisible(False)
        _name(self.progress, "updateProgress", t("update_stage_download"))
        self.progress.setRange(0, 0)
        layout.addWidget(self.progress)
        steps = QHBoxLayout()
        steps.setSpacing(12)
        for key in _STAGES:
            label = QLabel(t(f"update_stage_{key}"), self)
            label.setWordWrap(True)
            _name(label, f"updateStep_{key}", t(f"update_stage_{key}"))
            label.setProperty("role", "muted")
            steps.addWidget(label, 1)
            self._steps[key] = label
        layout.addLayout(steps)
        layout.addStretch(1)
        if parent is not None:
            parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._fit()
        return False

    def _fit(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.setGeometry(parent.rect())

    def _paint_role(self, label: QLabel, role: str) -> None:
        label.setProperty("role", role)
        label.style().unpolish(label)
        label.style().polish(label)

    def show_stage(self, name: str, done: int, total: int) -> None:
        key = name if name in _STAGES else "download"
        for stage in _STAGES:
            label = self._steps[stage]
            text = t(f"update_stage_{stage}")
            label.setText(text)
            label.setAccessibleName(text)
            self._paint_role(label, "reach" if stage == key else "muted")
        current = t(f"update_stage_{key}")
        self.stage_label.setText(current)
        self.stage_label.setAccessibleName(current)
        self.progress.setAccessibleName(current)
        done_n = max(0, int(done))
        total_n = max(0, int(total))
        if total_n > 0:
            self.progress.setRange(0, total_n)
            self.progress.setValue(min(done_n, total_n))
        else:
            self.progress.setRange(0, 0)
        self._fit()
        self.show()
        self.raise_()

    def hide(self) -> None:
        super().hide()


_UPDATE_STATES = {
    "idle": "update_status_idle",
    "checking": "update_status_checking",
    "none": "update_none",
    "failed": "update_check_failed",
    "available": "update_status_available",
}

_SECTION_TITLES = (
    ("settingsLaunch", "settings_launch"),
    ("settingsLanguage", "language_label"),
    ("settingsUpdates", "settings_updates"),
    ("settingsHelp", "settings_help"),
    ("settingsAbout", "settings_about"),
    ("settingsQuit", "settings_quit"),
)


class LanguageSegment(QWidget):
    """One ru/en track. The two labels stay the language's own name."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("languageSegment")
        self.setAccessibleName(t("language_label"))
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.ru = QPushButton(t("language_ru"), self)
        self.en = QPushButton(t("language_en"), self)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(4)
        for button, object_name in ((self.ru, "languageRu"), (self.en, "languageEn")):
            _name(button, object_name, button.text())
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self._group.addButton(button)
            row.addWidget(button)

    def code(self) -> str:
        if self.en.isChecked():
            return "en"
        return "ru"

    def select(self, code: str) -> None:
        button = self.en if code == "en" else self.ru
        button.setChecked(True)

    def retranslate(self) -> None:
        self.setAccessibleName(t("language_label"))
        for button, key in ((self.ru, "language_ru"), (self.en, "language_en")):
            text = t(key)
            button.setText(text)
            button.setAccessibleName(text)


class SettingsPage(QWidget):
    """One scrollable settings page. Dialogs stay on the existing helpers."""

    def __init__(
        self,
        controller: object,
        on_language,
        parent: QWidget | None = None,
        *,
        on_check_updates=None,
        on_save_report=None,
        license_path: str | Path | None = None,
        on_quit=None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._on_language = on_language
        self._on_check_updates = on_check_updates
        if self._on_check_updates is None:
            self._on_check_updates = getattr(controller, "on_check_updates", None)
        self._on_save_report = on_save_report
        if self._on_save_report is None:
            self._on_save_report = getattr(controller, "on_save_report", None)
        self._license_path = license_path
        self._on_quit = on_quit
        self._update_state = "idle"
        self._titles: dict[str, QLabel] = {}
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_flat_style())
        _name(self, "settingsPage", _settings_name())

        scroll = QScrollArea(self)
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._body = QWidget()
        self._body.setObjectName("settingsBody")
        body = QVBoxLayout(self._body)
        body.setContentsMargins(16, 20, 16, 20)
        body.setSpacing(16)

        launch, launch_layout = self._section("settingsLaunch", "settings_launch")
        self.autostart = self._check("autostartCheck", "autostart", "autostart_hint")
        self.autoconnect = self._check("autoconnectCheck", "autoconnect", "autoconnect_hint")
        settings = getattr(controller, "settings", None)
        autostart_on = True
        autoconnect_on = True
        if isinstance(settings, dict):
            autostart_on = bool(settings.get("autostart", True))
            autoconnect_on = bool(settings.get("autoconnect", True))
        self.autostart.setChecked(autostart_on)
        self.autoconnect.setChecked(autoconnect_on)
        self._autostart_hint = self._add_check(launch_layout, self.autostart, "autostartHint", "autostart_hint")
        self._autoconnect_hint = self._add_check(
            launch_layout, self.autoconnect, "autoconnectHint", "autoconnect_hint"
        )

        language, language_layout = self._section("settingsLanguage", "language_label")
        self.language = LanguageSegment(self._body)
        self.language.select("en" if get_language() == "en" else "ru")
        language_layout.addWidget(self.language)

        updates, updates_layout = self._section("settingsUpdates", "settings_updates")
        self.check_updates = self._action("checkUpdates", t("check_updates"))
        self.update_status = QLabel(t(_UPDATE_STATES["idle"]), self._body)
        self.update_status.setWordWrap(True)
        self.update_status.setProperty("role", "muted")
        _name(self.update_status, "updateStatus", self.update_status.text())
        updates_layout.addWidget(self.update_status)
        updates_layout.addWidget(self.check_updates)

        help_section, help_layout = self._section("settingsHelp", "settings_help")
        self._help_hint = self._hint(help_layout, "helpHint", "help_hint")
        self.save_report_button = self._action("saveReport", t("save_report"))
        help_layout.addWidget(self.save_report_button)

        about, about_layout = self._section("settingsAbout", "settings_about")
        self.about_version = QLabel(version_text(), self._body)
        _name(self.about_version, "aboutVersion", version_text())
        about_layout.addWidget(self.about_version)
        self.about_notice = QLabel(t("about_qt"), self._body)
        self.about_notice.setWordWrap(True)
        self.about_notice.setProperty("role", "muted")
        _name(self.about_notice, "aboutNotice", t("about_qt"))
        about_layout.addWidget(self.about_notice)
        self.about_button = self._action("aboutButton", about_button_text())
        about_layout.addWidget(self.about_button)

        quit_section, quit_layout = self._section("settingsQuit", "settings_quit")
        self._quit_hint = self._hint(quit_layout, "quitHint", "quit_hint")
        self.quit_button = self._action("quitProgram", t("quit_program"))
        quit_layout.addWidget(self.quit_button)

        for section in (launch, language, updates, help_section, about, quit_section):
            body.addWidget(section)
        body.addStretch(1)
        scroll.setWidget(self._body)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(scroll)

        self.autostart.toggled.connect(self._autostart_toggled)
        self.autoconnect.toggled.connect(self._autoconnect_toggled)
        self.language.ru.clicked.connect(lambda: self._choose_language("ru"))
        self.language.en.clicked.connect(lambda: self._choose_language("en"))
        self.check_updates.clicked.connect(self._check_updates_clicked)
        self.save_report_button.clicked.connect(self._save_report_clicked)
        self.about_button.clicked.connect(self._about_clicked)
        self.quit_button.clicked.connect(self._quit_clicked)

    def _section(self, object_name: str, title_key: str) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame(self._body)
        frame.setObjectName(object_name)
        frame.setProperty("role", "section")
        frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        title = self._heading(f"{object_name}Title", t(title_key))
        self._titles[object_name] = title
        layout.addWidget(title)
        return frame, layout

    def _heading(self, object_name: str, text: str) -> QLabel:
        label = QLabel(text, self._body)
        label.setWordWrap(True)
        label.setFont(ui_font(16, weight=QFont.Weight.DemiBold))
        _name(label, object_name, text)
        return label

    def _hint(self, layout: QVBoxLayout, object_name: str, key: str) -> QLabel:
        label = QLabel(t(key), self._body)
        label.setWordWrap(True)
        label.setProperty("role", "muted")
        _name(label, object_name, t(key))
        layout.addWidget(label)
        return label

    def _check(self, object_name: str, label_key: str, hint_key: str) -> QCheckBox:
        box = QCheckBox(t(label_key), self._body)
        _name(box, object_name, t(label_key))
        box.setAccessibleDescription(t(hint_key))
        box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        return box

    def _add_check(self, layout: QVBoxLayout, box: QCheckBox, hint_name: str, hint_key: str) -> QLabel:
        layout.addWidget(box)
        hint = QLabel(t(hint_key), self._body)
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        _name(hint, hint_name, t(hint_key))
        row = QHBoxLayout()
        row.setContentsMargins(28, 0, 0, 0)
        row.addWidget(hint)
        layout.addLayout(row)
        return hint

    def note_update(self, state: str) -> None:
        """Remember what the last check found and show that line on this page."""
        if state not in _UPDATE_STATES:
            return
        self._update_state = state
        self._paint_update_status()

    def _paint_update_status(self) -> None:
        text = t(_UPDATE_STATES[self._update_state])
        self.update_status.setText(text)
        self.update_status.setAccessibleName(text)

    def retranslate(self) -> None:
        self.setAccessibleName(_settings_name())
        for object_name, title_key in _SECTION_TITLES:
            self._apply_label(self._titles[object_name], t(title_key))
        self._apply_check(self.autostart, "autostart", "autostart_hint")
        self._apply_label(self._autostart_hint, t("autostart_hint"))
        self._apply_check(self.autoconnect, "autoconnect", "autoconnect_hint")
        self._apply_label(self._autoconnect_hint, t("autoconnect_hint"))
        self.language.retranslate()
        self._paint_update_status()
        self._apply_label(self.check_updates, t("check_updates"))
        self._apply_label(self._help_hint, t("help_hint"))
        self._apply_label(self.save_report_button, t("save_report"))
        self._apply_label(self.about_version, version_text())
        self._apply_label(self.about_notice, t("about_qt"))
        self._apply_label(self.about_button, about_button_text())
        self._apply_label(self._quit_hint, t("quit_hint"))
        self._apply_label(self.quit_button, t("quit_program"))

    def _apply_label(self, widget: QLabel | QPushButton, text: str) -> None:
        widget.setText(text)
        widget.setAccessibleName(text)

    def _apply_check(self, box: QCheckBox, label_key: str, hint_key: str) -> None:
        text = t(label_key)
        box.setText(text)
        box.setAccessibleName(text)
        box.setAccessibleDescription(t(hint_key))

    def _action(self, object_name: str, text: str) -> QPushButton:
        button = _push(self._body, text, object_name)
        button.setAutoDefault(False)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return button

    def _autostart_toggled(self, _checked: bool) -> None:
        self._controller.on_autostart()

    def _autoconnect_toggled(self, _checked: bool) -> None:
        self._controller.on_autoconnect()

    def _choose_language(self, code: str) -> None:
        self.language.select(code)
        if get_language() == code:
            return
        set_language(code)
        if self._on_language is not None:
            self._on_language()

    def _check_updates_clicked(self) -> None:
        if self._on_check_updates is not None:
            self._on_check_updates()

    def _save_report_clicked(self) -> None:
        if self._on_save_report is not None:
            self._on_save_report()

    def _about_clicked(self) -> None:
        show_about(self, self._license_path)

    def _quit_clicked(self) -> None:
        callback = self._on_quit
        if callback is None:
            callback = getattr(self._controller, "_quit_from_tray", None)
        if callable(callback):
            callback()


def _settings_name() -> str:
    text = t("nav_settings")
    parts = text.split()
    if len(parts) > 1 and not parts[0].isalnum():
        return " ".join(parts[1:])
    return text
