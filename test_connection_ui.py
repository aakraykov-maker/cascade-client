"""Stage 5 UI wiring. No TUN. Helper stop is patched."""

from __future__ import annotations

import os
import threading
import time
import tkinter as tk

os.environ["CASCADE_SKIP_TUN"] = "1"

import app as appmod  # noqa: E402
from app import Controller  # noqa: E402
from connection import Phase  # noqa: E402
from i18n import t as i18n_t  # noqa: E402
from ui import t  # noqa: E402


def _close(root: tk.Tk) -> None:
    try:
        if not root.winfo_exists():
            return
        pending = root.tk.splitlist(root.tk.call("after", "info"))
        for item in pending:
            try:
                root.after_cancel(item)
            except tk.TclError:
                pass
        root.destroy()
    except tk.TclError:
        return


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _patch_idle_save() -> None:
    appmod.save_settings = lambda _settings: None  # type: ignore[assignment]


def _hold_stop(gate: threading.Event):
    def hold_stop(*, timeout: float = 20.0) -> dict:
        gate.wait(timeout)
        return {"ok": True}

    appmod.teardown_vpn_session = hold_stop  # type: ignore[assignment]
    appmod.stop_helper_process = lambda **_kwargs: {"ok": True}  # type: ignore[assignment]


def _pump_until(root: tk.Tk, ready, timeout_ms: int = 3000) -> None:
    state = {"left": timeout_ms}

    def tick() -> None:
        if ready():
            root.quit()
            return
        state["left"] -= 30
        if state["left"] <= 0:
            root.quit()
            return
        root.after(30, tick)

    root.after(30, tick)
    root.mainloop()


def _assert_tray_during_connect() -> None:
    gate = threading.Event()
    _hold_stop(gate)
    root = tk.Tk()
    root.withdraw()
    app = Controller(root)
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

    def ready() -> bool:
        return (not app._stopping) and app.ui._connect_state == "off"

    _pump_until(root, ready)
    expect(not app._stopping and app.ui._connect_state == "off", "tray disconnect reaches disconnected")
    expect(started == [], "cancelled reconnect did not start")
    _close(root)


def _assert_server_switch() -> None:
    gate = threading.Event()
    _patch_idle_save()
    _hold_stop(gate)
    root = tk.Tk()
    root.withdraw()
    app = Controller(root)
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
    expect(app.ui.status_var.get() == t("status_switching"), "switch status text")
    expect(app.link.pending == "connect", "switch keeps a reconnect")
    expect(callable(app._after_disconnect), "switch arms connect after stop")
    app._tray_toggle_connection()
    expect(app._after_disconnect is None, "tray disconnect clears the switch reconnect")
    expect(app.link.pending is None, "machine pending cleared")
    gate.set()

    def ready() -> bool:
        return not app._stopping

    _pump_until(root, ready)
    expect(started == [], "cleared switch did not connect")
    expect(app.ui._connect_state == "off", "switch cancel ends disconnected")
    _close(root)


def _assert_quit_does_not_block() -> None:
    gate = threading.Event()
    _hold_stop(gate)
    root = tk.Tk()
    root.withdraw()
    app = Controller(root)
    started = time.monotonic()
    app._quit_from_tray()
    elapsed = time.monotonic() - started
    expect(elapsed < 0.5, "quit returns before teardown finishes")
    expect(root.winfo_exists(), "window stays up while teardown runs")
    gate.set()

    def ready() -> bool:
        try:
            return not root.winfo_exists()
        except tk.TclError:
            return True

    _pump_until(root, ready)
    expect(ready(), "window closes after the worker finishes")


def main() -> int:
    expect(i18n_t("status_switching", "ru") == "Смена сервера…", "ru switch label")
    _assert_tray_during_connect()
    _assert_server_switch()
    _assert_quit_does_not_block()
    print("connection ui tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
