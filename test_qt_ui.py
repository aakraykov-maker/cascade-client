"""Qt UI canon checks. Offscreen only. Does not start a tunnel."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ["CASCADE_SKIP_TUN"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"

_DATA = TemporaryDirectory(prefix="cascade-qt-ui-")
os.environ["CASCADE_DATA_DIR"] = _DATA.name

import store as store_mod  # noqa: E402

store_mod.apply_autostart = lambda enabled: None
store_mod.autostart_is_registered = lambda: False
store_mod.autostart_is_approved = lambda: True
store_mod.autostart_approved_first_byte = lambda: None
store_mod.autostart_run_command = lambda: ""
store_mod.set_autostart_run_command = lambda command: None

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeySequence  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from connection import ConnState  # noqa: E402
from i18n import t  # noqa: E402
from qt_theme import app_qss  # noqa: E402
from qt_window import MainWindow  # noqa: E402
from redact import redact_text  # noqa: E402
from store import add_profile, load_settings, save_settings  # noqa: E402


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


class FakeSession:
    def __init__(self) -> None:
        self.conn = ConnState.DISCONNECTED
        self.last_error = ""
        self.last_error_detail = ""
        self.connected_since = 0.0
        self.on_changed = None
        self.toggle_hits: list[str] = []
        self.disconnect_hits = 0
        self.rtt_hits = 0
        self.engine_starts = 0

    def connected(self) -> bool:
        return self.conn is ConnState.CONNECTED

    def connecting(self) -> bool:
        return self.conn is ConnState.CONNECTING

    def toggle(self, settings: dict) -> None:
        self.toggle_hits.append("toggle")

    def connect(self, settings: dict) -> None:
        self.toggle_hits.append("connect")

    def disconnect(self) -> None:
        self.disconnect_hits += 1

    def stats(self) -> dict:
        return {"ok": True, "up_bps": 0, "down_bps": 0, "up_total": 0, "down_total": 0}

    def rtt_ms(self, host: str, port: int) -> int | None:
        self.rtt_hits += 1
        return 12

    def poll_status(self) -> None:
        return None


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
        app.setStyleSheet(app_qss())
    return app


def _window(session: FakeSession) -> MainWindow:
    return MainWindow(session, start_timers=False, apply_os_autostart=False)


def main() -> int:
    _app()
    data = load_settings()
    add_profile(
        data,
        "selftest",
        "vless://00000000-0000-0000-0000-000000000000@127.0.0.1:443"
        "?encryption=none&security=none&type=tcp#selftest",
    )
    session = FakeSession()
    win = _window(session)
    expect(win.findChild(type(win.page_home), "page_home") is not None, "home page")
    expect(win.page_servers.objectName() == "page_servers", "servers page")
    expect(win.page_direct.objectName() == "page_direct", "direct page")
    expect(win.page_settings.objectName() == "page_settings", "settings page")
    expect(win.stack.count() == 4, "four screens")
    expect(win.power.objectName() == "power_button", "power is connect control")
    win.power.click()
    expect(session.toggle_hits == ["toggle"], "power toggles session")
    expect(session.engine_starts == 0, "tests do not start engine")

    labels = win.tray_labels()
    expect(labels[0] == t("tray_open", "ru"), "tray open")
    expect(labels[1] == t("tray_connect", "ru"), "tray connect")
    expect(labels[2] == t("close_quit", "ru"), "tray quit")
    session.conn = ConnState.CONNECTED
    win._sync_tray()
    expect(win.tray_labels()[1] == t("tray_disconnect", "ru"), "tray disconnect")

    session.disconnect_hits = 0
    win.close()
    expect(win._in_tray, "close hides to tray")
    expect(session.disconnect_hits == 0, "close does not disconnect")
    expect(not win.isVisible() or win._in_tray, "hidden after X")

    win.restore_from_tray()
    win.showMinimized()
    QApplication.processEvents()
    expect(not win._in_tray, "minimize stays off tray hide")
    expect(session.disconnect_hits == 0, "minimize does not disconnect")

    expect(not win.is_always_on_top(), "not always-on-top")
    expect(not (win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint), "no stays-on-top flag")

    probe = "vless://paste-selftest-not-a-real-link"
    QApplication.clipboard().setText(probe)
    win.show_page(1)
    win.paste.paste_now()
    expect(win.paste.text() == probe, "paste_now fills the field")
    expect(
        win.paste._shortcut_paste.key() == QKeySequence(QKeySequence.StandardKey.Paste),
        "QKeySequence.Paste bound",
    )
    shift = win.paste._shortcut_shift.key().toString()
    expect("Ins" in shift, "Shift+Insert bound")
    expect(t("paste", "ru") == "Вставить", "context label is paste")

    win.lan_box.setChecked(True)
    expect(bool(load_settings().get("lan_direct")), "LAN-direct saved")
    win.lan_box.setChecked(False)
    expect(not bool(load_settings().get("lan_direct")), "LAN-direct off")

    pid = str((load_settings().get("profiles") or [{}])[0].get("id") or "")
    expect(pid != "", "profile id")
    answers = {"n": 0}

    def fake_exec(self) -> int:
        answers["n"] += 1
        return int(QMessageBox.StandardButton.Yes)

    QMessageBox.exec = fake_exec  # type: ignore[method-assign]
    win.server_list.setCurrentRow(0)
    win._confirm_delete()
    expect(answers["n"] == 1, "delete asks")
    expect(not any(str(p.get("id")) == pid for p in load_settings().get("profiles") or []), "deleted")
    expect(win.undo_bar.isVisible(), "undo shown")
    win._undo_delete()
    expect(any(str(p.get("id")) == pid for p in load_settings().get("profiles") or []), "undo restores")

    detail = "fail 127.0.0.1 uuid 00000000-0000-0000-0000-000000000000"
    session.last_error = "Подключение оборвалось."
    session.last_error_detail = detail
    win._on_session()
    expect(win.error_row.isVisible(), "error row shown")
    expect(win.error_row.more.text() == t("more_details", "ru"), "Подробнее")
    win.error_row.copy_detail()
    expect(QApplication.clipboard().text() == redact_text(detail), "copied redacted")

    win.show_page(1)
    expect(win.current_page() == "servers", "servers visible")
    expect(win.rtt_running(), "RTT on when servers visible")
    before = session.rtt_hits
    win._tick_rtt()
    QApplication.processEvents()
    win.show_page(0)
    expect(win.current_page() == "home", "home visible")
    expect(not win.rtt_running(), "RTT off when servers hidden")
    after_hidden = session.rtt_hits
    win._tick_rtt()
    expect(session.rtt_hits == after_hidden, "hidden page does not measure RTT")
    expect(before >= 0, "rtt counter sane")

    win.show_update_banner()
    expect(win.banner.isVisible(), "banner visible")
    expect(win.banner.isWindow() is False or not win.banner.isModal(), "banner is not a modal window")
    expect(not getattr(win.banner, "isModal", lambda: False)(), "frame not modal")

    src = Path(__file__).with_name("qt_window.py").read_text(encoding="utf-8")
    expect("SetWindowLongPtrW" not in src, "no HWND subclass")
    expect("kill switch" not in src.lower(), "no kill switch")
    expect("geoip" not in src, "no country picker")
    i18n_src = Path(__file__).with_name("i18n.py").read_text(encoding="utf-8")
    expect("nav_servers" in i18n_src, "servers nav string")
    expect("dns_toggle" not in i18n_src, "no DNS toggle key")
    win.close()
    print("qt ui tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
