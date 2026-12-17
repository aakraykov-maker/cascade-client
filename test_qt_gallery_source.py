"""Read qt_gallery.py and reject helper, engine, and real-controller wiring.

Does not import or launch the gallery.
"""

from __future__ import annotations

from pathlib import Path

_GALLERY = Path(__file__).resolve().parent / "qt_gallery.py"
_BANNED = (
    "import app",
    "from app",
    "import engine",
    "engine_helper",
    "helper_call",
    "Controller(",
)


def main() -> int:
    text = _GALLERY.read_text(encoding="utf-8")
    for token in _BANNED:
        if token in text:
            raise SystemExit(f"qt_gallery.py contains {token!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
