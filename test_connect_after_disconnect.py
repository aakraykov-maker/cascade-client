"""Connect after disconnect must not be a silent click. No TUN."""

from __future__ import annotations

import os
import threading
import tkinter as tk

os.environ["CASCADE_SKIP_TUN"] = "1"

import app as appmod  # noqa: E402
from app import Controller  # noqa: E402
from i18n import t as i18n_t  # noqa: E402
from ui import t  # noqa: E402


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    expect(i18n_t("status_stopping", "ru") == "Отключение…", "ru stopping status")
    expect(i18n_t("stop_in_progress", "ru") == "Отключение ещё идёт.", "ru stop still going")
    expect(
        i18n_t("stop_in_progress", "en") == "Disconnect is still in progress.",
        "en stop still going",
    )

    gate = threading.Event()
    failed = {"text": ""}

    def hold_stop(*, timeout: float = 20.0) -> dict:
        gate.wait(timeout)
        return {"ok": True}

    appmod.teardown_vpn_session = hold_stop  # type: ignore[assignment]

    root = tk.Tk()
    root.withdraw()
    app = Controller(root)
    app._after_disconnect = None
    app.process = True
    app._busy = False
    app._stopping = False
    app._run_id = 4
    before = app._run_id

    def fail(msg: str) -> None:
        failed["text"] = msg
        root.quit()

    def step_click() -> None:
        try:
            app.on_connect_click()
            expect(app._run_id == before + 1, "connect click does not cancel the stop")
            expect(app._stopping, "stop still owns the button")
            expect(app.ui._connect_state == "stopping", "click keeps the button moving")
            expect(app.ui.status_var.get() == t("stop_in_progress"), "click shows why connect waits")
        except SystemExit as exc:
            fail(str(exc))
            return
        gate.set()
        root.after(30, step_after)

    def step_after() -> None:
        if app._stopping:
            root.after(30, step_after)
            return
        try:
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
        except SystemExit as exc:
            fail(str(exc))
            return
        root.quit()

    def step_start() -> None:
        try:
            app.disconnect()
            expect(app._stopping, "disconnect is in progress")
            expect(app._busy, "button is busy while stop runs")
            expect(app.process is None, "tunnel flag drops when disconnect starts")
            expect(app.ui._connect_state == "stopping", "button leaves the idle off look")
            expect(app.ui.status_var.get() == t("status_stopping"), "status says disconnecting")
            expect(app._run_id == before + 1, "one disconnect generation")
        except SystemExit as exc:
            fail(str(exc))
            return
        root.after(30, step_click)

    root.after(0, step_start)
    root.after(4000, lambda: fail("timed out"))
    root.mainloop()
    root.destroy()
    if failed["text"]:
        raise SystemExit(failed["text"])
    print("connect after disconnect tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
