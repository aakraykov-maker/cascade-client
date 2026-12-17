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
    body = source[source.find("def main(") :]
    expect(body.startswith("def main("), "main missing")
    selftest_at = body.find('"--selftest"')
    legacy_at = body.find('"--legacy-ui"')
    launch_at = body.find("try_launch_qt(")
    expect(selftest_at >= 0, "--selftest marker missing")
    expect(legacy_at >= 0, "--legacy-ui marker missing")
    expect(launch_at >= 0, "try_launch_qt call missing")
    expect(selftest_at < launch_at, "--selftest must be handled before try_launch_qt")
    expect("return" in body[legacy_at:launch_at], "--legacy-ui must skip the Qt call")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
