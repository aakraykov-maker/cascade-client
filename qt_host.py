"""Tk-shaped window host over a plain QWidget.

Requires a living QApplication. Close hides the window instead of quitting.
There is no tray and no topmost flag.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QWidget

from engine import icon_path

Callback = Callable[[], None]


class QtWindowHost(QObject):
    """Methods the existing controller calls on its Tk root."""

    def __init__(self, widget: QWidget | None = None) -> None:
        window = widget if widget is not None else QWidget()
        super().__init__(window)
        self.widget = window
        self.owns_tray = False
        self.ui_class = None
        self.scheduler_class = None
        self._state = "withdrawn"
        self._qt_minimized = False
        self._accept_close = False
        self._close_cb: Callback | None = None
        self._unmap_cb: Callback | None = None
        self._map_cb: Callback | None = None
        self.widget.installEventFilter(self)

    def state(self, new_state: str | None = None) -> str:
        if new_state is None:
            return self._state
        if new_state != "normal":
            raise ValueError(f"unsupported window state: {new_state}")
        self._show_normal()
        return self._state

    def winfo_viewable(self) -> bool:
        if self._state != "normal":
            return False
        return self.widget.isVisible()

    def winfo_id(self) -> int:
        # Offscreen has no native HWND; Windows platform returns the real id.
        return int(self.widget.winId())

    def apply_icon(self) -> None:
        """Set the Qt window icon. Controller uses this instead of Tk iconbitmap."""
        path = icon_path()
        if path is None:
            return
        self.widget.setWindowIcon(QIcon(str(path)))

    def iconify(self) -> None:
        was = self._state
        self._state = "iconic"
        self.widget.showMinimized()
        self._qt_minimized = self._is_qt_minimized()
        if was != "iconic":
            self._call(self._unmap_cb)

    def withdraw(self) -> None:
        self._qt_minimized = False
        self._state = "withdrawn"
        self.widget.hide()

    def deiconify(self) -> None:
        self._show_normal()

    def update_idletasks(self) -> None:
        app = QApplication.instance()
        if app is None:
            return
        app.sendPostedEvents()

    def lift(self) -> None:
        self.widget.raise_()

    def focus_force(self) -> None:
        self.widget.activateWindow()
        self.widget.setFocus(Qt.FocusReason.OtherFocusReason)

    def destroy(self) -> None:
        if self._accept_close:
            return
        self._accept_close = True
        self.widget.removeEventFilter(self)
        self.widget.close()
        self.widget.deleteLater()

    def bind_close(self, callback: Callback) -> None:
        self._close_cb = callback

    def bind_unmap(self, callback: Callback) -> None:
        self._unmap_cb = callback

    def bind_map(self, callback: Callback) -> None:
        self._map_cb = callback

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is not self.widget:
            return super().eventFilter(watched, event)
        kind = event.type()
        if kind == QEvent.Type.Close:
            return self._on_close(event)
        if kind == QEvent.Type.WindowStateChange:
            self._on_window_state()
        return super().eventFilter(watched, event)

    def _show_normal(self) -> None:
        was = self._state
        self._qt_minimized = False
        self._state = "normal"
        self.widget.showNormal()
        self.widget.raise_()
        if was != "normal":
            self._call(self._map_cb)

    def _on_close(self, event: QEvent) -> bool:
        if self._accept_close:
            return False
        event.ignore()
        self._call(self._close_cb)
        if not self._accept_close:
            self.withdraw()
        return True

    def _on_window_state(self) -> None:
        minimized = self._is_qt_minimized()
        if minimized:
            self._qt_minimized = True
            if self._state != "iconic":
                self._state = "iconic"
                self._call(self._unmap_cb)
            return
        if self._qt_minimized and self._state == "iconic":
            self._qt_minimized = False
            self._state = "normal"
            self._call(self._map_cb)

    def _is_qt_minimized(self) -> bool:
        return bool(self.widget.windowState() & Qt.WindowState.WindowMinimized)

    def _call(self, callback: Callback | None) -> None:
        if callback is not None:
            callback()
