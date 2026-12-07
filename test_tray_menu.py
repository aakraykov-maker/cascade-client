"""Tray flyout placement and Discord-like spec. Does not start a tunnel."""

from __future__ import annotations

from pathlib import Path

from app import (
    TRAY_MENU_BG,
    TRAY_MENU_FG,
    TRAY_MENU_HOVER,
    TRAY_MENU_ROW_PX,
    place_tray_menu,
)
from i18n import t


ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    work = (0, 0, 1920, 1040)
    width, height = 200, TRAY_MENU_ROW_PX * 3 + 30
    x, y = place_tray_menu(1880, 1070, width, height, work, gap=4)
    expect(y + height <= 1040 - 4, "menu stays above the taskbar")
    expect(y == 1040 - 4 - height, "opens upward against the work-area bottom")
    expect(x + width <= 1920 - 4, "menu stays on the work area horizontally")
    x2, y2 = place_tray_menu(40, 40, width, height, work, gap=4)
    expect(x2 >= 4 and y2 >= 4, "clamped into the work area")
    expect(y2 + height <= 1040, "top-of-screen click still on the work area")

    src = ROOT.joinpath("app.py").read_text(encoding="utf-8")
    expect("def place_tray_menu" in src, "placement helper")
    expect("def monitor_work_area" in src, "uses monitor work area")
    expect("tk.Menu(" not in src.split("def _tray_menu", 1)[1][:1200], "native Menu replaced")
    expect("LAMP_BAD" not in src.split("def _tray_menu", 1)[1][:2500], "quit is not error-red")
    expect(TRAY_MENU_BG == "#111214", "discord dark fill")
    expect(TRAY_MENU_FG == "#dbdee1", "light gray text")
    expect(TRAY_MENU_HOVER == "#35373c", "subtle hover")
    expect(TRAY_MENU_ROW_PX == 32, "row height")
    expect('("Segoe UI", 11)' in src, "Segoe UI ~14px")
    expect("SetWindowLongPtrW" not in src, "no Tk HWND subclass")
    expect(t("tray_open", "ru") == "Открыть", "ru open")
    expect(t("close_quit", "ru") == "Выключить", "ru quit")
    print("tray menu tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
