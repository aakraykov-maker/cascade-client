"""Updater process entry. Does not import the GUI."""

from __future__ import annotations

import sys

from updater import main as apply_main


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    if len(args) >= 2 and args[1] == "--apply-payload":
        return apply_main(args[2:])
    if len(args) >= 2 and args[1] == "--apply-extracted":
        return apply_main(["--apply-extracted", *args[2:]])
    return 2
