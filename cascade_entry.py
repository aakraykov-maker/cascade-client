"""Process entry. The helper path must not import the GUI."""

from __future__ import annotations

import sys

_HELPER_FLAGS = ("--engine-helper", "--install-helper", "--stop-helper")


def entry_kind(argv: list[str]) -> str:
    if any(flag in argv for flag in _HELPER_FLAGS):
        return "helper"
    if any(arg.startswith("--apply-") for arg in argv):
        return "updater"
    return "gui"


_KIND = entry_kind(sys.argv)
if _KIND == "helper":
    from helper_main import main
elif _KIND == "updater":
    from updater_main import main
else:
    from gui_main import main

if __name__ == "__main__":
    raise SystemExit(main())
