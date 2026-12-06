"""App version and comparison."""

from __future__ import annotations

import re

APP_VERSION = "0.0.2fix"
_TOKEN = re.compile(r"(\d+|[A-Za-z]+)")


def parse_version(value: str) -> tuple:
    text = value[1:] if value[:1] in "vV" else value
    tokens: list[int | str] = []
    for part in _TOKEN.findall(text):
        if part.isdigit():
            tokens.append(int(part, 10))
        else:
            tokens.append(part)
    return tuple(tokens)


def compare(left: str, right: str) -> int:
    a = parse_version(left)
    b = parse_version(right)
    n = max(len(a), len(b))
    for i in range(n):
        if i >= len(a):
            return -1
        if i >= len(b):
            return 1
        x, y = a[i], b[i]
        if isinstance(x, int) and isinstance(y, int):
            if x == y:
                continue
            return -1 if x < y else 1
        if isinstance(x, str) and isinstance(y, str):
            xf, yf = x.casefold(), y.casefold()
            if xf == yf:
                continue
            return -1 if xf < yf else 1
        return -1 if isinstance(x, int) else 1
    return 0


def is_newer(remote: str, local: str) -> bool:
    return compare(remote, local) > 0
