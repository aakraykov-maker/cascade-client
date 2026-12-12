"""Redact secrets from log lines. No I/O."""

from __future__ import annotations

import re

_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_VLESS = re.compile(r"vless://\S+", re.I)
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_HEXTET = r"[0-9a-fA-F]{1,4}"
_DOTTED = r"(?:\d{1,3}\.){3}\d{1,3}"
_IPV6_V4 = re.compile(
    rf"(?<![\w:])(?:"
    rf"(?:{_HEXTET}:){{6}}{_DOTTED}"
    rf"|(?:{_HEXTET}:)+:(?:{_HEXTET}:)*{_DOTTED}"
    rf"|::(?:{_HEXTET}:)*{_DOTTED}"
    rf")(?![\d.])",
    re.I,
)
_IPV6 = re.compile(
    rf"(?<![\w:])(?:"
    rf"(?:{_HEXTET}:){{7}}{_HEXTET}"
    rf"|(?:{_HEXTET}:){{1,7}}:"
    rf"|:(?::{_HEXTET}){{1,7}}"
    rf"|(?:{_HEXTET}:)+(?::{_HEXTET})+"
    rf"|::"
    rf")(?![\w:])",
    re.I,
)


def redact_text(text: str) -> str:
    out = _VLESS.sub("vless://[redacted]", text)
    out = _UUID.sub("[redacted-id]", out)
    out = _IPV6_V4.sub("[redacted-ip]", out)
    out = _IPV6.sub("[redacted-ip]", out)
    out = _IPV4.sub("[redacted-ip]", out)
    return out
