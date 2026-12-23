"""Helper PID discovery. Does not start Cascade, the helper task, or TUN."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from engine_helper import (
    _helper_pids,
    _is_helper_pid,
    _process_command_line,
    _process_image_path,
    helper_image_path,
)

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _spawn(flag: str | None) -> subprocess.Popen:
    args = [sys.executable, "-c", "import time; time.sleep(20)"]
    if flag:
        args.append(flag)
    return subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _assert_source() -> None:
    helper = (ROOT / "engine_helper.py").read_text(encoding="utf-8")
    start = helper.find("def _snapshot_pids")
    end = helper.find("def _terminate_pid")
    body = helper[start:end]
    folded = body.casefold()
    expect("powershell" not in folded, "pid discovery does not use powershell")
    expect("get-ciminstance" not in folded, "pid discovery does not use wmi")
    expect("win32_process" not in folded, "pid discovery does not query win32_process")
    expect("CreateToolhelp32Snapshot" in body, "pid discovery uses Toolhelp")
    expect("QueryFullProcessImageNameW" in helper, "image path uses QueryFullProcessImageNameW")
    expect("--engine-helper" in body, "pid discovery still requires the helper flag")
    expect("helper_image_path" in body, "pid discovery matches this app image")


def _assert_match_rules() -> None:
    image = helper_image_path()
    expect(image == os.path.normcase(os.path.abspath(sys.executable)), "source image is this python")
    helper = _spawn("--engine-helper")
    gui = _spawn(None)
    other = _spawn("--engine-helper")
    try:
        deadline = time.time() + 5
        while time.time() < deadline:
            if _process_command_line(helper.pid) and _process_command_line(gui.pid):
                break
            time.sleep(0.05)
        expect("--engine-helper" in _process_command_line(helper.pid), "child helper flag is readable")
        expect("--engine-helper" not in _process_command_line(gui.pid), "gui-like child has no helper flag")
        expect(_is_helper_pid(helper.pid, image), "same image plus helper flag matches")
        expect(not _is_helper_pid(gui.pid, image), "same image without helper flag is not a helper")
        expect(
            not _is_helper_pid(helper.pid, os.path.normcase(r"C:\Other\Cascade.exe")),
            "helper flag on another path is ignored",
        )
        found = set(_helper_pids())
        expect(helper.pid in found, "live discovery finds this helper child")
        expect(gui.pid not in found, "live discovery does not take the gui-like child")
        expect(other.pid in found, "second helper child of this image is found")
        with patch("engine_helper._process_command_line", return_value=""):
            expect(not _is_helper_pid(helper.pid, image), "unreadable command line is not a helper")
        with patch("engine_helper._process_image_path", return_value=r"C:\Other\python.exe"):
            expect(not _is_helper_pid(helper.pid, image), "another image is not this helper")
        expect(_process_image_path(helper.pid), "QueryFullProcessImageNameW returns a path")
    finally:
        for proc in (helper, gui, other):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def main() -> int:
    _assert_source()
    _assert_match_rules()
    print("helper pid tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
