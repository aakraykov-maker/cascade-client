"""Checkbox and text values the controller already reads and writes."""

from __future__ import annotations

from collections.abc import Callable


class Flag:
    """Boolean value with get/set. on_change runs after a real change."""

    def __init__(self, value: object = False) -> None:
        self._value = bool(value)
        self.on_change: Callable[[bool], None] | None = None
        self._read: Callable[[], object] | None = None
        self._write: Callable[[bool], None] | None = None
        self._writing = False

    def bind(self, read: Callable[[], object], write: Callable[[bool], None]) -> None:
        self._read = read
        self._write = write

    def get(self) -> object:
        if self._read is not None:
            return bool(self._read())
        return self._value

    def set(self, value: object) -> None:
        new = bool(value)
        if self._writing:
            self._value = new
            return
        previous = bool(self.get())
        self._value = new
        if new == previous:
            return
        self._writing = True
        try:
            if self._write is not None:
                self._write(new)
            callback = self.on_change
            if callback is not None:
                callback(new)
        finally:
            self._writing = False


class TextValue:
    """String value with get/set."""

    def __init__(self, value: object = "") -> None:
        self._value = "" if value is None else str(value)

    def get(self) -> str:
        return self._value

    def set(self, value: object) -> None:
        self._value = "" if value is None else str(value)
