"""Connect after disconnect must not be a silent click. No TUN."""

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


def _pump(ready, timeout_ms: int = 4000) -> None:
    application = QApplication.instance()
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        if application is not None:
            application.processEvents()
        if ready():
            return
        time.sleep(0.03)


def _close(host: QtWindowHost, application: Controller) -> None:
    try:
        application.sched.cancel_all()
    except (RuntimeError, ValueError):
        pass
    try:
        host.destroy()
    except RuntimeError:
        pass


def main() -> int:
    expect(i18n_t("status_stopping", "ru") == "Отключение…", "ru stopping status")
    expect(i18n_t("stop_in_progress", "ru") == "Отключение ещё идёт.", "ru stop still going")
    expect(
        i18n_t("stop_in_progress", "en") == "Disconnect is still in progress.",
        "en stop still going",
    )

    gate = threading.Event()

    def hold_stop(*, timeout: float = 20.0) -> dict:
        gate.wait(timeout)
        return {"ok": True}

    appmod.teardown_vpn_session = hold_stop  # type: ignore[assignment]
    _prepare()
    host, app = _controller()
    try:
        app._after_disconnect = None
        app.process = True
        app._busy = False
        app._stopping = False
        app._run_id = 4
        before = app._run_id
        app.disconnect()
        expect(app._stopping, "disconnect is in progress")
        expect(app._busy, "button is busy while stop runs")
        expect(app.process is None, "tunnel flag drops when disconnect starts")
        expect(app.ui._connect_state == "stopping", "button leaves the idle off look")
        expect(_status(app) == t("status_stopping"), "status says disconnecting")
        expect(app._run_id == before + 1, "one disconnect generation")
        app.on_connect_click()
        expect(app._run_id == before + 1, "connect click does not cancel the stop")
        expect(app._stopping, "stop still owns the button")
        expect(app.ui._connect_state == "stopping", "click keeps the button moving")
        expect(_status(app) == t("stop_in_progress"), "click shows why connect waits")
        gate.set()
        _pump(lambda: not app._stopping)
        expect(not app._busy, "button is free after stop")
        expect(app.ui._connect_state == "off", "idle only after stop returns")
        started: list[str] = []

        def fake_connect() -> None:
            started.append("connect")
            app._busy = True
            app.ui.draw_connect("connecting")

        app.connect = fake_connect  # type: ignore[method-assign]
        app.on_connect_click()
        expect(started == ["connect"], "next connect click is taken")
        expect(app.ui._connect_state == "connecting", "button moves to connecting")
    finally:
        gate.set()
        _close(host, app)
    print("connect after disconnect tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
