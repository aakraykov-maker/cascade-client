"""winutil helpers used by updater, setup, and engine. Does not terminate extra processes."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["CASCADE_SKIP_TUN"] = "1"

import winutil
from updater import pids_for_image


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    exe = Path(sys.executable)
    me = os.getpid()
    mine = winutil.pids_for_image(exe)
    expect(me in mine, "current interpreter listed without skip")
    skipped = winutil.pids_for_image(exe, skip_pid=me)
    expect(me not in skipped, "skip_pid omits current interpreter")
    updater_pids = pids_for_image(exe)
    expect(me not in updater_pids, "updater wrapper still skips self")
    setup_src = Path(__file__).resolve().parent.joinpath("installer", "thin_setup.py").read_text(
        encoding="utf-8"
    )
    expect("winutil.pids_for_image(exe)" in setup_src, "setup lists without skip_pid")
    expect("make_shortcut" in setup_src, "shortcut helper stays in setup")
    helper_src = Path(__file__).resolve().parent.joinpath("engine_helper.py").read_text(
        encoding="utf-8"
    )
    expect("Get-CimInstance" in helper_src, "CIM helper pids stay unique")
    expect("def _helper_pids" in helper_src, "helper pid helper remains")
    print("winutil tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
