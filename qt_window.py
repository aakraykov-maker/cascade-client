"""Qt Widgets client window. Replaces the Tk window as the user-facing UI."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QAction, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

import version
from connection import ConnState
from client_log import gui_logger, write_report_zip
from engine import ProfileError, icon_path, parse_profile_text
from i18n import t
from qt_session import QtSession
from qt_theme import app_qss
from qt_widgets import ErrorRow, NavColumn, PasteLine, PowerButton, UndoBar, UpdateBanner
from redact import redact_text
from store import (
    APP_NAME,
    active_profile,
    add_bypass_exe,
    add_profile,
    allows_test_update,
    apply_autostart,
    autostart_approved_first_byte,
    autostart_is_registered,
    autostart_run_command,
    get_language,
    launch_command,
    load_settings,
    remove_bypass_exe,
    remove_profile,
    save_settings,
    set_autostart_run_command,
    set_language,
)
from theme_tokens import MUTED
import update as update_mod
from update import UpdateCheckStatus
import winutil


PAGES = ("home", "servers", "direct", "settings")


def _fmt_bytes(n: int) -> str:
    value = float(max(0, int(n)))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return "0 B"


def _fmt_rate(bps: int) -> str:
    return f"{_fmt_bytes(int(bps))}/s"


def _fmt_timer(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class MainWindow(QMainWindow):
    def __init__(
        self,
        session: QtSession | None = None,
        *,
        start_timers: bool = True,
        apply_os_autostart: bool = True,
        update_checker=None,
        update_applier=None,
    ) -> None:
        super().__init__()
        self.setObjectName("cascade_main")
        self.setWindowTitle(f"{APP_NAME}  ver. {version.APP_VERSION}")
        flags = self.windowFlags()
        self.setWindowFlags(flags & ~Qt.WindowType.WindowStaysOnTopHint)
        self.settings = load_settings()
        self._in_tray = False
        self._quitting = False
        self._disconnect_calls = 0
        self._rtt_on = False
        self._undo_profile: dict | None = None
        self._page = 0
        self._pending_offer = None
        self._update_checked = False
        self._update_checker = update_checker
        self._update_applier = update_applier
        self.session = session or QtSession(self._post)
        self.session.on_changed = self._on_session
        self._build()
        self._build_tray()
        if apply_os_autostart:
            self._apply_autostart_on_launch()
        path = icon_path()
        if path is not None:
            icon = QIcon(str(path))
            self.setWindowIcon(icon)
            self.tray.setIcon(icon)
        self.refresh_all()
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(1000)
        self._stats_timer.timeout.connect(self._tick_stats)
        self._rtt_timer = QTimer(self)
        self._rtt_timer.setInterval(5000)
        self._rtt_timer.timeout.connect(self._tick_rtt)
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(5000)
        self._status_timer.timeout.connect(self._tick_status)
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._tick_clock)
        if start_timers:
            self._clock_timer.start()
            skip_auto = "--after-update" in sys.argv
            if (
                self.settings.get("autoconnect")
                and active_profile(self.settings)
                and not skip_auto
            ):
                QTimer.singleShot(400, self._autoconnect)
            QTimer.singleShot(2500, self._startup_update_check)

    def _post(self, fn) -> None:
        QTimer.singleShot(0, fn)

    def _build(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        self.banner = UpdateBanner()
        self.banner.accepted.connect(self._accept_update)
        outer.addWidget(self.banner)
        body = QHBoxLayout()
        self.nav = NavColumn()
        self.nav.changed.connect(self.show_page)
        self.stack = QStackedWidget()
        self.stack.setObjectName("page_stack")
        self.page_home = self._home_page()
        self.page_servers = self._servers_page()
        self.page_direct = self._direct_page()
        self.page_settings = self._settings_page()
        self.page_home.setObjectName("page_home")
        self.page_servers.setObjectName("page_servers")
        self.page_direct.setObjectName("page_direct")
        self.page_settings.setObjectName("page_settings")
        self.stack.addWidget(self.page_home)
        self.stack.addWidget(self.page_servers)
        self.stack.addWidget(self.page_direct)
        self.stack.addWidget(self.page_settings)
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)
        self.error_row = ErrorRow()
        outer.addWidget(self.error_row)
        self.undo_bar = UndoBar()
        self.undo_bar.undone.connect(self._undo_delete)
        outer.addWidget(self.undo_bar)
        self.resize(860, 560)

    def _home_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.status_label = QLabel(t("status_off", get_language()))
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.server_label = QLabel("")
        self.server_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.server_label.setObjectName("muted")
        self.power = PowerButton()
        self.power.clicked.connect(self.on_power)
        hold = QHBoxLayout()
        hold.addStretch(1)
        hold.addWidget(self.power)
        hold.addStretch(1)
        self.down_label = QLabel(f"{t('speed_down', get_language())} 0 B/s")
        self.up_label = QLabel(f"{t('speed_up', get_language())} 0 B/s")
        self.bytes_label = QLabel(f"{t('session_bytes', get_language())}: 0 B / 0 B")
        self.timer_label = QLabel("00:00")
        for lab in (self.down_label, self.up_label, self.bytes_label, self.timer_label):
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addStretch(1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.server_label)
        layout.addLayout(hold)
        layout.addWidget(self.down_label)
        layout.addWidget(self.up_label)
        layout.addWidget(self.bytes_label)
        layout.addWidget(self.timer_label)
        layout.addStretch(1)
        return page

    def _servers_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        self.paste = PasteLine()
        self.paste.pasted.connect(self._try_add_link)
        add_btn = QPushButton("+")
        add_btn.setObjectName("add_server")
        add_btn.setFixedWidth(40)
        add_btn.clicked.connect(self._try_add_link)
        row.addWidget(self.paste, 1)
        row.addWidget(add_btn)
        layout.addLayout(row)
        self.server_list = QListWidget()
        self.server_list.itemSelectionChanged.connect(self._select_server)
        layout.addWidget(self.server_list, 1)
        del_btn = QPushButton(t("delete_config", get_language()))
        del_btn.setObjectName("delete_server")
        del_btn.clicked.connect(self._confirm_delete)
        layout.addWidget(del_btn)
        return page

    def _direct_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = QLabel(t("bypass_hint", get_language()))
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        layout.addWidget(hint)
        self.bypass_list = QListWidget()
        layout.addWidget(self.bypass_list, 1)
        self.running_list = QListWidget()
        self.running_list.setObjectName("running_list")
        layout.addWidget(QLabel(t("add_running", get_language())))
        layout.addWidget(self.running_list, 1)
        btns = QHBoxLayout()
        pick = QPushButton(t("add_program", get_language()))
        pick.clicked.connect(self._pick_exe)
        from_run = QPushButton(t("add_running", get_language()))
        from_run.setObjectName("add_running_btn")
        from_run.clicked.connect(self._add_running)
        remove = QPushButton(t("remove", get_language()))
        remove.clicked.connect(self._remove_bypass)
        btns.addWidget(pick)
        btns.addWidget(from_run)
        btns.addWidget(remove)
        layout.addLayout(btns)
        self.lan_box = QCheckBox(t("lan_direct", get_language()))
        self.lan_box.setObjectName("lan_direct")
        self.lan_box.setChecked(bool(self.settings.get("lan_direct", False)))
        self.lan_box.toggled.connect(self._on_lan)
        lan_hint = QLabel(t("lan_direct_hint", get_language()))
        lan_hint.setWordWrap(True)
        lan_hint.setObjectName("muted")
        layout.addWidget(self.lan_box)
        layout.addWidget(lan_hint)
        return page

    def _settings_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.autostart_box = QCheckBox(t("autostart", get_language()))
        self.autostart_box.setChecked(bool(self.settings.get("autostart", True)))
        self.autostart_box.toggled.connect(self._on_autostart)
        auto_h = QLabel(t("autostart_hint", get_language()))
        auto_h.setObjectName("muted")
        self.autoconnect_box = QCheckBox(t("autoconnect", get_language()))
        self.autoconnect_box.setChecked(bool(self.settings.get("autoconnect", True)))
        self.autoconnect_box.toggled.connect(self._on_autoconnect)
        ac_h = QLabel(t("autoconnect_hint", get_language()))
        ac_h.setObjectName("muted")
        self.lang_box = QCheckBox(t("language_hint", get_language()))
        self.lang_box.setChecked(get_language() == "en")
        self.lang_box.toggled.connect(self._on_lang)
        check = QPushButton(t("check_updates", get_language()))
        check.setObjectName("check_updates")
        check.clicked.connect(self._check_updates)
        report = QPushButton(t("save_report", get_language()))
        report.clicked.connect(self._save_report)
        layout.addWidget(self.autostart_box)
        layout.addWidget(auto_h)
        layout.addWidget(self.autoconnect_box)
        layout.addWidget(ac_h)
        layout.addWidget(self.lang_box)
        layout.addWidget(check)
        layout.addWidget(report)
        layout.addStretch(1)
        note = QLabel("")
        note.setStyleSheet(f"color: {MUTED};")
        layout.addWidget(note)
        return page

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        self.tray.setObjectName("tray")
        self.tray_menu = QMenu()
        self.act_open = QAction(t("tray_open", get_language()), self)
        self.act_toggle = QAction(t("tray_connect", get_language()), self)
        self.act_quit = QAction(t("close_quit", get_language()), self)
        self.act_open.triggered.connect(self.restore_from_tray)
        self.act_toggle.triggered.connect(self.on_power)
        self.act_quit.triggered.connect(self.quit_from_tray)
        self.tray_menu.addAction(self.act_open)
        self.tray_menu.addAction(self.act_toggle)
        self.tray_menu.addAction(self.act_quit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        self._sync_tray()

    def tray_labels(self) -> list[str]:
        return [self.act_open.text(), self.act_toggle.text(), self.act_quit.text()]

    def _tray_activated(self, reason) -> None:
        if reason in {
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        }:
            self.restore_from_tray()

    def show_page(self, index: int) -> None:
        self._page = int(index)
        self.stack.setCurrentIndex(self._page)
        self.nav.set_index(self._page)
        if PAGES[self._page] == "servers":
            self._start_rtt()
            self._fill_servers()
        else:
            self._stop_rtt()
        if PAGES[self._page] == "direct":
            self._fill_running()

    def current_page(self) -> str:
        return PAGES[self.stack.currentIndex()]

    def on_power(self) -> None:
        self.session.toggle(self.settings)

    def _autoconnect(self) -> None:
        self.session.connect(self.settings)

    def _on_session(self) -> None:
        mode = "off"
        if self.session.conn is ConnState.CONNECTING:
            mode = "connecting"
        elif self.session.conn is ConnState.CONNECTED:
            mode = "on"
        self.power.set_mode(mode)
        lang = get_language()
        if mode == "on":
            self.status_label.setText(t("status_on", lang))
            self._stats_timer.start()
            self._status_timer.start()
        elif mode == "connecting":
            self.status_label.setText(t("status_connecting", lang))
            self._stats_timer.stop()
            self._status_timer.stop()
        else:
            self.status_label.setText(t("status_off", lang))
            self._stats_timer.stop()
            self._status_timer.stop()
            self.down_label.setText(f"{t('speed_down', lang)} 0 B/s")
            self.up_label.setText(f"{t('speed_up', lang)} 0 B/s")
        if self.session.last_error:
            self.error_row.show_error(
                self.session.last_error,
                redact_text(self.session.last_error_detail or self.session.last_error),
            )
        else:
            self.error_row.clear()
        item = active_profile(self.settings)
        self.server_label.setText(str(item.get("name") or "") if item else "")
        self._sync_tray()

    def _sync_tray(self) -> None:
        lang = get_language()
        if self.session.connected():
            self.act_toggle.setText(t("tray_disconnect", lang))
        else:
            self.act_toggle.setText(t("tray_connect", lang))
        self.tray.setToolTip(self._tray_tip())

    def _tray_tip(self) -> str:
        lang = get_language()
        if self.session.connected():
            state = t("status_on", lang)
        elif self.session.connecting():
            state = t("status_connecting", lang)
        else:
            state = t("status_off", lang)
        item = active_profile(self.settings)
        name = str(item.get("name") or "") if item else ""
        elapsed = ""
        if self.session.connected() and self.session.connected_since:
            elapsed = _fmt_timer(time.time() - self.session.connected_since)
        return " · ".join(part for part in (state, name, elapsed) if part)

    def _tick_clock(self) -> None:
        if self.session.connected() and self.session.connected_since:
            self.timer_label.setText(_fmt_timer(time.time() - self.session.connected_since))
        else:
            self.timer_label.setText("00:00")
        self.tray.setToolTip(self._tray_tip())

    def _tick_stats(self) -> None:
        if not self.session.connected():
            return
        data = self.session.stats()
        down = int(data.get("down_bps") or 0)
        up = int(data.get("up_bps") or 0)
        dt = int(data.get("down_total") or 0)
        ut = int(data.get("up_total") or 0)
        lang = get_language()
        self.down_label.setText(f"{t('speed_down', lang)} {_fmt_rate(down)}")
        self.up_label.setText(f"{t('speed_up', lang)} {_fmt_rate(up)}")
        self.bytes_label.setText(
            f"{t('session_bytes', lang)}: {_fmt_bytes(dt)} / {_fmt_bytes(ut)}"
        )

    def _tick_status(self) -> None:
        self.session.poll_status()

    def _start_rtt(self) -> None:
        self._rtt_on = True
        if not self._rtt_timer.isActive():
            self._rtt_timer.start()
        self._tick_rtt()

    def _stop_rtt(self) -> None:
        self._rtt_on = False
        self._rtt_timer.stop()

    def rtt_running(self) -> bool:
        return self._rtt_on and self._rtt_timer.isActive()

    def _tick_rtt(self) -> None:
        if not self._rtt_on or self.current_page() != "servers":
            return
        rows = []
        for item in self.settings.get("profiles") or []:
            if not isinstance(item, dict):
                continue
            rows.append(item)

        def work(profiles: list) -> None:
            results: dict[str, str] = {}
            lang = get_language()
            for item in profiles:
                pid = str(item.get("id") or "")
                try:
                    profile = parse_profile_text(str(item.get("body") or ""))
                    ms = self.session.rtt_ms(profile.host, int(profile.port))
                except Exception as exc:
                    gui_logger().error(
                        "rtt measure failed: %s",
                        redact_text(f"{type(exc).__name__}: {exc}"),
                    )
                    ms = None
                results[pid] = f"{ms} ms" if ms is not None else t("ping_fail", lang)
            self._post(lambda: self._apply_rtt(results))

        threading.Thread(target=work, args=(rows,), daemon=True).start()

    def _apply_rtt(self, results: dict[str, str]) -> None:
        if not self._rtt_on:
            return
        self._fill_servers(results)

    def _fill_servers(self, rtt: dict[str, str] | None = None) -> None:
        rtt = rtt or {}
        active = str(self.settings.get("active_id") or "")
        self.server_list.blockSignals(True)
        try:
            self.server_list.clear()
            for item in self.settings.get("profiles") or []:
                if not isinstance(item, dict):
                    continue
                pid = str(item.get("id") or "")
                name = str(item.get("name") or "")
                ping = rtt.get(pid, "")
                mark = "● " if pid == active else "○ "
                text = f"{mark}{name}"
                if ping:
                    text = f"{text}   {ping}"
                row = QListWidgetItem(text)
                row.setData(Qt.ItemDataRole.UserRole, pid)
                self.server_list.addItem(row)
                if pid == active:
                    row.setSelected(True)
        finally:
            self.server_list.blockSignals(False)

    def _try_add_link(self, _text: str = "") -> None:
        raw = self.paste.text().strip()
        if not raw:
            return
        try:
            profile = parse_profile_text(raw)
        except ProfileError as exc:
            self.error_row.show_error(str(exc), redact_text(str(exc)))
            return
        add_profile(self.settings, profile.remark, raw)
        self.settings = load_settings()
        self.paste.clear()
        self.refresh_all()

    def _select_server(self) -> None:
        items = self.server_list.selectedItems()
        if not items:
            return
        pid = str(items[0].data(Qt.ItemDataRole.UserRole) or "")
        if not pid:
            return
        if str(self.settings.get("active_id") or "") == pid:
            return
        self.settings["active_id"] = pid
        save_settings(self.settings)
        self.refresh_all()

    def _confirm_delete(self) -> None:
        items = self.server_list.selectedItems()
        if not items:
            return
        pid = str(items[0].data(Qt.ItemDataRole.UserRole) or "")
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setText(t("confirm_delete", get_language()))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        self.delete_pid_confirmed(pid)

    def delete_pid_confirmed(self, pid: str) -> None:
        snapshot = None
        for item in self.settings.get("profiles") or []:
            if str(item.get("id") or "") == pid:
                snapshot = dict(item)
                break
        if snapshot is None:
            return
        self._undo_profile = snapshot
        remove_profile(self.settings, pid)
        self.settings = load_settings()
        self.refresh_all()
        self.undo_bar.label.setText(t("undo", get_language()))
        self.undo_bar.show()

    def _undo_delete(self) -> None:
        item = self._undo_profile
        self._undo_profile = None
        self.undo_bar.hide()
        if not item:
            return
        profiles = list(self.settings.get("profiles") or [])
        profiles.append(item)
        self.settings["profiles"] = profiles
        self.settings["active_id"] = str(item.get("id") or "")
        save_settings(self.settings)
        self.settings = load_settings()
        self.refresh_all()

    def _fill_bypass(self) -> None:
        self.bypass_list.clear()
        for item in self.settings.get("bypass_exes") or []:
            path = item.get("path") if isinstance(item, dict) else str(item)
            if path:
                row = QListWidgetItem(str(path))
                self.bypass_list.addItem(row)

    def _fill_running(self) -> None:
        self.running_list.clear()
        for path in winutil.list_running_exe_paths():
            row = QListWidgetItem(path.name)
            row.setData(Qt.ItemDataRole.UserRole, str(path))
            self.running_list.addItem(row)

    def _pick_exe(self) -> None:
        path, _ok = QFileDialog.getOpenFileName(
            self, t("exe_dialog", get_language()), "", "*.exe"
        )
        if path:
            self._add_bypass_path(path)

    def _add_running(self) -> None:
        items = self.running_list.selectedItems()
        if not items:
            return
        path = str(items[0].data(Qt.ItemDataRole.UserRole) or "")
        if path:
            self._add_bypass_path(path)

    def _add_bypass_path(self, path: str) -> None:
        try:
            add_bypass_exe(self.settings, path)
        except ValueError as exc:
            self.error_row.show_error(str(exc), redact_text(str(exc)))
            return
        self.settings = load_settings()
        self._fill_bypass()

    def _remove_bypass(self) -> None:
        items = self.bypass_list.selectedItems()
        if not items:
            return
        remove_bypass_exe(self.settings, items[0].text())
        self.settings = load_settings()
        self._fill_bypass()

    def _on_lan(self, checked: bool) -> None:
        self.settings["lan_direct"] = bool(checked)
        save_settings(self.settings)

    def _on_autostart(self, checked: bool) -> None:
        self.settings["autostart"] = bool(checked)
        save_settings(self.settings)
        apply_autostart(bool(checked))

    def _on_autoconnect(self, checked: bool) -> None:
        self.settings["autoconnect"] = bool(checked)
        save_settings(self.settings)

    def _on_lang(self, checked: bool) -> None:
        set_language("en" if checked else "ru")
        self.settings = load_settings()

    def _apply_autostart_on_launch(self) -> None:
        if bool(self.settings.get("autostart", True)):
            approved = autostart_approved_first_byte()
            if approved is None:
                apply_autostart(True)
            elif approved == 0x02:
                wanted = launch_command()
                if autostart_run_command() != wanted:
                    set_autostart_run_command(wanted)
        elif autostart_is_registered():
            apply_autostart(False)

    def _install_dir(self) -> Path:
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve().parent
        root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        return root / "Programs" / "Cascade"

    def _startup_update_check(self) -> None:
        if self._update_checked:
            return
        self._run_update_check(auto_apply=True, manual=False)

    def _check_updates(self) -> None:
        self._run_update_check(auto_apply=False, manual=True)

    def _run_update_check(self, *, auto_apply: bool, manual: bool) -> None:
        def work() -> None:
            try:
                if self._update_checker is not None:
                    status = self._update_checker()
                else:
                    status = update_mod.check_for_update_status(
                        version.APP_VERSION,
                        allow_test=allows_test_update(active_profile(self.settings)),
                    )
            except Exception as exc:
                gui_logger().error(
                    "update check failed: %s",
                    redact_text(f"{type(exc).__name__}: {exc}"),
                )
                status = UpdateCheckStatus(None, failed=True)
            self._post(lambda: self._finish_update_check(status, auto_apply=auto_apply, manual=manual))

        threading.Thread(target=work, daemon=True).start()

    def _finish_update_check(self, status, *, auto_apply: bool, manual: bool) -> None:
        offer = getattr(status, "offer", None)
        failed = bool(getattr(status, "failed", False))
        if offer is None:
            if not manual:
                self._update_checked = True
                return
            if failed:
                self.error_row.show_error(
                    t("update_check_failed", get_language()),
                    t("update_check_failed", get_language()),
                )
                return
            self.error_row.show_error(
                t("update_none", get_language()), t("update_none", get_language())
            )
            return
        if not version.is_newer(str(getattr(offer, "version", "")), version.APP_VERSION):
            if not manual:
                self._update_checked = True
            return
        self._pending_offer = offer
        self._update_checked = True
        if auto_apply:
            self._begin_update_apply(offer)
            return
        self.banner.show_offer()

    def show_update_banner(self) -> None:
        self.banner.show_offer()

    def _accept_update(self) -> None:
        offer = self._pending_offer
        if offer is None:
            self.banner.hide()
            return
        self._begin_update_apply(offer)

    def _begin_update_apply(self, offer) -> None:
        self.banner.show_installing()
        if self._update_applier is not None:
            self._update_applier(offer)
            return

        def work() -> None:
            try:
                def on_stage(name: str, done: int, total: int) -> None:
                    self._post(lambda n=name: self._on_update_stage(n))

                update_mod.apply_update(
                    offer,
                    self._install_dir(),
                    on_stage=on_stage,
                    allow_test=allows_test_update(active_profile(self.settings)),
                )
            except Exception as exc:
                gui_logger().error(
                    "update apply failed: %s",
                    redact_text(f"{type(exc).__name__}: {exc}"),
                )
                self._post(self._update_apply_failed)

        threading.Thread(target=work, daemon=True).start()

    def _on_update_stage(self, name: str) -> None:
        labels = {
            "download": t("update_stage_download", get_language()),
            "verify": t("update_stage_verify", get_language()),
            "install": t("update_stage_install", get_language()),
            "restart": t("update_stage_restart", get_language()),
        }
        self.banner.label.setText(labels.get(name) or t("update_installing", get_language()))
        self.banner.show()
        if name == "restart":
            self._update_apply_takeover()

    def _update_apply_failed(self) -> None:
        self.banner.hide()
        self.error_row.show_error(
            t("update_check_failed", get_language()),
            t("update_check_failed", get_language()),
        )

    def _update_apply_takeover(self) -> None:
        self._quitting = True
        if self.session.connected() or self.session.connecting():
            self.session.disconnect()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _save_report(self) -> None:
        path, _ok = QFileDialog.getSaveFileName(self, t("save_report", get_language()), "", "*.zip")
        if not path:
            return
        write_report_zip(Path(path))

    def refresh_all(self) -> None:
        self._fill_servers()
        self._fill_bypass()
        item = active_profile(self.settings)
        self.server_label.setText(str(item.get("name") or "") if item else "")
        self._sync_tray()

    def hide_to_tray(self) -> None:
        self._in_tray = True
        self.hide()
        self.tray.show()

    def restore_from_tray(self) -> None:
        self._in_tray = False
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_from_tray(self) -> None:
        self._quitting = True
        self._disconnect_calls += 1
        if self.session.connected() or self.session.connecting():
            self.session.disconnect()
        QApplication.instance().quit()

    def closeEvent(self, event) -> None:
        if self._quitting:
            event.accept()
            return
        event.ignore()
        self.hide_to_tray()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            if self.windowState() & Qt.WindowState.WindowMinimized:
                self._in_tray = False

    def is_always_on_top(self) -> bool:
        return bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)


def run_client() -> int:
    winutil.enable_taskbar_icon()
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(app_qss())
    win = MainWindow()
    win.show()
    return int(app.exec())
