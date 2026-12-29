"""Log redaction. No network."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from unittest.mock import patch

import client_log
from client_log import RedactFormatter, setup_logger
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
    hy2_out = redact_text(
        "hysteria2://hy2-unit-auth@203.0.113.10:41821/?insecure=1 "
        "hy2://hy2-unit-auth@203.0.113.10:1"
    )
    expect("hy2-unit-auth" not in hy2_out, "hy2 password masked")
    expect("hysteria2://[redacted]" in hy2_out, "hysteria2 masked")
    expect("hy2://[redacted]" in hy2_out, "hy2 alias masked")
    expect("203.0.113.10" not in out, "ipv4 masked")
    expect("2001:db8::1" not in out, "ipv6 masked")
    expect("[redacted-id]" in out, "uuid placeholder")
    expect("[redacted-ip]" in out, "ip placeholder")
    stamped = redact_text("2026-12-12 22:06:00 start")
    expect("22:06:00" in stamped, "log time is not treated as ipv6")

    compressed_both = "peer 2001:db8:85a3::8a2e:370:7334 extra"
    both_out = redact_text(compressed_both)
    expect("2001:db8:85a3::8a2e:370:7334" not in both_out, "compressed both-sides masked")
    expect("8a2e:370:7334" not in both_out, "compressed both-sides tail masked")
    expect("[redacted-ip]" in both_out, "compressed both-sides placeholder")

    expect("::1" not in redact_text("loop ::1 end"), "leading-compressed ::1 masked")
    expect(redact_text("loop ::1 end") == "loop [redacted-ip] end", "::1 whole literal")
    expect(redact_text("none :: none") == "none [redacted-ip] none", "unspecified :: masked")
    expect("fe80::1" not in redact_text("link fe80::1 x"), "fe80::1 masked")

    full = "2001:0db8:0000:0000:0000:0000:0000:0001"
    expect(full not in redact_text(f"full {full} x"), "8-group ipv6 masked")

    mapped = redact_text("map ::ffff:192.0.2.1 x")
    expect("::ffff:192.0.2.1" not in mapped, "ipv4-mapped whole literal")
    expect("::ffff:" not in mapped, "ipv4-mapped prefix masked")
    expect("192.0.2.1" not in mapped, "ipv4-mapped ipv4 masked")
    expect(mapped == "map [redacted-ip] x", "ipv4-mapped one token")

    mapped_hex = redact_text("map ::ffff:c000:201 x")
    expect(mapped_hex == "map [redacted-ip] x", "ipv4-mapped two hextets one token")
    expect("c000:201" not in mapped_hex, "mapped hextet tail masked")

    expanded = "0:0:0:0:0:ffff:192.0.2.1"
    expanded_out = redact_text(f"x {expanded} y")
    expect(expanded_out == "x [redacted-ip] y", "expanded ipv4-mapped one token")
    expect("0:0:0:0:0:ffff:" not in expanded_out, "expanded mapped prefix masked")
    expect("ffff:" not in expanded_out, "expanded mapped hextets masked")
    expect("192.0.2.1" not in expanded_out, "expanded mapped dotted masked")
    expect(".0.2.1" not in expanded_out, "expanded mapped octets not left")

    v4tail = "2001:db8::192.0.2.1"
    v4tail_out = redact_text(f"x {v4tail} y")
    expect(v4tail_out == "x [redacted-ip] y", "compressed dotted-quad tail one token")
    expect("2001:db8::" not in v4tail_out, "compressed v4-embed prefix masked")
    expect("2001:db8" not in v4tail_out, "compressed v4-embed hextets masked")
    expect("192.0.2.1" not in v4tail_out, "compressed v4-embed dotted masked")
    expect(".0.2.1" not in v4tail_out, "compressed v4-embed octets not left")
    expect("192" not in v4tail_out, "first dotted octet not left as hextet")

    with TemporaryDirectory(prefix="cascade-redact-log-") as raw:
        os.environ["LOCALAPPDATA"] = raw
        name = "redact-exception-test"
        log = logging.getLogger(name)
        log.handlers.clear()
        with patch.object(client_log.version, "APP_VERSION", "0.1.2release"):
            log = setup_logger(name)
            try:
                raise RuntimeError(
                    "vless://00000000-0000-4000-8000-000000000000@203.0.113.10:443 "
                    "host 2001:db8::1"
                )
            except RuntimeError:
                log.exception("connect failed at 22:06:00")
            for handler in log.handlers:
                handler.flush()
                handler.close()
            log.handlers.clear()
        text = (Path(raw) / "CascadeClient" / "logs" / f"{name}.log").read_text(
            encoding="utf-8"
        )
        expect("vless://" in text, "vless marker remains as placeholder prefix")
        expect("vless://[redacted]" in text, "vless body masked in file")
        expect("203.0.113.10" not in text, "ipv4 masked in traceback file")
        expect("2001:db8::1" not in text, "ipv6 masked in traceback file")
        expect("22:06:00" in text, "HH:MM:SS intact in log file")
        expect("[redacted-ip]" in text, "ip placeholder in file")
        formatted = RedactFormatter("%(message)s").format(
            logging.LogRecord(
                name, logging.ERROR, __file__, 1, "plain 22:06:00", (), None
            )
        )
        expect("22:06:00" in formatted, "formatter keeps time")
    print("redact tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
