from __future__ import annotations

import logging
import queue
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

_log = logging.getLogger("cascade.qt_scheduler")

Callback = Callable[..., object]


class QtScheduler(QObject):
    """UiScheduler on Qt: queued posts, single-shot after, 30 ms drain."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._queue: queue.Queue[Callback] = queue.Queue()
        self._jobs: list[QTimer] = []
        self._drain_timer = QTimer(self)
        self._drain_timer.setSingleShot(False)
        self._drain_timer.setInterval(30)
        self._drain_timer.timeout.connect(self._drain)
        self._drain_timer.start()

    def post(self, callback: Callback) -> None:
        self._queue.put(callback)

    def after(self, ms: int, callback: Callback) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)

        def fire() -> None:
            self._drop(timer)
            try:
                callback()
            except Exception:
                _log.exception("ui callback")

        timer.timeout.connect(fire)
        timer.start(int(ms))
        self._jobs.append(timer)
        return timer

    def after_idle(self, callback: Callback) -> QTimer:
        return self.after(0, callback)

    def after_cancel(self, job: object) -> None:
        if not isinstance(job, QTimer):
            raise ValueError("not a timer")
        if job is self._drain_timer:
            raise ValueError("not a scheduled job")
        try:
            job.stop()
        except RuntimeError:
            return
        self._drop(job)

    def cancel_all(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        for timer in list(self._jobs):
            try:
                timer.stop()
            except RuntimeError:
                continue
            self._drop(timer)

    def _drop(self, timer: QTimer) -> None:
        try:
            self._jobs.remove(timer)
        except ValueError:
            return
        timer.deleteLater()

    def _drain(self) -> None:
        while True:
            try:
                callback = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                _log.exception("ui callback")
