"""GUI entry order. Reads gui_main.py as text. Does not launch Qt or the client."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    source = (ROOT / "gui_main.py").read_text(encoding="utf-8")
    expect("import PySide6" not in source, "import PySide6 must be absent")
    expect("import tkinter" not in source, "tkinter import")
    expect("--legacy-ui" not in source, "--legacy-ui")
    expect("_run_tk" not in source, "_run_tk")
    body = source[source.find("def main(") :]
    expect(body.startswith("def main("), "main missing")
    mutex_at = body.find("claim_gui_mutex(")
    launch_at = body.find("try_launch_qt(")
    expect(mutex_at >= 0, "claim_gui_mutex call missing")
    expect(launch_at >= 0, "try_launch_qt call missing")
    expect(mutex_at < launch_at, "mutex must run before try_launch_qt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
