"""Four-tab window. UiPort calls go to the pages that already implement them."""

from __future__ import annotations

import sys

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStyle,
    QStyleOptionTab,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import update_flow
import version
from connection import format_session_line, format_speed_line
from i18n import t as i18n_t
from qt_direct import DirectPage
from qt_icons import icon
from qt_flags import Flag, TextValue
from qt_home import HomePage
from qt_servers import ServersPage
from qt_settings import (
    SettingsPage,
    UpdateOverlay,
    ask_close_choice as ask_close_choice_dialog,
    ask_exe as ask_exe_dialog,
    ask_update_offer as ask_update_offer_dialog,
    ask_yes as ask_yes_dialog,
    confirm_vpn_off as confirm_vpn_off_dialog,
    info as show_info,
    save_report as save_report_dialog,
)
from qt_tokens import TOKENS, apply_dark_titlebar, qss, ui_font
from store import APP_NAME, get_language, save_settings

_CONNECT_STATES = frozenset({"off", "on", "connecting", "stopping", "switching"})
_TAB_KEYS = ("nav_home", "nav_servers", "nav_direct", "nav_settings")
_TAB_ICONS = ("home", "server", "arrow-right-left", "settings")
_WINDOW_W = 400
_WINDOW_H = 640
_WINDOW_MIN_W = 380
_WINDOW_MIN_H = 600
_TAB_FONT_FULL = 14
_TAB_FONT_STEPS = (14, 12, 11, 10)
_TAB_ICON_PX = 16


def _t(key: str) -> str:
    return i18n_t(key, get_language())


def _version_text() -> str:
    return f"ver. {version.APP_VERSION}"


def _nav_label(key: str) -> str:
    text = _t(key)
    if key not in {"nav_home", "nav_settings"}:
        return text
    parts = text.split()
    if len(parts) > 1 and not parts[0].isalnum():
        return " ".join(parts[1:])
    return text


def _geometry_pair(raw: object) -> tuple[int, int] | None:
    """Saved width and height. Missing or undersized values are ignored."""
    if not isinstance(raw, dict):
        return None
    try:
        width = int(raw["w"])
        height = int(raw["h"])
    except (KeyError, TypeError, ValueError):
        return None
    if width < _WINDOW_MIN_W or height < _WINDOW_MIN_H:
        return None
    if width > 4000 or height > 4000:
        return None
    return width, height


def _chip_style() -> str:
    return (
        "QLabel {"
        f"background-color: {TOKENS['raised']};"
        f"color: {TOKENS['muted']};"
        "border: none;"
        "border-radius: 999px;"
        "padding: 2px 10px;"
        "font-size: 12px;"
        "}"
    )


def _inline_style() -> str:
    return (
        "QWidget#inlineError { background: transparent; }"
        "QLabel#inlineErrorText {"
        f"color: {TOKENS['negative']};"
        "background: transparent;"
        "font-size: 14px;"
        "}"
        "QLabel#inlineErrorDetail {"
        f"color: {TOKENS['muted']};"
        "background: transparent;"
        "font-size: 14px;"
        "}"
        "QPushButton {"
        "background: transparent;"
        f"color: {TOKENS['text']};"
        "border: none;"
        "border-radius: 10px;"
        "padding: 4px 8px;"
        "min-height: 28px;"
        "font-size: 14px;"
        "}"
        "QPushButton:focus {"
        f"border: 1px solid {TOKENS['focus']};"
        "}"
        "QPushButton:pressed {"
        f"background: {TOKENS['active']};"
        "}"
    )


