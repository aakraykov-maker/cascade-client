"""One Tk-thread queue. Workers post callables; the root.after loop drains them."""

from __future__ import annotations

from collections.abc import Callable
from queue import Empty, Queue
import tkinter as tk

DRAIN_MS = 150
ASK_ON_MAIN_TIMEOUT_SEC = 120.0


class UiPump:
    def __init__(self, root: tk.Tk, *, idle: Callable[[], None] | None = None) -> None:
        self.root = root
        self.idle = idle
        self.q: Queue = Queue()
        self._armed = False

    def post(self, fn: Callable[[], None]) -> None:
        self.q.put(fn)

    def start(self) -> None:
        if self._armed:
            return
        self._armed = True
        self._tick()

    def drain(self) -> None:
        while True:
            try:
                fn = self.q.get_nowait()
            except Empty:
                break
            fn()
        if self.idle is not None:
            self.idle()

    def _tick(self) -> None:
        try:
            self.drain()
            self.root.after(DRAIN_MS, self._tick)
        except tk.TclError:
            self._armed = False
