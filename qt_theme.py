"""QSS from theme_tokens. No window logic."""

from __future__ import annotations

from theme_tokens import (
    BORDER,
    CYAN,
    ELECTRIC,
    FONT_SIZE_PX,
    FONT_UI,
    MUTED,
    OBSIDIAN,
    OBSIDIAN_RAISED,
    OBSIDIAN_SUNKEN,
    RADIUS_PX,
    TEXT,
)


def app_qss() -> str:
    return f"""
    QWidget {{
        background: {OBSIDIAN};
        color: {TEXT};
        font-family: "{FONT_UI}";
        font-size: {FONT_SIZE_PX}px;
    }}
    QMainWindow, QDialog, QMenu {{
        background: {OBSIDIAN};
        color: {TEXT};
    }}
    QMenu {{
        background: {OBSIDIAN_RAISED};
        border: 1px solid {BORDER};
        padding: 6px;
    }}
    QMenu::item {{
        padding: 8px 18px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background: {ELECTRIC};
        color: {TEXT};
    }}
    QPushButton {{
        background: {OBSIDIAN_RAISED};
        color: {TEXT};
        border: 1px solid {BORDER};
        border-radius: {RADIUS_PX}px;
        padding: 8px 14px;
    }}
    QPushButton:hover {{
        border-color: {CYAN};
    }}
    QPushButton#power_button {{
        background: transparent;
        border: none;
        padding: 0;
    }}
    QPushButton#nav_btn {{
        text-align: left;
        padding: 10px 14px;
        border: none;
        border-radius: 8px;
        color: {MUTED};
    }}
    QPushButton#nav_btn[selected="true"] {{
        background: {OBSIDIAN_RAISED};
        color: {CYAN};
    }}
    QLineEdit, QPlainTextEdit {{
        background: {OBSIDIAN_SUNKEN};
        border: 1px solid {BORDER};
        border-radius: 8px;
        padding: 8px;
        color: {TEXT};
        selection-background-color: {ELECTRIC};
    }}
    QCheckBox {{
        spacing: 8px;
    }}
    QListWidget {{
        background: {OBSIDIAN_RAISED};
        border: 1px solid {BORDER};
        border-radius: 8px;
        outline: none;
    }}
    QListWidget::item {{
        padding: 8px;
    }}
    QListWidget::item:selected {{
        background: {ELECTRIC};
    }}
    QLabel#muted {{
        color: {MUTED};
    }}
    QFrame#banner {{
        background: {OBSIDIAN_RAISED};
        border: 1px solid {CYAN};
        border-radius: 8px;
    }}
    QFrame#error_row {{
        background: {OBSIDIAN_RAISED};
        border: 1px solid {BORDER};
        border-radius: 8px;
    }}
    """
