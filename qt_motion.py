"""Shared motion timing for the Qt shell. One curve, painted on the widgets."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QEasingCurve, QPointF

# Press is the pointer response. Fast is the release. Base is a state blend.
# State is the connect arc closing into the ring.
PRESS_MS = 120
FAST_MS = 160
BASE_MS = 200
STATE_MS = 280
PRESS_SCALE = 0.97

# Ease-out cubic. The same control points for every widget transition.
EASE_OUT_CUBIC = ((0.23, 1.0), (0.32, 1.0))

# SPI_GETCLIENTAREAANIMATION. FALSE means the user turned off control animation.
SPI_GETCLIENTAREAANIMATION = 0x1042

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_SystemParametersInfoW = _user32.SystemParametersInfoW
_SystemParametersInfoW.argtypes = (
    wintypes.UINT,
    wintypes.UINT,
    ctypes.POINTER(wintypes.BOOL),
    wintypes.UINT,
)
_SystemParametersInfoW.restype = wintypes.BOOL


def ease_out_curve() -> QEasingCurve:
    """The one shared curve. Callers do not invent a second bezier."""
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    first, second = EASE_OUT_CUBIC
    curve.addCubicBezierSegment(
        QPointF(first[0], first[1]),
        QPointF(second[0], second[1]),
        QPointF(1.0, 1.0),
    )
    return curve


def animation_flag(ok: bool, enabled: bool) -> bool:
    """Map an SPI read to motion. A failed call keeps motion on."""
    if not ok:
        return True
    return bool(enabled)


def query_client_area_animation() -> bool:
    """Read the Windows client-area animation flag. Does not change it."""
    flag = wintypes.BOOL()
    ok = _SystemParametersInfoW(
        SPI_GETCLIENTAREAANIMATION,
        0,
        ctypes.byref(flag),
        0,
    )
    return animation_flag(bool(ok), bool(flag.value))


def client_area_animation_enabled() -> bool:
    """True when control animation is allowed. Tests replace the query."""
    return bool(query_client_area_animation())
