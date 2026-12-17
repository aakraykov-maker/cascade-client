"""Offscreen checks for the settings tab, dialogs, and update overlay."""

from __future__ import annotations

import ast
import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QTabWidget, QWidget

import client_log
import qt_settings
from i18n import t as i18n_t

_ROOT = Path(__file__).resolve().parent
_SOURCE = _ROOT / "qt_settings.py"


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


def _imports_of(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module.split(".")[0])
    return names


def _inline_imports(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for child in ast.walk(node):
            if child is node:
                continue
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                lines.append(child.lineno)
    return lines


class _Controller:
    def __init__(self) -> None:
        self.autostart_calls = 0
        self.autoconnect_calls = 0
        self.settings = {"autostart": False, "autoconnect": True}

    def on_autostart(self) -> None:
        self.autostart_calls += 1

    def on_autoconnect(self) -> None:
        self.autoconnect_calls += 1


def _labels(dialog: QWidget) -> list[str]:
    return [label.text() for label in dialog.findChildren(QLabel)]


def main() -> int:
    _assert(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "platform")
    source = _SOURCE.read_text(encoding="utf-8")
    _assert("cascade-update-full-window" in source, "mark missing from source")
    imports = _imports_of(_SOURCE)
    for banned in ("app", "engine", "engine_helper"):
        _assert(banned not in imports, f"imports {banned}")
    _assert(_inline_imports(_SOURCE) == [], "inline import")
    _assert(qt_settings.write_report_zip is client_log.write_report_zip, "zip writer")
    _assert(callable(client_log.write_report_zip), "write_report_zip missing")

    language_now = {"code": "ru"}
    language_calls: list[str] = []

    def _read_language() -> str:
        return language_now["code"]

    def _write_language(code: str) -> None:
        language_calls.append(code)
        language_now["code"] = code

    qt_settings.get_language = _read_language
    qt_settings.set_language = _write_language

    app = QApplication.instance() or QApplication([])

    offer = qt_settings.update_offer_dialog()
    body = offer.findChild(QLabel, "updateOfferBody")
    _assert(body is not None, "update offer body")
    _assert(body.text() == i18n_t("update_body", "ru"), "update offer text")
    _assert(
        body.text() == "Вам доступно обновление клиента. Хотите обновиться сейчас?",
        "update offer sentence",
    )
    _assert(not (offer.windowFlags() & Qt.WindowType.WindowStaysOnTopHint), "offer top")

    host = QWidget()
    host.resize(400, 300)
    overlay = qt_settings.UpdateOverlay(host)
    host.show()
    overlay.show_stage("verify", 0, 0)
    app.processEvents()
    _assert(
        overlay.stage_label.text() == i18n_t("update_stage_verify", "ru"),
        "verify stage",
    )
    _assert(overlay.mark_label.text() == "cascade-update-full-window", "mark text")
    _assert(overlay.mark_label.isHidden(), "mark hidden")
    _assert(len(overlay._steps) == 4, "four steps")
    _assert(
        overlay._steps["verify"].text() == i18n_t("update_stage_verify", "ru"),
        "verify step",
    )
    _assert(overlay.progress.minimum() == 0 and overlay.progress.maximum() == 0, "pulse")
    _assert(overlay.isVisible(), "overlay shown")
    _assert(overlay.width() == host.width() and overlay.height() == host.height(), "cover")
    overlay.show_stage("download", 10, 40)
    _assert(overlay.progress.maximum() == 40 and overlay.progress.value() == 10, "determinate")
    _assert(
        overlay.stage_label.text() == i18n_t("update_stage_download", "ru"),
        "download stage",
    )
    overlay.hide()
    _assert(overlay.isHidden(), "overlay hide")

    controller = _Controller()
    updates: list[str] = []
    reports: list[str] = []
    languages: list[str] = []
    quits: list[str] = []
    page = qt_settings.SettingsPage(
        controller,
        lambda: languages.append("go"),
        on_check_updates=lambda: updates.append("check"),
        on_save_report=lambda: reports.append("save"),
        on_quit=lambda: quits.append("quit"),
        license_path=_ROOT / "licenses" / "lgpl-3.0.txt",
    )
    _assert(page.objectName() == "settingsPage", "page name")
    _assert(page.findChildren(QTabWidget) == [], "settings tabs")
    _assert(language_calls == [], "language write on init")
    _assert(page.autostart.isChecked() is False, "autostart initial")
    _assert(page.autoconnect.isChecked() is True, "autoconnect initial")
    _assert(page.language.code() == "ru", "language initial")
    section_names = []
    body_layout = page._body.layout()
    for index in range(body_layout.count()):
        widget = body_layout.itemAt(index).widget()
        if widget is not None:
            section_names.append(widget.objectName())
    _assert(
        section_names
        == [
            "settingsLaunch",
            "settingsLanguage",
            "settingsUpdates",
            "settingsHelp",
            "settingsAbout",
            "settingsQuit",
        ],
        f"section order {section_names}",
    )
    page.resize(400, 640)
    page.show()
    app.processEvents()
    for name in section_names:
        section = page.findChild(QWidget, name)
        _assert(section is not None and not section.isHidden(), f"hidden {name}")
    _assert(page.update_status.text() == i18n_t("update_status_idle", "ru"), "idle status")
    _assert(i18n_t("about_qt", "ru") in page.about_notice.text(), "lgpl on page")
    _assert(page.about_notice.text() == i18n_t("about_qt", "ru"), "about notice")
    page.autostart.setChecked(True)
    page.autoconnect.setChecked(False)
    _assert(controller.autostart_calls == 1, "on_autostart")
    _assert(controller.autoconnect_calls == 1, "on_autoconnect")
    page.language.en.click()
    _assert(language_calls == ["en"], "set_language")
    _assert(languages == ["go"], "on_language")
    _assert(page.language.code() == "en", "language en")
    page.language.ru.click()
    _assert(language_calls == ["en", "ru"], "set_language ru")
    page.language.en.click()
    _assert(languages == ["go", "go", "go"], "language callback twice")
    page.language.ru.click()
    _assert(language_now["code"] == "ru", "language restored")
    page.check_updates.click()
    page.save_report_button.click()
    page.quit_button.click()
    _assert(updates == ["check"] and reports == ["save"], "buttons")
    _assert(quits == ["quit"], "quit")
    _assert(controller.autostart_calls == 1, "quit is not autostart")
    page.note_update("checking")
    _assert(page.update_status.text() == i18n_t("update_status_checking", "ru"), "checking")
    page.note_update("none")
    _assert(page.update_status.text() == i18n_t("update_none", "ru"), "none")
    page.note_update("failed")
    _assert(page.update_status.text() == i18n_t("update_check_failed", "ru"), "failed")
    page.note_update("available")
    _assert(page.update_status.text() == i18n_t("update_status_available", "ru"), "available")
    page.note_update("nope")
    _assert(page.update_status.text() == i18n_t("update_status_available", "ru"), "unknown status")
    language_now["code"] = "en"
    page.retranslate()
    _assert(page.quit_button.text() == i18n_t("quit_program", "en"), "quit en")
    _assert(page.update_status.text() == i18n_t("update_status_available", "en"), "status en")
    _assert(page.about_notice.text() == i18n_t("about_qt", "en"), "about en")
    launch_title = page.findChild(QLabel, "settingsLaunchTitle")
    _assert(launch_title is not None and launch_title.text() == i18n_t("settings_launch", "en"), "launch en")
    language_now["code"] = "ru"
    page.retranslate()
    for widget in (
        page,
        page.autostart,
        page.autoconnect,
        page.language,
        page.language.ru,
        page.language.en,
        page.check_updates,
        page.update_status,
        page.save_report_button,
        page.about_notice,
        page.about_button,
        page.quit_button,
    ):
        _assert(bool(widget.objectName()), f"object {widget}")
        _assert(bool(widget.accessibleName()), f"access {widget.objectName()}")

    yes = qt_settings.ask_yes_dialog(host, "Проверить?")
    yes_body = yes.findChild(QLabel, "askYesBody")
    _assert(yes_body is not None and yes_body.text() == "Проверить?", "ask yes body")
    _assert(yes.findChild(QWidget, "askYesYes").text() == i18n_t("update_yes", "ru"), "yes")
    _assert(yes.findChild(QWidget, "askYesNo").text() == i18n_t("update_no", "ru"), "no")
    _assert(not (yes.windowFlags() & Qt.WindowType.WindowStaysOnTopHint), "yes top")

    note = "Только этот текст."
    info_box = qt_settings.notice_dialog(host, note, "infoDialog")
    error_box = qt_settings.notice_dialog(host, note, "errorDialog")
    _assert(_labels(info_box) == [note], "info body")
    _assert(_labels(error_box) == [note], "error body")
    _assert("http" not in "".join(_labels(error_box)), "error link")

    close_box = qt_settings.close_choice_dialog(host)
    close_box.findChild(QWidget, "closeChoiceTray").click()
    _assert(close_box._choice == "tray", "tray")
    quit_box = qt_settings.close_choice_dialog(host)
    quit_box.findChild(QWidget, "closeChoiceQuit").click()
    _assert(quit_box._choice == "quit", "quit")
    empty_box = qt_settings.close_choice_dialog(host)
    empty_box.reject()
    _assert(empty_box._choice == "", "dismiss close")

    vpn = qt_settings.confirm_vpn_off_dialog(host)
    vpn_body = vpn.findChild(QLabel, "vpnOffBody")
    _assert(vpn_body is not None and vpn_body.text() == i18n_t("vpn_off_confirm", "ru"), "vpn text")
    vpn.findChild(QWidget, "vpnOffQuit").click()
    _assert(vpn._yes is True, "vpn yes")
    vpn_no = qt_settings.confirm_vpn_off_dialog(host)
    vpn_no.reject()
    _assert(vpn_no._yes is False, "vpn no")

    about = qt_settings.about_text()
    _assert(i18n_t("about_qt", "ru") in about, "about qt")
    _assert(qt_settings.version_text() in about, "about version")
    opened: list[str] = []
    real_open_license = qt_settings.open_license
    qt_settings.open_license = lambda path: opened.append(str(path))
    about_box = qt_settings.about_dialog(host, path=_ROOT / "LICENSE")
    about_label = about_box.findChild(QLabel, "aboutBody")
    _assert(about_label is not None and about_label.text() == about, "about dialog")
    about_box.findChild(QWidget, "openLicense").click()
    _assert(opened == [str(_ROOT / "LICENSE")], "open license")

    captured_license: list[str] = []

    def capture_license(url):
        captured_license.append(url.toLocalFile())
        return True

    original_open_url = qt_settings.QDesktopServices.openUrl
    qt_settings.QDesktopServices.openUrl = capture_license
    qt_settings.open_license = real_open_license
    previous_cwd = Path.cwd()
    fake_cwd = Path(tempfile.mkdtemp(prefix="cascade-license-cwd-"))
    try:
        os.chdir(fake_cwd)
        qt_settings.open_license("licenses/lgpl-3.0.txt")
    finally:
        os.chdir(previous_cwd)
        qt_settings.QDesktopServices.openUrl = original_open_url
        try:
            fake_cwd.rmdir()
        except OSError:
            pass
    expected_license = (_ROOT / "licenses" / "lgpl-3.0.txt").resolve()
    _assert(len(captured_license) == 1, "license open")
    opened_license = Path(captured_license[0]).resolve()
    _assert(opened_license == expected_license, "license beside source")
    _assert(expected_license.is_file(), "license file")
    _assert(fake_cwd not in opened_license.parents, "cwd unused")

    captured: dict[str, str] = {}

    def fake_open(*args, **_kwargs):
        captured["caption"] = args[1]
        captured["exe_filter"] = args[3]
        return ("C:/Apps/demo.exe", args[3])

    qt_settings.QFileDialog.getOpenFileName = fake_open
    chosen_exe = qt_settings.ask_exe(host)
    _assert(chosen_exe == "C:/Apps/demo.exe", "exe path")
    _assert(captured["caption"] == i18n_t("exe_dialog", "ru"), "exe title")
    _assert("*.exe" in captured["exe_filter"], "exe filter")

    notes: list[str] = []
    qt_settings.info = lambda text, parent=None: notes.append(text)

    def fake_save(*args, **_kwargs):
        captured["save_caption"] = args[1]
        captured["save_dir"] = args[2]
        return ("", "")

    qt_settings.QFileDialog.getSaveFileName = fake_save
    qt_settings.save_report(host)
    _assert(notes == [], "cancel save")
    _assert(captured["save_dir"].endswith("cascade-report.zip"), "default zip")
    _assert(captured["save_caption"] == i18n_t("save_report", "ru"), "save title")

    def fake_save_path(*args, **_kwargs):
        return ("C:/Temp/cascade-report.zip", "ZIP (*.zip)")

    def boom(_dest: Path) -> Path:
        raise OSError("disk")

    qt_settings.QFileDialog.getSaveFileName = fake_save_path
    qt_settings.write_report_zip = boom
    qt_settings.save_report(host)
    _assert(notes == [i18n_t("save_report_failed", "ru")], "oserror info")

    written: list[Path] = []

    def remember(dest: Path) -> Path:
        written.append(Path(dest))
        return Path(dest)

    notes.clear()
    qt_settings.write_report_zip = remember
    qt_settings.save_report(host)
    _assert(written == [Path("C:/Temp/cascade-report.zip")], "save path")
    _assert(notes == [i18n_t("save_report_done", "ru")], "save done")

    print("qt settings tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
