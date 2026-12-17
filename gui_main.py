"""GUI process entry."""

from __future__ import annotations

import sys

from app import enable_taskbar_icon
from gui_instance import claim_gui_mutex
from qt_launch import try_launch_qt


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    try:
        owned = claim_gui_mutex(after_update="--after-update" in args)
    except OSError:
        return 1
    if not owned:
        return 0
    enable_taskbar_icon()
    if try_launch_qt(args):
        return 0
    return 1
