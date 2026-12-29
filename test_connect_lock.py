"""Connect lock timings and hold-to-abort. Does not start a tunnel."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ["CASCADE_SKIP_TUN"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
if "--selftest" not in sys.argv:
    sys.argv.append("--selftest")

from PySide6.QtWidgets import QApplication

import app as appmod
import qt_ui
import store
from app import (  # noqa: E402
    CONNECT_CANCEL_LOCK_SEC,
    CONNECT_HOLD_FILL_SEC,
    CONNECT_HOLD_SHOW_SEC,
    CONNECT_HOLD_TOTAL_SEC,
    Controller,
)
from qt_host import QtWindowHost
from qt_power import hide_connect_spinner
from qt_scheduler import QtScheduler
from qt_ui import CascadeQtUI

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    expect(CONNECT_CANCEL_LOCK_SEC == 10.0, "lock is 10 seconds")
    expect(CONNECT_HOLD_SHOW_SEC == 1.0, "ring after 1 second")
    expect(CONNECT_HOLD_FILL_SEC == 2.0, "ring fills over 2 seconds")
    expect(CONNECT_HOLD_TOTAL_SEC == 3.0, "force-stop at 3 seconds")
    expect(
        hide_connect_spinner(lock_active=True, hovering=True),
        "hover during lock hides spinner",
    )
    expect(
        not hide_connect_spinner(lock_active=True, hovering=False),
        "leave during lock shows spinner",
    )
    expect(
        not hide_connect_spinner(lock_active=False, hovering=True),
        "hover without lock keeps spinner",
    )
    paint_src = ROOT.joinpath("qt_power.py").read_text(encoding="utf-8")
    expect("hide_connect_spinner" in paint_src, "paint uses hover helper")
    expect("if self._lock_on:" in paint_src, "lock stays for the rest of lock time")
    expect("not self._spinner_hidden()" in paint_src, "spinner skipped only on lock hover")
    app_src = ROOT.joinpath("app.py").read_text(encoding="utf-8")
    expect("--after-update" in app_src, "relaunch skips autoconnect")
    home_src = ROOT.joinpath("qt_home.py").read_text(encoding="utf-8")
    expect("on_connect_press" in home_src, "press starts hold")
    expect("on_connect_release" in home_src, "release can cancel hold")
    expect("show_connect_hold_ring" in home_src, "cursor ring")
    updater_src = ROOT.joinpath("updater.py").read_text(encoding="utf-8")
    expect("def spawn_detached_self" in updater_src, "payload restarter detaches")
    expect("CREATE_BREAKAWAY_FROM_JOB" in updater_src, "breakaway from old UI job")
    expect("--after-update" in updater_src, "installed exe relaunch flag")
    expect("wait_for_pid(parent_pid)" in updater_src, "frozen apply waits for old UI")
    expect("def unlock_install_exe" in updater_src, "apply unlocks leftover helper exe")
    expect("unlock_install_exe(install_dir)" in updater_src, "unlock before copy")
    expect("pids_for_image(exe)" in updater_src, "updater waits until helper pids are gone")
    helper_src = ROOT.joinpath("engine_helper.py").read_text(encoding="utf-8")
    expect("stop_engine_images" in helper_src, "close still clears leftover sing-box")

    store.save_settings = lambda _settings: None  # type: ignore[assignment]
    qt_ui.save_settings = store.save_settings  # type: ignore[assignment]
    appmod.save_settings = store.save_settings  # type: ignore[assignment]
    QApplication.instance() or QApplication([])
    root = QtWindowHost()
    root.ui_class = CascadeQtUI
    root.scheduler_class = QtScheduler
    app = Controller(root)
    cancelled: list[int] = []

    def stub_cancel() -> None:
        cancelled.append(app._run_id)
        app._run_id += 1
        app._connect_lock_until = 0.0

    app.cancel_connect = stub_cancel  # type: ignore[method-assign]
    app._busy = True
    app.process = None
    app._connect_lock_until = time.monotonic() + CONNECT_CANCEL_LOCK_SEC
    expect(app.connect_lock_active(), "lock active during attempt")
    before = app._run_id
    app.on_connect_click()
    expect(cancelled == [], "click during lock does not cancel")
    expect(app._run_id == before, "run id unchanged during lock")
    app._connect_lock_until = 0.0
    expect(not app.connect_lock_active(), "lock gone after 10 seconds")
    app.on_connect_click()
    expect(cancelled == [before], "click after lock cancels the attempt")

    cancelled.clear()
    app._busy = True
    app.process = None
    app._connect_lock_until = time.monotonic() + CONNECT_CANCEL_LOCK_SEC
    app.on_connect_press()
    app.on_connect_release()
    expect(cancelled == [], "release before 3s does not abort")
    expect(app.connect_lock_active(), "lock stays if hold is released early")

    app.on_connect_press()
    app._hold_force_abort()
    expect(cancelled == [app._run_id - 1], "3s hold force-stops during lock")
    expect(app._hold_fired, "hold fired")
    app.on_connect_release()
    expect(len(cancelled) == 1, "release after abort does not click again")

    app._hold_t0 = time.monotonic() - 0.5
    expect(app._hold_fill() == 0.0, "no fill before 1s")
    app._hold_t0 = time.monotonic() - 1.0
    expect(app._hold_fill() <= 0.05, "fill starts at 1s")
    app._hold_t0 = time.monotonic() - 2.0
    mid = app._hold_fill()
    expect(0.4 <= mid <= 0.6, "half fill at 2s")
    app._hold_t0 = time.monotonic() - 3.0
    expect(app._hold_fill() == 1.0, "full at 3s")

    app.sched.cancel_all()
    root.destroy()
    print("connect lock tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
