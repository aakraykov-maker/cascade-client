from __future__ import annotations

import queue

import tkinter as tk

from client_log import gui_logger


class TkScheduler:
    def __init__(self, root: tk.Tk) -> None:
        self._root = root
        self._queue: queue.Queue = queue.Queue()
        self._schedule_drain()

    def post(self, callback) -> None:
        self._queue.put(callback)

    def after(self, ms: int, callback):
        return self._root.after(ms, callback)

    def after_idle(self, callback):
        return self._root.after_idle(callback)

    def after_cancel(self, job) -> None:
        self._root.after_cancel(job)

    def _schedule_drain(self) -> None:
        try:
            self._root.after(30, self._drain)
        except tk.TclError:
            return

    def _drain(self) -> None:
        while True:
            try:
                callback = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                gui_logger().exception("ui callback")
        self._schedule_drain()
