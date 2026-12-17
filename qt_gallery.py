"""Visible Cascade window for a later UIA pass, or an offscreen state gallery.

The controller is a recorder. There is no helper, no tunnel, and no network.
``--capture`` writes the home window at 100, 125, and 150 percent Qt scale.
Capture uses the Windows platform because offscreen has no UI font here,
and WA_DontShowOnScreen so the window is not left on screen.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from i18n import t
from qt_host import QtWindowHost
from qt_tray import TrayIcon
from qt_ui import CascadeQtUI
from store import get_language

_OUT = Path(__file__).resolve().parent / "gallery"
_SCALES = ("100", "125", "150")
_FACTORS = {"100": "1", "125": "1.25", "150": "1.5"}
_FRAMES = (
    "off",
    "connecting",
    "on",
    "stopping",
    "switching",
    "notice-empty",
    "notice-error",
)


def _keep_existing_platform() -> None:
    """Keep a platform the caller already chose. Otherwise stay on Windows."""
    existing = os.environ.get("QT_QPA_PLATFORM")
    if existing:
        os.environ["QT_QPA_PLATFORM"] = existing


class GalleryFake:
    """No-op recorder for the calls the Qt pages make."""

    def __init__(self) -> None:
        self.settings = {"autostart": True, "autoconnect": True}
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def _note(self, name: str, *args: object) -> None:
        self.calls.append((name, args))

    def _post_ui(self, callback) -> None:
        self._note("_post_ui")
        callback()

    def on_connect_press(self) -> None:
        self._note("on_connect_press")

    def on_connect_release(self) -> None:
        self._note("on_connect_release")

    def connect_lock_active(self) -> bool:
        self._note("connect_lock_active")
        return False

    def import_link(self) -> None:
        self._note("import_link")

    def select_profile(self, profile_id: str) -> None:
        self._note("select_profile", profile_id)

    def delete_profile(self, profile_id: str) -> None:
        self._note("delete_profile", profile_id)

    def add_bypass(self) -> None:
        self._note("add_bypass")

    def add_bypass_batch(self, segment: str, text: str) -> bool:
        self._note("add_bypass_batch", segment, text)
        return False

    def remove_bypass(self) -> None:
        self._note("remove_bypass")

    def remove_bypass_domain(self) -> None:
        self._note("remove_bypass_domain")

    def remove_bypass_cidr(self) -> None:
        self._note("remove_bypass_cidr")

    def on_lan_direct(self) -> None:
        self._note("on_lan_direct")

    def on_autostart(self) -> None:
        self._note("on_autostart")

    def on_autoconnect(self) -> None:
        self._note("on_autoconnect")

    def _request_stop_and_destroy(self) -> None:
        self._note("_request_stop_and_destroy")


def _parse() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fake-controller Cascade window")
    parser.add_argument(
        "--capture",
        action="store_true",
        help="Write home-window PNGs and exit. Does not show a window.",
    )
    parser.add_argument(
        "--scale",
        choices=_SCALES,
        help="One capture scale. Omit to run 100, 125, and 150.",
    )
    return parser.parse_args()


def _capture_all() -> int:
    script = str(Path(__file__).resolve())
    for name in _SCALES:
        env = os.environ.copy()
        # Offscreen has no Segoe UI on this PC and draws empty boxes.
        # The Windows platform plus WA_DontShowOnScreen keeps the window hidden.
        env["QT_QPA_PLATFORM"] = "windows"
        env["QT_ENABLE_HIGHDPI_SCALING"] = "1"
        env["QT_SCALE_FACTOR"] = _FACTORS[name]
        env["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"
        proc = subprocess.run(
            [sys.executable, script, "--capture", "--scale", name],
            env=env,
            cwd=str(Path(__file__).resolve().parent),
            check=False,
        )
        if proc.returncode != 0:
            return int(proc.returncode)
    return 0


def _install_scale(name: str) -> None:
    os.environ["QT_QPA_PLATFORM"] = "windows"
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "1"
    os.environ["QT_SCALE_FACTOR"] = _FACTORS[name]
    os.environ["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )


def _apply_frame(ui: CascadeQtUI, name: str) -> None:
    """Settled end state. Reduced motion keeps the connecting arc still."""
    ui.home.power.set_pulse(0, reduced_motion=True)
    ui.set_detail("", kind="")
    ui.set_reach_lamp(False, connecting=False)
    ui.draw_connect("off")
    if name in {"off", "notice-empty"}:
        return
    if name == "notice-error":
        ui.set_detail(t("ready_unreachable", get_language()), kind="error")
        return
    if name == "on":
        ui.set_reach_lamp(True, connecting=False)
        ui.draw_connect("on")
        ui.set_reach_lamp(True, connecting=False)
        return
    if name == "stopping":
        ui.set_reach_lamp(True, connecting=False)
        ui.draw_connect("stopping")
        return
    if name == "connecting":
        ui.draw_connect("connecting")
        return
    if name == "switching":
        ui.draw_connect("switching")
        return
    raise ValueError(name)


def _capture_scale(name: str) -> int:
    _install_scale(name)
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    host = QtWindowHost()
    host.widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    fake = GalleryFake()
    ui = CascadeQtUI(host, fake, skip_update=True)
    host.widget.resize(400, 640)
    host.deiconify()
    app.processEvents()

    folder = _OUT / name
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for frame in _FRAMES:
            _apply_frame(ui, frame)
            app.processEvents()
            host.widget.repaint()
            pixmap = host.widget.grab()
            if pixmap.isNull() or pixmap.width() < 50 or pixmap.height() < 50:
                raise SystemExit(f"grab failed for {name}/{frame}")
            path = folder / f"{frame}.png"
            if not pixmap.save(str(path), "PNG"):
                raise SystemExit(f"save failed for {path}")
            handle = host.widget.windowHandle()
            ratio = handle.devicePixelRatio() if handle is not None else pixmap.devicePixelRatio()
            print(f"{path} {pixmap.width()}x{pixmap.height()} dpr={ratio}")
    finally:
        host.withdraw()
        app.processEvents()
    return 0


def _interactive() -> int:
    _keep_existing_platform()
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    host = QtWindowHost()
    fake = GalleryFake()
    CascadeQtUI(host, fake, skip_update=True)

    def show_window() -> None:
        host.deiconify()

    tray = TrayIcon(
        on_open=show_window,
        on_toggle=lambda: fake._note("tray_toggle"),
        on_quit=app.quit,
        parent=host,
    )
    tray.set_state(tunnel_up=False, busy=False, stopping=False)
    tray.show()
    host.deiconify()
    return int(app.exec())


def main() -> int:
    args = _parse()
    if args.capture and args.scale is None:
        return _capture_all()
    if args.capture and args.scale is not None:
        return _capture_scale(args.scale)
    return _interactive()


if __name__ == "__main__":
    raise SystemExit(main())
