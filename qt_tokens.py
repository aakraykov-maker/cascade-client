"""Flat dark role colors and a Windows dark title bar. No widget tree."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

# One accent hue. Status roles are ok / bad / wait, not a second palette.
TOKENS: dict[str, str] = {
    "ground": "#141416",
    "ink": "#F1F0EE",
    "muted": "#A39F98",
    "line": "#34322F",
    "accent": "#3E82DE",
    "ok": "#3EAF78",
    "bad": "#D45C56",
    "wait": "#C9963A",
}

# DWMWA_USE_IMMERSIVE_DARK_MODE, then the pre-20H1 value if that call fails.
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19

_dwmapi = ctypes.WinDLL("dwmapi")
_DwmSetWindowAttribute = _dwmapi.DwmSetWindowAttribute
_DwmSetWindowAttribute.argtypes = (
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
)
_DwmSetWindowAttribute.restype = ctypes.c_long


def qss() -> str:
    """Flat dark stylesheet. Every hex color is a TOKENS value."""
    ground = TOKENS["ground"]
    ink = TOKENS["ink"]
    muted = TOKENS["muted"]
    line = TOKENS["line"]
    accent = TOKENS["accent"]
    ok = TOKENS["ok"]
    bad = TOKENS["bad"]
    wait = TOKENS["wait"]
    return f"""
QWidget, QMainWindow, QDialog {{
    background-color: {ground};
    color: {ink};
    font-family: "Segoe UI";
    font-size: 16px;
}}
QLabel {{
    background-color: {ground};
    color: {ink};
}}
QLabel[role="muted"], QLabel:disabled {{
    color: {muted};
}}
QLabel[role="ok"] {{
    color: {ok};
    background-color: {ground};
}}
QLabel[role="bad"] {{
    color: {bad};
    background-color: {ground};
}}
QLabel[role="wait"] {{
    color: {wait};
    background-color: {ground};
}}
QLabel[role="reach"], QLabel[role="power"] {{
    color: {accent};
    background-color: {ground};
}}
QFrame, QGroupBox {{
    background-color: {ground};
    color: {ink};
    border: 1px solid {line};
}}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QAbstractSpinBox {{
    background-color: {ground};
    color: {ink};
    border: 1px solid {line};
    selection-background-color: {accent};
    selection-color: {ground};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
    border: 1px solid {accent};
}}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QComboBox:disabled {{
    color: {muted};
    border: 1px solid {line};
}}
QPushButton {{
    background-color: {ground};
    color: {ink};
    border: 1px solid {line};
    padding: 8px 16px;
}}
QPushButton:focus {{
    border: 1px solid {accent};
}}
QPushButton:disabled {{
    color: {muted};
    border: 1px solid {line};
}}
QPushButton[role="power"] {{
    background-color: {ground};
    color: {ink};
    border: 1px solid {accent};
}}
QMenuBar, QMenu, QStatusBar, QToolTip {{
    background-color: {ground};
    color: {ink};
    border: 1px solid {line};
}}
QMenu::item:selected {{
    background-color: {line};
    color: {ink};
}}
QScrollBar:vertical, QScrollBar:horizontal {{
    background-color: {ground};
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background-color: {line};
}}
"""


def apply_dark_titlebar(hwnd: int) -> None:
    """Ask DWM for a dark title bar. Skips a missing window. Does not subclass."""
    if hwnd <= 0:
        return
    use_dark = ctypes.c_int(1)
    result = _DwmSetWindowAttribute(
        wintypes.HWND(hwnd),
        _DWMWA_USE_IMMERSIVE_DARK_MODE,
        ctypes.byref(use_dark),
        ctypes.sizeof(use_dark),
    )
    if result != 0:
        _DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            _DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1,
            ctypes.byref(use_dark),
            ctypes.sizeof(use_dark),
        )