class InlineError(QWidget):
    """The former error dialog, as a disclosure on the current screen."""

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner)
        self._owner = owner
        self.setObjectName("inlineError")
        self.setStyleSheet(_inline_style())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(4)
        self.summary = QLabel(self)
        self.summary.setObjectName("inlineErrorText")
        self.summary.setWordWrap(True)
        self.summary.setFont(ui_font(14))
        self.detail = QLabel(self)
        self.detail.setObjectName("inlineErrorDetail")
        self.detail.setWordWrap(True)
        self.detail.setFont(ui_font(14))
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail.hide()
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.more = QPushButton(self)
        self.more.setObjectName("inlineErrorMore")
        self.save = QPushButton(self)
        self.save.setObjectName("inlineErrorSave")
        for button in (self.more, self.save):
            button.setAutoDefault(False)
            button.setDefault(False)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setFont(ui_font(14))
        self.more.clicked.connect(self._toggle)
        self.save.clicked.connect(self._save)
        row.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        row.addWidget(self.save, 0, Qt.AlignmentFlag.AlignLeft)
        row.addStretch(1)
        layout.addWidget(self.summary)
        layout.addLayout(row)
        layout.addWidget(self.detail)
        self.retranslate()
        self.hide()

    def show_problem(self, summary: str, detail: str) -> None:
        shown = detail.strip() or summary
        self.summary.setText(summary)
        self.summary.setAccessibleName(summary)
        self.summary.show()
        self.detail.setText(shown)
        self.detail.setAccessibleName(shown)
        self.detail.hide()
        self.retranslate()
        self.show()

    def clear(self) -> None:
        self.summary.clear()
        self.detail.clear()
        self.detail.hide()
        self.summary.show()
        self.hide()

    def retranslate(self) -> None:
        more = _t("error_more")
        save = _t("save_report")
        self.more.setText(more)
        self.more.setAccessibleName(more)
        self.save.setText(save)
        self.save.setAccessibleName(save)

    def _toggle(self) -> None:
        opening = self.detail.isHidden()
        self.detail.setVisible(opening)
        if self.summary.text() == self.detail.text():
            self.summary.setVisible(not opening)

    def _save(self) -> None:
        save = getattr(self._owner, "_on_save_report", None)
        if callable(save):
            save()


def _host_widget(host: QObject) -> QWidget:
    wrapped = getattr(host, "widget", None)
    if isinstance(wrapped, QWidget):
        return wrapped
    if isinstance(host, QWidget):
        return host
    raise TypeError("host must be a QWidget or QtWindowHost")


def _write_check(box: QCheckBox, value: bool) -> None:
    checked = bool(value)
    if box.isChecked() == checked:
        return
    box.blockSignals(True)
    box.setChecked(checked)
    box.unblockSignals()


