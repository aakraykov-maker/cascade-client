"""Log redaction. No network."""

from __future__ import annotations

from redact import redact_text


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    sample = (
        "user 00000000-0000-4000-8000-000000000000 "
        "vless://00000000-0000-4000-8000-000000000000@203.0.113.10:1 "
        "host 2001:db8::1"
    )
    out = redact_text(sample)
    expect("00000000" not in out, "uuid masked")
    expect("vless://[redacted]" in out, "vless masked")
    expect("203.0.113.10" not in out, "ipv4 masked")
    expect("2001:db8::1" not in out, "ipv6 masked")
    print("redact tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
