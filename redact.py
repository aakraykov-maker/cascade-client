"""Redact secrets from log lines. No I/O."""

from __future__ import annotations

import re

_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_VLESS = re.compile(r"vless://\S+", re.I)
_HY2 = re.compile(r"(?:hysteria2|hy2)://\S+", re.I)
_PEM_PRIVATE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_SECRET_FIELD = re.compile(
    r"(?i)"
    r"((?:[\"']?)[\w.-]*?(?:password|passwd|pwd|token|secret|private[_-]?key|api[_-]?key)(?:[\"']?)"
    r"\s*[=:]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|\S+)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+\S+")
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


_FILE_SUFFIX = frozenset({
    "bat",
    "cmd",
    "dll",
    "exe",
    "ico",
    "json",
    "log",
    "png",
    "ps1",
    "py",
    "sig",
    "sys",
    "tmp",
    "txt",
    "xml",
    "zip",
})
_HOST = re.compile(
    r"\b(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}\b"
)


def redact_secrets(text: str) -> str:
    """Strip keys, links, passwords, tokens, and UUIDs. Leaves IPs and hosts."""
    out = _PEM_PRIVATE.sub("[redacted-key]", text)
    out = _VLESS.sub("vless://[redacted]", out)
    out = _HY2.sub(lambda match: match.group(0).split("://", 1)[0] + "://[redacted]", out)
    out = _SECRET_FIELD.sub(r"\1[redacted]", out)
    out = _BEARER.sub("Bearer [redacted]", out)
    out = _UUID.sub("[redacted-id]", out)
    return out


def redact_ips(text: str) -> str:
    out = _IPV6_V4.sub("[redacted-ip]", text)
    out = _IPV6.sub("[redacted-ip]", out)
    out = _IPV4.sub("[redacted-ip]", out)
    return out


def redact_hosts(text: str) -> str:
    """Mask DNS names in log lines. File suffixes such as .exe stay."""

    def repl(match: re.Match[str]) -> str:
        host = match.group(0)
        tld = host.rsplit(".", 1)[-1].casefold()
        if tld in _FILE_SUFFIX:
            return host
        return "[redacted-host]"

    return _HOST.sub(repl, text)


def redact_text(text: str) -> str:
    return redact_ips(redact_secrets(text))
