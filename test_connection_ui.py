"""Stage 5 UI wiring. No TUN. Helper stop is patched."""

from __future__ import annotations

import os
import sys
import threading
import time

os.environ["CASCADE_SKIP_TUN"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
if "--selftest" not in sys.argv:
    sys.argv.append("--selftest")

from PySide6.QtWidgets import QApplication

import app as appmod
import qt_ui
import store
from app import Controller
from connection import Phase
from i18n import t as i18n_t
from qt_host import QtWindowHost
from qt_scheduler import QtScheduler
from qt_ui import CascadeQtUI
from store import get_language


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def t(key: str) -> str:
    return i18n_t(key, get_language())


def _status(application: Controller) -> str:
    return application.ui.home.statusLabel.text()


def _prepare() -> None:
    store.save_settings = lambda _settings: None  # type: ignore[assignment]
    qt_ui.save_settings = store.save_settings  # type: ignore[assignment]
    appmod.save_settings = store.save_settings  # type: ignore[assignment]
    QApplication.instance() or QApplication([])


def _controller() -> tuple[QtWindowHost, Controller]:
    host = QtWindowHost()
    host.ui_class = CascadeQtUI
    host.scheduler_class = QtScheduler
    return host, Controller(host)


def _alive(host: QtWindowHost) -> bool:
    if getattr(host, "_accept_close", False):
        return False
    try:
        host.widget.objectName()
    except RuntimeError:
        return False
    return True


def _close(host: QtWindowHost, application: Controller) -> None:
    try:
        application.sched.cancel_all()
    except (RuntimeError, ValueError):
        pass
    try:
        host.destroy()
    except RuntimeError:
        pass


def _pump(ready, timeout_ms: int = 3000) -> None:
    application = QApplication.instance()
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        if application is not None:
            application.processEvents()
        if ready():
            return
        time.sleep(0.03)


def _patch_idle_save() -> None:
    appmod.save_settings = lambda _settings: None  # type: ignore[assignment]


def _hold_stop(gate: threading.Event) -> None:
    def hold_stop(*, timeout: float = 20.0) -> dict:
        gate.wait(timeout)
        return {"ok": True}

    appmod.teardown_vpn_session = hold_stop  # type: ignore[assignment]
    appmod.stop_helper_process = hold_stop  # type: ignore[assignment]


def _assert_tray_during_connect() -> None:
    gate = threading.Event()
    _hold_stop(gate)
    host, app = _controller()
    try:
        started: list[str] = []
        app._after_disconnect = lambda: started.append("reconnect")  # type: ignore[method-assign]
        app.link.phase = Phase.CONNECTING
        app.link.pending = "connect"
        app._busy = True
        app.process = None
        app._stopping = False
        app.ui.draw_connect("connecting")
        app._tray_toggle_connection()
        expect(app._after_disconnect is None, "tray cancel clears the pending action")
        expect(app.link.pending is None, "tray cancel clears the machine pending")
        expect(app._stopping, "cancel does not paint idle while stop is running")
        expect(app.ui._connect_state == "stopping", "button leaves connecting")
        gate.set()
        _pump(lambda: (not app._stopping) and app.ui._connect_state == "off")
        expect(not app._stopping and app.ui._connect_state == "off", "tray disconnect reaches disconnected")
        expect(started == [], "cancelled reconnect did not start")
    finally:
        gate.set()
        _close(host, app)


def _assert_server_switch() -> None:
    gate = threading.Event()
    _patch_idle_save()
    _hold_stop(gate)
    host, app = _controller()
    try:
        app.settings["profiles"] = [
            {"id": "a", "name": "A", "body": "x"},
            {"id": "b", "name": "B", "body": "y"},
        ]
        app.settings["active_id"] = "a"
        app.process = True
        app._busy = False
        app._stopping = False
        app.link.phase = Phase.CONNECTED
        started: list[str] = []

        def fake_connect() -> None:
            started.append("connect")
            app._busy = True
            app.ui.draw_connect("connecting")

        app.connect = fake_connect  # type: ignore[method-assign]
        app.select_profile("b")
        expect(app.ui._connect_state == "switching", "button shows the server switch")
        expect(_status(app) == t("status_switching"), "switch status text")
        expect(app.link.pending == "connect", "switch keeps a reconnect")
        expect(callable(app._after_disconnect), "switch arms connect after stop")
        app._tray_toggle_connection()
        expect(app._after_disconnect is None, "tray disconnect clears the switch reconnect")
        expect(app.link.pending is None, "machine pending cleared")
        gate.set()
        _pump(lambda: not app._stopping)
        expect(started == [], "cleared switch did not connect")
        expect(app.ui._connect_state == "off", "switch cancel ends disconnected")
    finally:
        gate.set()
        _close(host, app)


def _assert_quit_does_not_block() -> None:
    gate = threading.Event()
    _hold_stop(gate)
    host, app = _controller()
    host.widget.show()
    host._state = "normal"

    class _Tray:
        def __init__(self) -> None:
            self.visible = True

        def hide(self) -> None:
            self.visible = False

        def isVisible(self) -> bool:
            return self.visible

    tray = _Tray()
    host._qt_tray = tray
    started = time.monotonic()
    app._quit_from_tray()
    elapsed = time.monotonic() - started
    expect(elapsed < 0.5, "quit returns before teardown finishes")
    expect(not host.widget.isVisible(), "window hides immediately")
    expect(not tray.isVisible(), "tray hides immediately")
    expect(_alive(host), "window stays up while teardown runs")
    gate.set()
    _pump(lambda: not _alive(host))
    expect(not _alive(host), "window closes after the worker finishes")


def main() -> int:
    expect(i18n_t("status_switching", "ru") == "Смена сервера…", "ru switch label")
    _prepare()
    _assert_tray_during_connect()
    _assert_server_switch()
    _assert_quit_does_not_block()
    print("connection ui tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
