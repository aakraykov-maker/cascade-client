"""Pure validators for domain-suffix and CIDR bypass lists.

Reason codes only. The UI owns display text.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable

# engine._tun_inet (engine.py:220), network via tun_network (engine.py:285).
_TUN_IPV4_NET = ipaddress.ip_interface(
    "%d.%d.%d.%d/30" % tuple(bytes.fromhex("ac130001"))
).network
# engine.TUN_IPV6_ULA (engine.py:281), route network TUN_IPV6_ULA_ROUTE (engine.py:282).
_TUN_IPV6_NET = ipaddress.ip_interface("fdfe:dcba:9876::1/126").network

_MAX_ACCEPTED = 512
_LABEL_RE = re.compile(r"^[a-z0-9-]{1,63}\Z")
_PORT_RE = re.compile(r":\d+\Z")

# Whole-network is_* is true only when every address matches. Overlap catches a
# wider network that merely contains one of these ranges.
_IPV4_SPECIAL = (
    ipaddress.ip_network("0.0.0.0/32"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),
)
_IPV6_SPECIAL = (
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)
_IPV4_MAPPED = ipaddress.ip_network("::ffff:0:0/96")

_Normalize = Callable[[str], tuple[str | None, str | None]]


def split_entries(text: str) -> list[str]:
    """Split on commas and newlines. Trim and drop empties. Do not validate."""
    items: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        for piece in line.split(","):
            item = piece.strip()
            if item:
                items.append(item)
    return items


def _strip_port(text: str) -> str:
    """Drop a trailing :port. Leave an IPv6 literal's last hextet in place."""
    match = _PORT_RE.search(text)
    if match is None:
        return text
    host = text[: match.start()]
    if host.startswith("[") and host.endswith("]"):
        return host
    if ":" in host:
        return text
    return host


def _strip_domain(raw: str) -> str:
    text = raw.strip().lower()
    if "://" in text:
        text = text.split("://", 1)[1]
    slash = text.find("/")
    if slash != -1:
        text = text[:slash]
    text = _strip_port(text)
    while text.startswith("*.") or text.startswith("."):
        text = text[2:] if text.startswith("*.") else text[1:]
    if text.endswith("."):
        text = text[:-1]
    return text


def _is_ip_literal(text: str) -> bool:
    candidates = [text]
    if len(text) >= 3 and text.startswith("[") and text.endswith("]"):
        candidates.append(text[1:-1])
    for candidate in candidates:
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            continue
        return True
    return False


def _label_rejected(label: str) -> bool:
    if not _LABEL_RE.fullmatch(label):
        return True
    return label.startswith("-")


def normalize_domain(raw: str) -> tuple[str | None, str | None]:
    """Return (suffix, None) or (None, reason)."""
    text = _strip_domain(raw)
    if text == "":
        return None, "empty"
    if _is_ip_literal(text):
        return None, "ip_literal"
    labels = text.split(".")
    if any(label == "" for label in labels):
        return None, "bad_label"
    if any(label == "localhost" for label in labels):
        return None, "localhost"
    for label in labels:
        try:
            label.encode("ascii")
        except UnicodeError:
            continue
        if _label_rejected(label):
            return None, "bad_label"
    try:
        ascii_name = text.encode("idna").decode("ascii")
    except UnicodeError:
        return None, "idna"
    if ascii_name == "":
        return None, "empty"
    if _is_ip_literal(ascii_name):
        return None, "ip_literal"
    stored = ascii_name.split(".")
    if any(label == "localhost" for label in stored):
        return None, "localhost"
    if len(ascii_name) > 253:
        return None, "too_long"
    if len(stored) < 2 or any(_label_rejected(label) for label in stored):
        return None, "bad_label"
    return ascii_name, None


def _overlaps_any(
    network: ipaddress.IPv4Network | ipaddress.IPv6Network,
    ranges: tuple[ipaddress.IPv4Network, ...] | tuple[ipaddress.IPv6Network, ...],
) -> bool:
    return any(network.overlaps(item) for item in ranges)


def _embedded_ipv4(network: ipaddress.IPv6Network) -> ipaddress.IPv4Network | None:
    """IPv4 network embedded in an IPv4-mapped IPv6 network, if that is the whole network."""
    if not network.subnet_of(_IPV4_MAPPED):
        return None
    mapped = network.network_address.ipv4_mapped
    if mapped is None:
        return None
    return ipaddress.ip_network(
        (mapped, network.prefixlen - _IPV4_MAPPED.prefixlen),
        strict=False,
    )


def normalize_cidr(raw: str) -> tuple[str | None, str | None]:
    """Return (cidr, None) or (None, reason). Bare addresses become /32 or /128."""
    text = raw.strip()
    if text == "":
        return None, "empty"
    try:
        network = ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None, "bad_cidr"
    if network.prefixlen == 0:
        return None, "default_route"
    if isinstance(network, ipaddress.IPv4Network):
        if network.prefixlen < 8:
            return None, "prefix_too_wide"
        if network.overlaps(_TUN_IPV4_NET):
            return None, "overlap_tun"
        if _overlaps_any(network, _IPV4_SPECIAL):
            return None, "special_address"
    elif isinstance(network, ipaddress.IPv6Network):
        if network.prefixlen < 16:
            return None, "prefix_too_wide"
        embedded = _embedded_ipv4(network)
        if network.overlaps(_TUN_IPV6_NET) or (
            embedded is not None and embedded.overlaps(_TUN_IPV4_NET)
        ):
            return None, "overlap_tun"
        if _overlaps_any(network, _IPV6_SPECIAL) or (
            embedded is not None and _overlaps_any(embedded, _IPV4_SPECIAL)
        ):
            return None, "special_address"
    else:
        return None, "bad_cidr"
    return str(network), None


def _collect(items: list[str], normalize: _Normalize) -> tuple[list[str], list[tuple[str, str]]]:
    accepted: list[str] = []
    seen: set[str] = set()
    rejected: list[tuple[str, str]] = []
    for original in items:
        value, reason = normalize(original)
        if value is None:
            rejected.append((original, "bad_label" if reason is None else reason))
            continue
        if value in seen:
            continue
        if len(accepted) >= _MAX_ACCEPTED:
            rejected.append((original, "too_many"))
            continue
        seen.add(value)
        accepted.append(value)
    return accepted, rejected


def validate_domain_list(items: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """Unique accepted suffixes in first-seen order, plus (original, reason) rejects."""
    return _collect(items, normalize_domain)


def validate_cidr_list(items: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """Unique accepted CIDRs in first-seen order, plus (original, reason) rejects."""
    return _collect(items, normalize_cidr)
