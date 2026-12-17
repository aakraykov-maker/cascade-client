"""Settings tab, modal dialogs, and the four-stage update overlay."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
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


class SettingsPage(QWidget):
    """Autostart, autoconnect, language, updates, report, and about."""

    def __init__(
        self,
        controller: object,
        on_language,
        parent: QWidget | None = None,
        *,
        on_check_updates=None,
        on_save_report=None,
        license_path: str | Path | None = None,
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
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_flat_style())
        nav = _settings_name()
        _name(self, "settingsPage", nav)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 20, 16, 20)
        root.setSpacing(8)
        self._application_heading = self._heading("settingsApplication", t("settings_application"))
        root.addWidget(self._application_heading)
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
        self._autostart_hint = self._add_check(root, self.autostart, "autostartHint", "autostart_hint")
        self._autoconnect_hint = self._add_check(root, self.autoconnect, "autoconnectHint", "autoconnect_hint")
        root.addSpacing(12)
        self._other_heading = self._heading("settingsOther", t("settings_other"))
        root.addWidget(self._other_heading)
        self.language = self._check("languageCheck", "language_label", "language_hint")
        self.language.setChecked(get_language() == "en")
        self._language_hint = self._add_check(root, self.language, "languageHint", "language_hint")
        root.addSpacing(8)
        self.check_updates = self._action("checkUpdates", t("check_updates"))
        self.save_report_button = self._action("saveReport", t("save_report"))
        self.about_button = self._action("aboutButton", about_button_text())
        root.addWidget(self.check_updates)
        root.addWidget(self.save_report_button)
        root.addWidget(self.about_button)
        root.addStretch(1)
        self.autostart.toggled.connect(self._autostart_toggled)
        self.autoconnect.toggled.connect(self._autoconnect_toggled)
        self.language.toggled.connect(self._language_toggled)
        self.check_updates.clicked.connect(self._check_updates_clicked)
        self.save_report_button.clicked.connect(self._save_report_clicked)
        self.about_button.clicked.connect(self._about_clicked)

    def _heading(self, object_name: str, text: str) -> QLabel:
        label = QLabel(text, self)
        label.setWordWrap(True)
        label.setFont(ui_font(16, weight=QFont.Weight.DemiBold))
        _name(label, object_name, text)
        return label

    def _check(self, object_name: str, label_key: str, hint_key: str) -> QCheckBox:
        box = QCheckBox(t(label_key), self)
        _name(box, object_name, t(label_key))
        box.setAccessibleDescription(t(hint_key))
        box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        return box

    def _add_check(self, root: QVBoxLayout, box: QCheckBox, hint_name: str, hint_key: str) -> QLabel:
        root.addWidget(box)
        hint = QLabel(t(hint_key), self)
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        _name(hint, hint_name, t(hint_key))
        row = QHBoxLayout()
        row.setContentsMargins(28, 0, 0, 8)
        row.addWidget(hint)
        root.addLayout(row)
        return hint

    def retranslate(self) -> None:
        self.setAccessibleName(_settings_name())
        self._apply_label(self._application_heading, t("settings_application"))
        self._apply_check(self.autostart, "autostart", "autostart_hint")
        self._apply_label(self._autostart_hint, t("autostart_hint"))
        self._apply_check(self.autoconnect, "autoconnect", "autoconnect_hint")
        self._apply_label(self._autoconnect_hint, t("autoconnect_hint"))
        self._apply_label(self._other_heading, t("settings_other"))
        self._apply_check(self.language, "language_label", "language_hint")
        self._apply_label(self._language_hint, t("language_hint"))
        self._apply_label(self.check_updates, t("check_updates"))
        self._apply_label(self.save_report_button, t("save_report"))
        self._apply_label(self.about_button, about_button_text())

    def _apply_label(self, widget: QLabel | QPushButton, text: str) -> None:
        widget.setText(text)
        widget.setAccessibleName(text)

    def _apply_check(self, box: QCheckBox, label_key: str, hint_key: str) -> None:
        text = t(label_key)
        box.setText(text)
        box.setAccessibleName(text)
        box.setAccessibleDescription(t(hint_key))

    def _action(self, object_name: str, text: str) -> QPushButton:
        button = _push(self, text, object_name)
        button.setAutoDefault(False)
        return button

    def _autostart_toggled(self, _checked: bool) -> None:
        self._controller.on_autostart()

    def _autoconnect_toggled(self, _checked: bool) -> None:
        self._controller.on_autoconnect()

    def _language_toggled(self, checked: bool) -> None:
        set_language("en" if checked else "ru")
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


def _settings_name() -> str:
    text = t("nav_settings")
    parts = text.split()
    if len(parts) > 1 and not parts[0].isalnum():
        return " ".join(parts[1:])
    return text
