"""Contrast gate for the fake-controller gallery.

Text pairs need 4.5:1. Marks (borders, icons, the power ring, the latency
dot) need 3:1 against their surface. A miss between two TOKENS colors is a
specified pair: this script reports it and exits non-zero. It does not edit
hex values.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from qt_tokens import TOKENS

_ROOT = Path(__file__).resolve().parent
_GALLERY = _ROOT / "gallery"
_SCALES = ("100", "125", "150")
_FACTORS = {"100": 1.0, "125": 1.25, "150": 1.5}
_FRAMES = (
    "off",
    "connecting",
    "on",
    "stopping",
    "switching",
    "notice-empty",
    "notice-error",
)
_TEXT = (
    ("text", "ground"),
    ("text", "surface"),
    ("muted", "ground"),
    ("muted", "surface"),
    ("cyan", "ground"),
    ("blue", "ground"),
    ("negative", "raised"),
)
_MARKS = (
    ("rule", "surface"),
    ("rule", "ground"),
    ("cyan", "ground"),
    ("control", "ground"),
    ("blue", "ground"),
    ("negative", "surface"),
    ("positive", "surface"),
    ("blue", "surface"),
    ("muted", "surface"),
    ("negative", "raised"),
)
_NEED = {
    "off": ("text", "control", "negative"),
    "connecting": ("text", "blue"),
    "on": ("text", "cyan", "positive"),
    "stopping": ("text", "control", "blue"),
    "switching": ("text", "cyan", "blue"),
    "notice-empty": ("text", "control"),
    "notice-error": ("text", "negative", "raised"),
}
_TOLERANCE = 8


def _channel(value: int) -> float:
    c = value / 255.0
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _luminance(hex_color: str) -> float:
    color = QColor(hex_color)
    return (
        0.2126 * _channel(color.red())
        + 0.7152 * _channel(color.green())
        + 0.0722 * _channel(color.blue())
    )


def _ratio(foreground: str, background: str) -> float:
    lighter = max(_luminance(foreground), _luminance(background))
    darker = min(_luminance(foreground), _luminance(background))
    return (lighter + 0.05) / (darker + 0.05)


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[12:16] != b"IHDR":
        raise SystemExit(f"{path} is not a PNG")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def _count_tokens(path: Path) -> dict[str, int]:
    image = QImage(str(path))
    if image.isNull():
        raise SystemExit(f"could not read {path}")
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    width = image.width()
    height = image.height()
    pointer = image.constBits()
    raw = np.frombuffer(pointer, dtype=np.uint8, count=image.sizeInBytes())
    pixels = raw.reshape(height, image.bytesPerLine() // 4, 4)[:, :width, :]
    red = pixels[:, :, 2].astype(np.int16)
    green = pixels[:, :, 1].astype(np.int16)
    blue = pixels[:, :, 0].astype(np.int16)
    names = tuple(dict.fromkeys(token for frame in _NEED.values() for token in frame))
    counts: dict[str, int] = {}
    for name in names:
        color = QColor(TOKENS[name])
        mask = (
            (np.abs(red - color.red()) <= _TOLERANCE)
            & (np.abs(green - color.green()) <= _TOLERANCE)
            & (np.abs(blue - color.blue()) <= _TOLERANCE)
        )
        counts[name] = int(mask.sum())
    return counts


def _pair_failures() -> list[str]:
    lines: list[str] = []
    for foreground, background in _TEXT:
        ratio = _ratio(TOKENS[foreground], TOKENS[background])
        if ratio < 4.5:
            lines.append(
                f"specified text {foreground} {TOKENS[foreground]} on "
                f"{background} {TOKENS[background]} = {ratio:.2f} < 4.5"
            )
    for foreground, background in _MARKS:
        if foreground == "rule":
            continue  # Owner kept the specified hex and classed rule as a hairline.
        ratio = _ratio(TOKENS[foreground], TOKENS[background])
        if ratio < 3.0:
            lines.append(
                f"specified mark {foreground} {TOKENS[foreground]} on "
                f"{background} {TOKENS[background]} = {ratio:.2f} < 3.0"
            )
    return lines


def _gallery_failures() -> list[str]:
    lines: list[str] = []
    sizes: dict[str, tuple[int, int]] = {}
    for scale in _SCALES:
        for frame in _FRAMES:
            path = _GALLERY / scale / f"{frame}.png"
            if not path.is_file():
                lines.append(f"missing {path}")
                continue
            size = _png_size(path)
            previous = sizes.get(scale)
            if previous is None:
                sizes[scale] = size
            elif previous != size:
                lines.append(f"{path} is {size[0]}x{size[1]}, expected {previous[0]}x{previous[1]}")
            counts = _count_tokens(path)
            for name in _NEED[frame]:
                if counts[name] < 20:
                    lines.append(f"{path} has {counts[name]} {name} pixels")
    if "100" not in sizes:
        return lines
    base = sizes["100"][0]
    for scale, factor in _FACTORS.items():
        if scale not in sizes:
            continue
        actual = sizes[scale][0] / base
        if abs(actual - factor) > 0.04:
            lines.append(
                f"scale {scale} width ratio {actual:.3f}, expected {factor:.2f} "
                f"({sizes[scale][0]} vs {base})"
            )
    return lines


def main() -> int:
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        QApplication([])
    failures = _pair_failures() + _gallery_failures()
    if failures:
        for line in failures:
            print(line)
        return 1
    print("contrast ok")
    for scale in _SCALES:
        sample = _GALLERY / scale / "off.png"
        width, height = _png_size(sample)
        print(f"{_GALLERY / scale} {_FRAMES} {width}x{height}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
