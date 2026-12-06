"""Local checks for version.py. Run: python test_version.py"""

from __future__ import annotations

from version import APP_VERSION, compare, is_newer, parse_version


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    expect(APP_VERSION == "0.0.2fix", "APP_VERSION")
    expect(parse_version("0.0.2") == (0, 0, 2), "parse 0.0.2")
    expect(parse_version("v0.0.2") == (0, 0, 2), "parse v0.0.2")
    expect(parse_version("0.0.2fix") == (0, 0, 2, "fix"), "parse 0.0.2fix")
    expect(parse_version("0.0.2fix2") == (0, 0, 2, "fix", 2), "parse 0.0.2fix2")
    expect(compare("0.0.2", "0.0.2") == 0, "equal")
    expect(compare("v0.0.2", "0.0.2") == 0, "v equal")
    expect(compare("0.0.2", "0.0.2fix") == -1, "0.0.2 < 0.0.2fix")
    expect(compare("0.0.2fix", "0.0.2fix2") == -1, "0.0.2fix < 0.0.2fix2")
    expect(compare("0.0.2fix2", "0.0.3") == -1, "0.0.2fix2 < 0.0.3")
    expect(compare("0.0.2fix", "0.0.2") == 1, "suffix newer")
    expect(compare("0.0.2", "0.0.3") == -1, "2 < 3")
    expect(not is_newer("0.0.2", "0.0.2"), "same is not newer")
    expect(not is_newer("0.0.2", "0.0.2fix"), "older remote")
    expect(is_newer("0.0.2fix", "0.0.2"), "suffix newer remote")
    expect(is_newer("0.0.3", "0.0.2fix2"), "0.0.3 newer remote")
    expect(compare("0.0.2FIX", "0.0.2fix") == 0, "casefold letters")
    print("version tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
