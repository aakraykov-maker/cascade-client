"""Virtual-key paste filter. Does not open a tunnel or a real profile."""

from __future__ import annotations

import os
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QGuiApplication, QKeyEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit

from i18n import t as i18n_t
from qt_paste import PasteFilter, first_vless_line, paste_action
from store import get_language

DUMMY = "vless://paste-selftest-not-a-real-link"
SECOND = "vless://second-line-not-kept"


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def key_event(vk: int, modifiers: Qt.KeyboardModifier, text: str = "") -> QKeyEvent:
    return QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_unknown,
        modifiers,
        0,
        vk,
        0,
        text,
    )


def main() -> int:
    expect(paste_action(0x56, control=True, shift=False) == "paste", "ctrl+v virtual key")
    expect(paste_action(0x56, control=True, shift=True) == "paste", "ctrl+shift+v")
    expect(paste_action(0x56, control=False, shift=False) is None, "v without control")
    expect(paste_action(ord("м"), control=True, shift=False) is None, "cyrillic em")
    expect(paste_action(0x2D, control=False, shift=True) == "paste", "shift+insert")
    expect(paste_action(0x2D, control=True, shift=False) is None, "ctrl+insert")
    expect(paste_action(0x5D, control=False, shift=False) == "menu", "apps key")
    expect(paste_action(0x5D, control=True, shift=True) == "menu", "apps with modifiers")

    blob = f'"{DUMMY}\n{SECOND}"'
    got = first_vless_line(blob)
    expect(got == DUMMY, "first vless line")
    expect(SECOND not in got, "second line absent")
    expect(first_vless_line("  hello  ") == "hello", "plain fallback")
    hy2 = "hysteria2://hy2-unit-auth@example.invalid:41821/?insecure=1#mylaptop"
    expect(first_vless_line(f'note\n{hy2}\n') == hy2, "first hysteria2 line")
    expect(
        first_vless_line("hy2://hy2-unit-auth@example.invalid:1#x")
        == "hy2://hy2-unit-auth@example.invalid:1#x",
        "hy2 alias line",
    )

    source = Path(__file__).with_name("qt_paste.py").read_text(encoding="utf-8")
    expect("SetWindowLongPtrW" not in source, "source has no SetWindowLongPtrW")

    app = QApplication.instance() or QApplication([])
    PasteFilter(app)
    clip = QGuiApplication.clipboard()
    previous = clip.text()
    try:
        edit = QTextEdit()
        edit.show()
        line = QLineEdit()
        line.show()
        app.processEvents()

        clip.setText(DUMMY)
        edit.setFocus()
        app.sendEvent(edit.viewport(), key_event(0x56, Qt.KeyboardModifier.ControlModifier, "м"))
        expect(edit.toPlainText() == DUMMY, "text edit paste")

        edit.selectAll()
        app.sendEvent(edit, key_event(0x2D, Qt.KeyboardModifier.ShiftModifier))
        expect(edit.toPlainText() == DUMMY, "shift+insert replaces selection")

        line.setText("old-text")
        line.selectAll()
        line.setFocus()
        app.sendEvent(line, key_event(ord("м"), Qt.KeyboardModifier.ControlModifier, "м"))
        expect(line.text() == "old-text", "cyrillic em does not paste")
        expect(DUMMY not in line.text(), "cyrillic em leaves the line")

        line.selectAll()
        app.sendEvent(line, key_event(0x56, Qt.KeyboardModifier.ControlModifier, "м"))
        expect(line.text() == DUMMY, "line edit replaces selection")

        menu_line = QLineEdit()
        menu_line.show()
        app.processEvents()
        app.sendEvent(
            menu_line,
            QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse,
                QPoint(4, 4),
                menu_line.mapToGlobal(QPoint(4, 4)),
            ),
        )
        app.processEvents()
        popup = QApplication.activePopupWidget()
        expect(popup is not None, "context menu opened")
        actions = popup.actions()
        expect(len(actions) == 1, "one menu action")
        expect(actions[0].text() == i18n_t("paste", get_language()), "menu uses t(paste)")
        actions[0].trigger()
        app.processEvents()
        expect(menu_line.text() == DUMMY, "menu paste")
        popup.close()
        app.processEvents()

        apps_line = QLineEdit()
        apps_line.show()
        app.processEvents()
        app.sendEvent(apps_line, key_event(0x5D, Qt.KeyboardModifier.NoModifier))
        app.processEvents()
        apps_popup = QApplication.activePopupWidget()
        expect(apps_popup is not None, "apps key opens menu")
        expect(apps_popup.actions()[0].text() == i18n_t("paste", get_language()), "apps menu label")
        apps_popup.close()
    finally:
        clip.setText(previous)
    print("qt paste tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
