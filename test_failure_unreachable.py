"""Unreachable failure text in both languages. Does not start a tunnel."""

from __future__ import annotations

import os

os.environ["CASCADE_SKIP_TUN"] = "1"

import store  # noqa: E402
from app import Controller  # noqa: E402

RU = "Сервер не отвечает. Проверьте интернет или попробуйте позже."
EN = "The server is not responding. Check your internet connection or try again later."


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    previous = store._language_cache
    try:
        store._language_cache = "ru"
        ru = Controller._failure_text(None, {"reason": "unreachable"})
        expect(ru == RU, f"ru unreachable: {ru!r}")
        store._language_cache = "en"
        en = Controller._failure_text(None, {"reason": "unreachable"})
        expect(en == EN, f"en unreachable: {en!r}")
    finally:
        store._language_cache = previous
    print("unreachable failure text ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
