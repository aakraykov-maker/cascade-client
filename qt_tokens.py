"""Obsidian Cascade colors, type, and the Windows dark title bar. No widget tree."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget

# Dark theme only. Legacy keys (ink, line, accent, ok, bad, wait) alias the
# stage roles so existing widgets keep their lookups.
TOKENS: dict[str, str] = {
    "ground": "#0A0C0F",
    "surface": "#12151A",
    "raised": "#191D23",
    "active": "#1F242C",
    "border": "#232931",
    "rule": "#1A1F26",
    "control": "#5C6572",
    "text": "#EEF2F6",
    "muted": "#A3ADB9",
    "faint": "#7D8794",
    "cyan": "#22D3EE",
    "on_cyan": "#041016",
    "cyan_tint": "#0E2A31",
    "blue": "#5B8CFF",
    "blue_tint": "#141E36",
    "focus": "#7FB2FF",
    "positive": "#3FC07A",
    "warning": "#E0B341",
    "negative": "#F0616D",
    "ink": "#EEF2F6",
    "line": "#232931",
    "accent": "#22D3EE",
    "ok": "#3FC07A",
    "bad": "#F0616D",
    "wait": "#5B8CFF",
}

TYPE_SCALE = (12, 14, 16, 20, 24, 28)
FONT_FAMILIES = ("Segoe UI Variable", "Segoe UI")

# Card, row, and control radii are already used below. pill is the full
# round; this slice has no chip, thumb, or status pill to apply it to.
RADII = {"card": 16, "row": 12, "control": 10, "pill": 999}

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


def ui_font(
    px: int,
    *,
    weight: QFont.Weight = QFont.Weight.Normal,
    tabular: bool = False,
) -> QFont:
    """Segoe UI Variable, then Segoe UI. Tabular digits when numbers update."""
    font = QFont()
    font.setFamilies(list(FONT_FAMILIES))
    font.setPixelSize(px)
    font.setWeight(weight)
    if tabular:
        font.setFeature(QFont.Tag("tnum"), 1)
    return font


def floating_shadow(widget: QWidget) -> None:
    """Soft shadow for a menu, toast, or popover. In-window cards stay flat."""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(28)
    effect.setOffset(0, 8)
    effect.setColor(QColor(0, 0, 0, 160))
    widget.setGraphicsEffect(effect)


def qss() -> str:
    """Flat dark stylesheet. Every hex color is a TOKENS value."""
    ground = TOKENS["ground"]
    surface = TOKENS["surface"]
    raised = TOKENS["raised"]
    active = TOKENS["active"]
    border = TOKENS["border"]
    rule = TOKENS["rule"]
    control = TOKENS["control"]
    text = TOKENS["text"]
    muted = TOKENS["muted"]
    faint = TOKENS["faint"]
    cyan = TOKENS["cyan"]
    on_cyan = TOKENS["on_cyan"]
    cyan_tint = TOKENS["cyan_tint"]
    blue = TOKENS["blue"]
    blue_tint = TOKENS["blue_tint"]
    focus = TOKENS["focus"]
    positive = TOKENS["positive"]
    warning = TOKENS["warning"]
    negative = TOKENS["negative"]
    radius_card = RADII["card"]
    radius_row = RADII["row"]
    radius_control = RADII["control"]
    return f"""
