"""Start the Qt shell. False means the caller may fall back to Tk."""

from __future__ import annotations

from client_log import gui_logger


def try_launch_qt(argv: list[str]) -> bool:
    """Run the Qt shell. False only if it fails before the first window is shown."""
    application = None
    shown = False
    try:
        # PySide6 stays in this function: a module-top import would load Qt before Tk fallback.
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from app import Controller
        from qt_host import QtWindowHost
        from qt_scheduler import QtScheduler
        from qt_tokens import apply_dark_titlebar
        from qt_tray import TrayIcon
        from qt_ui import CascadeQtUI
        from store import get_language

        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        qt_argv = list(argv)
        application = QApplication(qt_argv)
        application.setQuitOnLastWindowClosed(False)

        host = QtWindowHost()
        host.owns_tray = True
        host.ui_class = CascadeQtUI
        host.scheduler_class = QtScheduler
        _attach_tray(host, TrayIcon, get_language, application)

        Controller(host)
        window = host.widget
        apply_dark_titlebar(int(host.winfo_id()))
        window.show()
        shown = True
        application.exec()
        return True
    except Exception:
        if not shown:
            gui_logger().exception("Qt shell failed before the window was shown")
            _close_application(application)
            return False
        gui_logger().exception("Qt shell error after the window was shown")
        return True


def _attach_tray(host: object, tray_icon: object, language: object, application: object) -> None:
    """Keep one TrayIcon for the process. Skip a method the host already has."""
    if not callable(getattr(host, "ensure_tray", None)):

        def ensure_tray(controller: object) -> None:
            if getattr(host, "_qt_tray", None) is not None:
                return
            tray = tray_icon(
                getattr(controller, "_show_from_tray"),
                getattr(controller, "_tray_toggle_connection"),
                getattr(controller, "_quit_from_tray"),
                language=language,
                parent=host,
            )
            tray.show()
            host._qt_tray = tray

        host.ensure_tray = ensure_tray

    if not callable(getattr(host, "remove_tray", None)):

        def remove_tray() -> None:
            tray = getattr(host, "_qt_tray", None)
            if tray is not None:
                tray.hide()
                host._qt_tray = None
            quit_app = getattr(application, "quit", None)
            if quit_app is not None:
                quit_app()

        host.remove_tray = remove_tray


def _close_application(application: object | None) -> None:
    if application is None:
        return
    try:
        application.closeAllWindows()
        application.quit()
    except Exception:
        gui_logger().exception("closing the Qt application failed")
