"""Visible Cascade window for a later UIA pass.

The controller is a recorder. There is no helper, no tunnel, and no network.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtWidgets import QApplication

from qt_host import QtWindowHost
from qt_tray import TrayIcon
from qt_ui import CascadeQtUI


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


def main() -> int:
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


if __name__ == "__main__":
    raise SystemExit(main())
