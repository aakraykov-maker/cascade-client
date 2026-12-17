"""Flat dark token stylesheet. Does not open a window or call DWM on a real HWND."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from qt_tokens import TOKENS, apply_dark_titlebar, qss

ROLES = (
    "ground",
    "surface",
    "raised",
    "active",
    "border",
    "rule",
    "control",
    "text",
    "muted",
    "faint",
    "cyan",
    "on_cyan",
    "cyan_tint",
    "blue",
    "blue_tint",
    "focus",
    "positive",
    "warning",
    "negative",
    "ink",
    "line",
    "accent",
    "ok",
    "bad",
    "wait",
)
_HEX = re.compile(r"#[0-9A-Fa-f]{3,8}")


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    expect(tuple(TOKENS) == ROLES, "token roles")
    sheet = qss()
    for role in ROLES:
        expect(TOKENS[role] in sheet, f"qss missing {role}")
    found = {color.upper() for color in _HEX.findall(sheet)}
    allowed = {color.upper() for color in TOKENS.values()}
    expect(found <= allowed, f"qss hex outside tokens: {sorted(found - allowed)}")
    expect(inspect.isfunction(apply_dark_titlebar), "apply_dark_titlebar")
    source = Path(__file__).with_name("qt_tokens.py").read_text(encoding="utf-8")
    expect(re.search(r"\b20\b", source) is not None, "attribute 20")
    expect(re.search(r"\b19\b", source) is not None, "attribute 19")
    expect(apply_dark_titlebar(0) is None, "missing window skip")
    print("qt tokens tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
