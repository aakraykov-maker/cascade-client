"""GUI process entry."""

from __future__ import annotations

import sys

import tkinter as tk

from app import Controller, enable_taskbar_icon, run_selftest
from gui_instance import claim_gui_mutex


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    if "--selftest" in args:
        return run_selftest()
    try:
        owned = claim_gui_mutex(after_update="--after-update" in args)
    except OSError:
        return 1
    if not owned:
        return 0
    enable_taskbar_icon()
    root = tk.Tk()
    Controller(root)
    root.mainloop()
    return 0
