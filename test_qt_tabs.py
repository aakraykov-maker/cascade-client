"""Offscreen checks that the four top tabs share the window width.

A fake controller. No helper, no network, no TUN.
"""

from __future__ import annotations

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionTab, QWidget

import store
from qt_ui import CascadeQtUI, _WINDOW_H, _WINDOW_MIN_H, _WINDOW_MIN_W, _WINDOW_W

_RU = ("Главная", "Серверы", "Напрямую", "Настройки")
_EN = ("Home", "Servers", "Direct", "Settings")


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


class _Fake:
    """Not a Controller. No helper and no network."""

    def __init__(self) -> None:
        self.settings: dict = {}

    def _post_ui(self, callback) -> None:
        callback()

    def on_connect_press(self) -> None:
        return None

    def on_connect_release(self) -> None:
        return None


def _row(ui: CascadeQtUI) -> tuple[list[int], int]:
    bar = ui.tabs.tabBar()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()
    _assert(bar.count() == 4, f"expected four tabs, got {bar.count()}")
    widths = [bar.tabRect(index).width() for index in range(bar.count())]
    inner = bar.contentsRect().width()
    total = sum(widths)
    _assert(abs(total - inner) <= 2, f"tabs {widths} sum {total} inner {inner}")
    _assert(bar.tabAt(QPoint(1, max(1, bar.height() // 2))) == 0, "left edge is not the first tab")
    right = max(1, bar.width() - 2)
    _assert(
        bar.tabAt(QPoint(right, max(1, bar.height() // 2))) == 3,
        f"right edge x={right} is not the last tab",
    )
    return widths, inner


def _require_whole(ui: CascadeQtUI, expected: tuple[str, ...], where: str) -> None:
    bar = ui.tabs.tabBar()
    rows = _elision(ui)
    _assert(len(rows) == len(expected), f"{where} has {len(rows)} labels")
    print(
        f"{where} font={bar.font().pixelSize()} icon={bar.iconSize().width()} "
        f"family={bar.font().family()!r} height={bar.height()}"
    )
    for (text, shown, clipped), want in zip(rows, expected, strict=True):
        print(f"{where} {text!r} -> {shown!r}")
        _assert(text == want, f"{where} label {text!r} != {want!r}")
        _assert(not clipped, f"{where} elided {text!r} -> {shown!r}")


def _elision(ui: CascadeQtUI) -> list[tuple[str, str, bool]]:
    bar = ui.tabs.tabBar()
    metrics = bar.fontMetrics()
    rows: list[tuple[str, str, bool]] = []
    for index in range(bar.count()):
        option = QStyleOptionTab()
        bar.initStyleOption(option, index)
        rect = bar.style().subElementRect(QStyle.SubElement.SE_TabBarTabText, option, bar)
        text = bar.tabText(index)
        shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, rect.width()))
        rows.append((text, shown, shown != text))
    return rows


def main() -> int:
    previous = store._language_cache
    store._language_cache = "ru"
    try:
        return _run()
    finally:
        store._language_cache = previous


def _run() -> int:
    app = QApplication.instance() or QApplication([])
    host = QWidget()
    controller = _Fake()
    _assert(type(controller).__name__ != "Controller", "fake is a Controller")
    _assert(not hasattr(controller, "helper"), "fake has a helper")

    ui = CascadeQtUI(host, controller, skip_update=True)
    _assert(host.minimumWidth() == _WINDOW_MIN_W, "minimum width changed")
    _assert(host.minimumHeight() == _WINDOW_MIN_H, "minimum height changed")
    _assert(ui.tabs.objectName() == "mainTabs", "mainTabs missing")

    host.show()
    app.processEvents()
    _assert(host.width() == _WINDOW_W, f"default width {host.width()}")
    _assert(host.height() == _WINDOW_H, f"default height {host.height()}")

    narrow, narrow_inner = _row(ui)
    print(f"default widths={narrow} inner={narrow_inner}")
    _require_whole(ui, _RU, "400 ru")

    host.resize(800, _WINDOW_H)
    app.processEvents()
    wide, wide_inner = _row(ui)
    print(f"wide widths={wide} inner={wide_inner}")
    _assert(all(wide[index] > narrow[index] for index in range(4)), f"wide {wide} not above default {narrow}")
    _require_whole(ui, _RU, "800 ru")

    ui.tabs.setCurrentIndex(2)
    app.processEvents()
    _assert(ui.tabs.currentIndex() == 2, "selected tab did not stick")
    selected, _inner = _row(ui)
    _assert(selected == wide, f"selection changed widths {selected} vs {wide}")

    host.resize(_WINDOW_MIN_W, _WINDOW_MIN_H)
    app.processEvents()
    minimum, minimum_inner = _row(ui)
    print(f"minimum widths={minimum} inner={minimum_inner}")
    _require_whole(ui, _RU, "380 ru")

    store._language_cache = "en"
    ui.retranslate()
    app.processEvents()
    english, english_inner = _row(ui)
    print(f"380 en widths={english} inner={english_inner}")
    _require_whole(ui, _EN, "380 en")

    host.resize(_WINDOW_W, _WINDOW_H)
    app.processEvents()
    english_default, english_default_inner = _row(ui)
    print(f"400 en widths={english_default} inner={english_default_inner}")
    _require_whole(ui, _EN, "400 en")

    host.resize(800, _WINDOW_H)
    app.processEvents()
    english_wide, _inner = _row(ui)
    _require_whole(ui, _EN, "800 en")
    _assert(
        all(english_wide[index] > english[index] for index in range(4)),
        f"english wide {english_wide} not above 380 {english}",
    )
    print("qt tab stretch tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