QWidget, QMainWindow, QDialog {{
    background-color: {ground};
    color: {text};
    font-family: "Segoe UI Variable", "Segoe UI";
    font-size: 14px;
}}
QLabel {{
    background-color: transparent;
    color: {text};
}}
QLabel[role="muted"], QLabel:disabled {{
    color: {muted};
}}
QLabel[role="faint"] {{
    color: {faint};
    background-color: transparent;
}}
QLabel[role="ok"] {{
    color: {positive};
    background-color: transparent;
}}
QLabel[role="bad"] {{
    color: {negative};
    background-color: transparent;
}}
QLabel[role="wait"] {{
    color: {blue};
    background-color: transparent;
}}
QLabel[role="warning"] {{
    color: {warning};
    background-color: transparent;
}}
QLabel[role="reach"], QLabel[role="power"] {{
    color: {cyan};
    background-color: transparent;
}}
QLabel#statusLabel {{
    font-size: 24px;
    font-weight: 600;
}}
QLabel#sublineLabel, QLabel#routeLabel, QLabel#detailLabel, QLabel#sessionLabel {{
    font-size: 14px;
}}
QLabel#speedLabel, QLabel#configNameLabel {{
    font-size: 16px;
}}
QFrame {{
    background-color: transparent;
    color: {text};
    border: none;
}}
QFrame#noticeSlot {{
    background-color: {raised};
    border-radius: {radius_row}px;
}}
QFrame#statsStrip {{
    background-color: {surface};
    border: 1px solid {rule};
    border-radius: {radius_card}px;
}}
QFrame#serverRow {{
    background-color: {surface};
    border: 1px solid {rule};
    border-radius: {radius_row}px;
}}
QGroupBox {{
    background-color: {surface};
    color: {text};
    border: 1px solid {rule};
    border-radius: {radius_card}px;
}}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QAbstractSpinBox {{
    background-color: {surface};
    color: {text};
    border: 1px solid {border};
    border-radius: {radius_control}px;
    padding: 8px 12px;
    selection-background-color: {blue_tint};
    selection-color: {text};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
    border: 1px solid {focus};
}}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QComboBox:disabled {{
    color: {faint};
    border: 1px solid {rule};
}}
QPushButton {{
    background-color: {surface};
    color: {text};
    border: 1px solid {border};
    border-radius: {radius_control}px;
    padding: 8px 16px;
    min-height: 36px;
}}
QPushButton:focus {{
    border: 1px solid {focus};
}}
QPushButton:disabled {{
    color: {faint};
    border: 1px solid {rule};
}}
QPushButton[role="primary"] {{
    background-color: {cyan};
    color: {on_cyan};
    border: none;
}}
QPushButton[role="power"] {{
    background-color: {ground};
    color: {text};
    border: 1px solid {cyan};
}}
QMenuBar, QStatusBar {{
    background-color: {ground};
    color: {text};
    border: none;
}}
QMenu, QToolTip {{
    background-color: {raised};
    color: {text};
    border: 1px solid {border};
    border-radius: {radius_row}px;
    padding: 4px;
}}
QMenu::item {{
    padding: 8px 16px;
    border-radius: 8px;
    background-color: transparent;
    color: {text};
}}
QMenu::item:selected {{
    background-color: {active};
    color: {text};
}}
QMenu::item:disabled {{
    color: {faint};
    background-color: transparent;
}}
QScrollBar:vertical, QScrollBar:horizontal {{
    background-color: {ground};
    border: none;
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background-color: {control};
    border-radius: 4px;
}}
QListWidget {{
    background-color: {surface};
    color: {text};
    border: 1px solid {rule};
    border-radius: {radius_row}px;
    outline: none;
}}
QListWidget::item {{
    padding: 8px 12px;
    border-radius: {radius_row}px;
}}
QListWidget::item:selected {{
    background-color: {active};
    color: {text};
}}
QListWidget:focus {{
    border: 1px solid {focus};
}}
QTabWidget::pane {{
    border: none;
    background: {ground};
}}
QTabBar::tab {{
    background: {ground};
    color: {muted};
    border: none;
    border-bottom: 2px solid {rule};
    min-height: 44px;
    padding: 0 12px;
    font-size: 14px;
}}
QTabBar::tab:selected {{
    color: {text};
    background: {ground};
    border-bottom: 2px solid {cyan};
}}
QFrame#noticeSlot[kind="ok"] {{
    background-color: {cyan_tint};
}}
QFrame#noticeSlot[kind="wait"] {{
    background-color: {raised};
}}
QFrame#noticeSlot[empty="true"] {{
    background-color: transparent;
}}
QTabBar::tab:focus {{
    color: {text};
    border-bottom: 2px solid {focus};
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