class EqualTabBar(QTabBar):
    """Four equal tabs. A narrow share drops the icon and padding, then the type size."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("mainTabBar")
        self.setDocumentMode(True)
        self.setExpanding(True)
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideRight)
        self.setDrawBase(False)
        self.setFont(ui_font(_TAB_FONT_FULL))
        self._fit_key: tuple[int, tuple[str, ...]] | None = None
        self._applying = False

    def tabSizeHint(self, index: int) -> QSize:
        hint = QTabBar.tabSizeHint(self, index)
        count = self.count()
        if count <= 0 or self.width() <= 0:
            return hint
        base = self.width() // count
        extra = self.width() % count
        hint.setWidth(base + (1 if index < extra else 0))
        return hint

    def minimumTabSizeHint(self, index: int) -> QSize:
        hint = QTabBar.minimumTabSizeHint(self, index)
        hint.setWidth(1)
        return hint

    def tabInserted(self, index: int) -> None:
        super().tabInserted(index)
        self._fit_key = None
        self._apply_fit()

    def tabRemoved(self, index: int) -> None:
        super().tabRemoved(index)
        self._fit_key = None
        self._apply_fit()

    def refresh_fit(self) -> None:
        """Remeasure labels after a language change."""
        self._fit_key = None
        self._apply_fit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_fit()

    def _apply_fit(self) -> None:
        count = self.count()
        if self._applying or count <= 0 or self.width() <= 0:
            return
        labels = tuple(self.tabText(index) for index in range(count))
        key = (self.width(), labels)
        if key == self._fit_key:
            return
        self._applying = True
        try:
            self._install(_TAB_FONT_FULL, compact=False)
            if self._labels_fit():
                self._fit_key = key
                return
            for px in _TAB_FONT_STEPS:
                self._install(px, compact=True)
                if self._labels_fit():
                    self._fit_key = key
                    return
            self._install(_TAB_FONT_STEPS[-1], compact=True)
            self._fit_key = key
        finally:
            self._applying = False

    def _install(self, px: int, *, compact: bool) -> None:
        if compact:
            sheet = (
                f"QTabBar {{ font-size: {px}px; }}"
                f"QTabBar::tab {{ padding: 0 0px; font-size: {px}px; }}"
            )
            icon = QSize(0, 0)
        else:
            sheet = ""
            icon = QSize(_TAB_ICON_PX, _TAB_ICON_PX)
        if self.styleSheet() != sheet:
            self.setStyleSheet(sheet)
        if self.iconSize() != icon:
            self.setIconSize(icon)
        if self.font().pixelSize() != px:
            self.setFont(ui_font(px))

    def _labels_fit(self) -> bool:
        metrics = self.fontMetrics()
        for index in range(self.count()):
            option = QStyleOptionTab()
            self.initStyleOption(option, index)
            rect = self.style().subElementRect(QStyle.SubElement.SE_TabBarTabText, option, self)
            text = self.tabText(index)
            shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, rect.width()))
            if shown != text:
                return False
        return True


class CascadeQtUI(QWidget):
    """Shell around home, servers, direct, and settings."""

    def __init__(self, host: QObject, controller: object, *, skip_update: bool = False) -> None:
        window = _host_widget(host)
        super().__init__(window)
        self.controller = controller
        self._host = host
        self._window = window
        self._screen_bound = False
        self._applying_titlebar = False
        self._update_checked = False
        self._connect_state = "off"
        self._detail_kind = ""
        self._traffic_numbers: tuple[int, int, int, int, int] | None = None

        self.autostart_var = Flag(True)
        self.autoconnect_var = Flag(True)
        self.lan_direct_var = Flag(False)
        self.detail_var = TextValue("")

        self.setObjectName("cascadeShell")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFont(ui_font(14))
        self.setStyleSheet(qss())
        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.timeout.connect(self._store_window_size)

        self.home = HomePage(controller, self)
        self.servers = ServersPage(controller, self)
        self.direct = DirectPage(controller, self, lan_flag=self.lan_direct_var)
        self.settings_page = SettingsPage(
            controller,
            self.retranslate,
            self,
            on_check_updates=self._on_check_updates,
            on_save_report=self._on_save_report,
            license_path="licenses/lgpl-3.0.txt",
        )
        self._bind_flags()

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("mainTabs")
        self.tabs.setTabBar(EqualTabBar(self.tabs))
        self.tabs.setDocumentMode(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setUsesScrollButtons(False)
        pages = (self.home, self.servers, self.direct, self.settings_page)
        for page, key in zip(pages, _TAB_KEYS, strict=True):
            self.tabs.addTab(page, _nav_label(key))
        self.tabs.currentChanged.connect(self._sync_tab_order)

        self._header = QWidget(self)
        self._header.setObjectName("shellHeader")
        header_row = QHBoxLayout(self._header)
        header_row.setContentsMargins(16, 8, 16, 4)
        header_row.setSpacing(0)
        header_row.addStretch(1)
        self.update_chip = QLabel(self._header)
        self.update_chip.setObjectName("updateChip")
        self.update_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.update_chip.setFont(ui_font(12))
        self.update_chip.setStyleSheet(_chip_style())
        self.update_chip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        header_row.addWidget(self.update_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self._paint_update_chip()
        self.update_chip.hide()
        self._header.hide()
        self._inline = InlineError(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._header)
        layout.addWidget(self._inline)
        layout.addWidget(self.tabs)
        self._overlay = UpdateOverlay(self)

        outer = window.layout()
        if outer is None:
            outer = QVBoxLayout(window)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.setSpacing(0)
        outer.addWidget(self)

        window.setWindowTitle(f"{APP_NAME}  {_version_text()}")
        window.setAccessibleName(APP_NAME)
        window.setMinimumSize(_WINDOW_MIN_W, _WINDOW_MIN_H)
        settings = getattr(controller, "settings", None)
        saved = _geometry_pair(settings.get("geometry")) if isinstance(settings, dict) else None
        width, height = saved if saved is not None else (_WINDOW_W, _WINDOW_H)
        window.resize(width, height)
        window.installEventFilter(self)
        self._sync_tab_order()
        if window.isVisible():
            self._watch_screen()
            self._apply_titlebar()
        if not skip_update and "--selftest" not in sys.argv:
            QTimer.singleShot(2500, self._check_update_on_startup)

    def _bind_flags(self) -> None:
        self.autostart_var.bind(
            self.settings_page.autostart.isChecked,
            lambda value: _write_check(self.settings_page.autostart, value),
        )
        self.autoconnect_var.bind(
            self.settings_page.autoconnect.isChecked,
            lambda value: _write_check(self.settings_page.autoconnect, value),
        )
        lan_box = self.direct.findChild(QCheckBox, "lanDirect")
        if lan_box is None:
            raise RuntimeError("DirectPage is missing lanDirect")
        self.lan_direct_var.bind(lan_box.isChecked, self.direct.set_lan_direct)

    def _sync_tab_order(self, _index: int = 0) -> None:
        bar = self.tabs.tabBar()
        first = self._first_control()
        if self._inline.isVisible():
            QWidget.setTabOrder(self.home.power, self._inline.more)
            QWidget.setTabOrder(self._inline.more, self._inline.save)
            QWidget.setTabOrder(self._inline.save, bar)
        else:
            QWidget.setTabOrder(self.home.power, bar)
        QWidget.setTabOrder(bar, first)
        self._paint_tabs()

    def _first_control(self) -> QWidget:
        page = self.tabs.currentWidget()
        if page is self.home:
            return self.home.power
        if page is self.servers:
            return self.servers.addProfile
        if page is self.direct:
            button = self.direct.findChild(QWidget, "bypassPrograms")
            if button is not None:
                return button
            return self.direct
        return self.settings_page.autostart

    def retranslate(self) -> None:
        for index, key in enumerate(_TAB_KEYS):
            self.tabs.setTabText(index, _nav_label(key))
        self.home.retranslate()
        self.servers.retranslate()
        self.direct.retranslate()
        self.settings_page.retranslate()
        self._paint_update_chip()
        self._inline.retranslate()
        self._sync_tray()
        bar = self.tabs.tabBar()
        if isinstance(bar, EqualTabBar):
            bar.refresh_fit()
        numbers = self._traffic_numbers
        if numbers is not None:
            self.set_traffic_values(*numbers)
        self._sync_tab_order()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._watch_screen()
        self._apply_titlebar()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._window and event.type() in {
            QEvent.Type.Show,
            QEvent.Type.ScreenChangeInternal,
        }:
            self._watch_screen()
            self._apply_titlebar()
        if watched is self._window and event.type() == QEvent.Type.Resize:
            self._queue_window_size()
        if watched is self._window and event.type() == QEvent.Type.Hide:
            self._store_window_size()
        return False

    def _paint_tabs(self) -> None:
        current = self.tabs.currentIndex()
        for index, name in enumerate(_TAB_ICONS):
            color = TOKENS["text"] if index == current else TOKENS["muted"]
            self.tabs.setTabIcon(index, icon(name, color))

    def _queue_window_size(self) -> None:
        # Fakes used by unit tests must not write the real settings file.
        if type(self.controller).__name__ != "Controller":
            return
        self._geometry_timer.start(400)

    def _store_window_size(self) -> None:
        self._geometry_timer.stop()
        if type(self.controller).__name__ != "Controller":
            return
        settings = getattr(self.controller, "settings", None)
        if not isinstance(settings, dict):
            return
        size = self._window.size()
        width = int(size.width())
        height = int(size.height())
        if width < _WINDOW_MIN_W or height < _WINDOW_MIN_H:
            return
        current = settings.get("geometry")
        if isinstance(current, dict) and current.get("w") == width and current.get("h") == height:
            return
        settings["geometry"] = {"w": width, "h": height}
        save_settings(settings)

    def _watch_screen(self) -> None:
        if self._screen_bound:
            return
        handle = self._window.windowHandle()
        if handle is None:
            return
        handle.screenChanged.connect(self._apply_titlebar)
        self._screen_bound = True

    def _apply_titlebar(self, _screen: object = None) -> None:
        if self._applying_titlebar:
            return
        self._applying_titlebar = True
        try:
            apply_dark_titlebar(int(self._window.winId()))
        finally:
            self._applying_titlebar = False

    def _post(self, callback) -> None:
        post = getattr(self.controller, "_post_ui", None)
        if post is not None:
            post(callback)
            return
        QTimer.singleShot(0, callback)

    def _check_update_on_startup(self) -> None:
        if self._update_checked:
            return
        self._run_update_check(manual=False)

    def _on_check_updates(self) -> None:
        self._run_update_check(manual=True)

    def _note_settings_update(self, state: str) -> None:
        note = getattr(self.settings_page, "note_update", None)
        if callable(note):
            note(state)

    def _paint_update_chip(self) -> None:
        text = _t("update_chip")
        self.update_chip.setText(text)
        self.update_chip.setAccessibleName(text)
        self.update_chip.setToolTip(_t("update_none"))

    def _set_update_chip(self, visible: bool) -> None:
        self._paint_update_chip()
        self.update_chip.setVisible(visible)
        self._header.setVisible(visible)

    def _run_update_check(self, manual: bool) -> None:
        self._set_update_chip(False)
        self._note_settings_update("checking")
        settings = getattr(self.controller, "settings", None)
        update_flow.begin_update_check(
            manual=manual,
            local_version=version.APP_VERSION,
            allow_test=update_flow.allow_test_for_settings(settings),
            post=self._post,
            on_finished=self._finish_update_check,
        )

    def _finish_update_check(self, offer: object, failed: bool, manual: bool) -> None:
        if failed:
            self._note_settings_update("failed")
            self._set_update_chip(False)
        elif offer is None:
            self._note_settings_update("none")
            self._set_update_chip(True)
        else:
            self._note_settings_update("available")
            self._set_update_chip(False)
        if offer is None:
            if not manual:
                self._update_checked = True
            return
        try:
            accepted = ask_update_offer_dialog(self._window)
        except RuntimeError:
            if not manual:
                QTimer.singleShot(800, self._check_update_on_startup)
            return
        if not manual:
            self._update_checked = True
        if not accepted:
            return
        self._begin_update_apply(offer, manual)

    def _begin_update_apply(self, offer: object, manual: bool) -> None:
        self._show_update_progress("download", 0, 0)
        settings = getattr(self.controller, "settings", None)

        def on_stage(name: str, done: int, total: int) -> None:
            self._show_update_progress(name, done, total)
            if name == "restart":
                self._update_apply_takeover()

        update_flow.begin_update_apply(
            offer=offer,
            install_dir=update_flow.install_dir(),
            allow_test=update_flow.allow_test_for_settings(settings),
            post=self._post,
            on_stage=on_stage,
            on_failed=lambda: self._update_apply_failed(manual),
        )

    def _update_apply_failed(self, manual: bool) -> None:
        self._hide_update_progress()
        if manual:
            self.error(_t("update_check_failed"))

    def _update_apply_takeover(self) -> None:
        self._show_update_progress("restart", 0, 0)
        request = getattr(self.controller, "_request_stop_and_destroy", None)
        if request is not None:
            request()

    def _show_update_progress(self, stage: str, done: int, total: int) -> None:
        self._overlay.show_stage(stage, done, total)

    def _hide_update_progress(self) -> None:
        self._overlay.hide()

    def _on_save_report(self) -> None:
        save_report_dialog(self._window)

    def info(self, text: str) -> None:
        show_info(text, self._window)

    def error(self, text: str) -> None:
        detail = text
        current = self.detail_var.get().strip()
        if self._detail_kind == "error" and current and current != text.strip():
            detail = current
        self._inline.show_problem(text, detail)
        self._sync_tab_order()

    def ask_yes(self, text: str) -> bool:
        return ask_yes_dialog(text, self._window)

    def ask_link(self) -> str | None:
        return self.servers.ask_link()

    def ask_exe(self) -> str:
        return ask_exe_dialog(self._window)

    def set_detail(self, text: str, *, kind: str = "") -> None:
        self._detail_kind = kind
        self.detail_var.set(text)
        self.home.set_detail(self.detail_var.get(), kind=kind)
        if not str(text).strip():
            self._inline.clear()
            self._sync_tab_order()
        self._sync_tray()

    def _sync_tray(self) -> None:
        """Push the current connection onto the tray created at launch."""
        tray = getattr(self._host, "_qt_tray", None)
        if tray is None:
            return
        setter = getattr(tray, "set_state", None)
        if not callable(setter):
            return
        state = self._connect_state
        tunnel_up = state == "on"
        stopping = state == "stopping"
        busy = state in {"connecting", "switching"}
        problem = self._detail_kind == "error" and not tunnel_up
        setter(
            tunnel_up=tunnel_up,
            busy=busy,
            stopping=stopping,
            problem=problem,
            server_name=self._tray_server_name(),
        )

    def set_traffic(self, speed: str, session: str) -> None:
        self.home.set_traffic(speed, session)

    def set_traffic_values(
        self,
        down_bps: int,
        up_bps: int,
        sess_down: int,
        sess_up: int,
        seconds: int,
    ) -> None:
        self._traffic_numbers = (
            int(down_bps),
            int(up_bps),
            int(sess_down),
            int(sess_up),
            int(seconds),
        )
        lang = get_language()
        self.set_traffic(
            format_speed_line(down_bps, up_bps, lang),
            format_session_line(sess_down, sess_up, seconds, lang),
        )

    def set_reach_lamp(self, ok: bool, connecting: bool | None = None) -> None:
        self.home.set_reach_lamp(ok, connecting)

    def draw_connect(self, connected: bool | str) -> None:
        self.home.draw_connect(connected)
        state = self.home._connect_state
        if state not in _CONNECT_STATES:
            state = "off"
        self._connect_state = state
        self._sync_tray()

    def show_stop_in_progress(self, *, clicked: bool) -> None:
        self.home.show_stop_in_progress(clicked)
        self._connect_state = self.home._connect_state
        self._sync_tray()

    def show_connect_hold_ring(self, progress: float) -> None:
        self.home.show_connect_hold_ring(progress)

    def hide_connect_hold_ring(self) -> None:
        self.home.hide_connect_hold_ring()

    def _tray_server_name(self) -> str:
        reader = getattr(self.servers, "active_server_name", None)
        if not callable(reader):
            return ""
        name = reader()
        if not isinstance(name, str):
            return ""
        return name.strip()

    def render_profiles(self, profiles: list[dict], active_id: str) -> None:
        self.servers.render_profiles(profiles, active_id)
        self.home.set_config_name(self.servers.current_name(profiles, active_id))
        self._sync_tray()

    def render_bypass(self, paths: list[str]) -> None:
        self.direct.render_bypass(paths)

    def render_bypass_domains(self, items: list[str]) -> None:
        self.direct.render_bypass_domains(items)

    def render_bypass_cidrs(self, items: list[str]) -> None:
        self.direct.render_bypass_cidrs(items)

    def selected_bypass(self) -> str:
        return self.direct.selected_bypass()

    def selected_bypass_domain(self) -> str:
        return self.direct.selected_bypass_domain()

    def selected_bypass_cidr(self) -> str:
        return self.direct.selected_bypass_cidr()

    def ask_close_choice(self) -> str:
        return ask_close_choice_dialog(self._window)

    def confirm_vpn_off(self) -> bool:
        return confirm_vpn_off_dialog(self._window)
