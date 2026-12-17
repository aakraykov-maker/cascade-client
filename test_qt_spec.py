"""Read both PyInstaller specs as text. Do not execute them."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPECS = ("Cascade.spec", "Cascade-laptop.spec")
EXCLUDES = (
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.QtPdf",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtMultimedia",
    "PySide6.QtVirtualKeyboard",
    "PySide6.QtGraphs",
)
HIDDEN = (
    "qt_ui",
    "qt_launch",
    "qt_scheduler",
    "qt_host",
    "qt_home",
    "qt_servers",
    "qt_direct",
    "qt_settings",
    "qt_tray",
    "qt_power",
    "qt_paste",
    "qt_tokens",
    "qt_flags",
)
LICENSE = ROOT / "licenses" / "lgpl-3.0.txt"


def main() -> None:
    for name in SPECS:
        text = (ROOT / name).read_text(encoding="utf-8")
        for item in EXCLUDES:
            if item not in text:
                raise SystemExit(f"{name} missing exclude {item}")
        if "opengl32sw.dll" not in text:
            raise SystemExit(f"{name} missing opengl32sw.dll")
        for item in HIDDEN:
            if f"'{item}'" not in text:
                raise SystemExit(f"{name} missing hiddenimport {item}")
        if "qt_gallery" in text:
            raise SystemExit(f"{name} freezes qt_gallery")
        if LICENSE.is_file() and "lgpl-3.0.txt" not in text:
            raise SystemExit(f"{name} missing lgpl-3.0.txt")
        if "COLLECT(" not in text:
            raise SystemExit(f"{name} is not onedir COLLECT")


if __name__ == "__main__":
    main()
