"""App version and comparison."""

from __future__ import annotations

import re
from pathlib import Path

APP_VERSION = "0.1.1releasefixtest.2"
VERSION_FILENAME = "cascade.version"
_TOKEN = re.compile(r"(\d+|[A-Za-z]+)")
_TEST_SUFFIX = re.compile(r"(?:\d|beta|fix|release)test(?:\.\d+)?$", re.IGNORECASE)


def strip_release_tag(value: str) -> str:
    text = value.strip()
    if text[:1] in "vV":
        return text[1:]
    return text


def program_version_path(install_dir: Path) -> Path:
    return Path(install_dir) / VERSION_FILENAME


def read_program_version(install_dir: Path) -> str | None:
    path = program_version_path(install_dir)
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text or None


def write_program_version(install_dir: Path, version: str) -> None:
    dest = Path(install_dir)
    dest.mkdir(parents=True, exist_ok=True)
    program_version_path(dest).write_text(strip_release_tag(version) + "\n", encoding="utf-8")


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


def is_test_version(value: str) -> bool:
    """True when the version ends in the test suffix, optionally plus .<digits>.

    Examples: 0.0.3betatest, 0.0.3betatest.1, 0.1.1releasetest.1,
    0.1.1releasefixtest.2. Words that merely contain those letters (latest,
    contest) are not test versions. 0.1.1release is not a test version.
    """
    text = strip_release_tag(value).casefold()
    return bool(_TEST_SUFFIX.search(text))
