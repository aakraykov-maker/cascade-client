"""Qt shell strings for the future PySide6 UI. Does not start a tunnel."""

from __future__ import annotations

from i18n import t


PAIRS: dict[str, tuple[str, str]] = {
    "status_processing": ("Обработка", "Processing"),
    "nav_servers": ("Серверы", "Servers"),
    "nav_direct": ("Напрямую", "Direct"),
    "tray_cancel": ("Отменить подключение", "Cancel connection"),
    "paste_clipboard": ("Вставить из буфера", "Paste from clipboard"),
    "about_qt": (
        "Интерфейс использует Qt / PySide6 по лицензии LGPL; в разделе «О программе» можно открыть файл лицензии.",
        "The interface uses Qt / PySide6 under the LGPL; About can open the license file.",
    ),
}


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    for key, (ru, en) in PAIRS.items():
        expect(t(key, "ru") == ru, f"ru {key}")
        expect(t(key, "en") == en, f"en {key}")
    expect(t("nav_home", "ru") == "⌂  Главная", "ru nav_home unchanged")
    expect(t("nav_home", "en") == "⌂  Home", "en nav_home unchanged")
    expect(t("nav_settings", "ru") == "⚙  Настройки", "ru nav_settings unchanged")
    expect(t("nav_settings", "en") == "⚙  Settings", "en nav_settings unchanged")
    print("qt i18n tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
