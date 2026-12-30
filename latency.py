from __future__ import annotations

import os
import socket
import time

_HY2 = frozenset({"hysteria2", "hy2", "hys2"})
# Неизвестная QUIC-версия: сервер отвечает Version Negotiation. Как TCP SYN, без пароля.
_QUIC_PROBE_VERSION = 0x1A2A3A4A
_QUIC_UDP_MIN = 1200


def tcp_connect_latency_ms(host: str, port: int, timeout: float = 2.0) -> float | None:
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout):
            return (time.perf_counter() - started) * 1000.0
    except OSError:
        return None


def _quic_probe_datagram() -> bytes:
    dcid = os.urandom(8)
    scid = os.urandom(8)
    header = bytes(
        [
            0xC0,
            (_QUIC_PROBE_VERSION >> 24) & 0xFF,
            (_QUIC_PROBE_VERSION >> 16) & 0xFF,
            (_QUIC_PROBE_VERSION >> 8) & 0xFF,
            _QUIC_PROBE_VERSION & 0xFF,
            len(dcid),
        ]
    )
    header += dcid + bytes([len(scid)]) + scid
    if len(header) < _QUIC_UDP_MIN:
        header += b"\x00" * (_QUIC_UDP_MIN - len(header))
    return header


def _quic_is_version_negotiation(data: bytes) -> bool:
    if len(data) < 5:
        return False
    return bool(data[0] & 0x80) and int.from_bytes(data[1:5], "big") == 0


def udp_quic_probe(
    host: str, port: int, timeout: float = 2.0, source: str | None = None
) -> None:
    """UDP/QUIC reachability. Raises OSError on failure. No TUN."""
    payload = _quic_probe_datagram()
    family = socket.AF_INET if source else socket.AF_UNSPEC
    infos = socket.getaddrinfo(host, int(port), family, socket.SOCK_DGRAM)
    last: OSError | None = None
    for family, socktype, proto, _canon, sockaddr in infos:
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(timeout)
            if source is not None:
                sock.bind((source, 0))
            sock.connect(sockaddr)
            sock.send(payload)
            reply = sock.recv(2048)
            if _quic_is_version_negotiation(reply):
                return
            last = OSError("quic probe: not version negotiation")
        except OSError as exc:
            last = exc
        finally:
            sock.close()
    if last is not None:
        raise last
    raise OSError("quic probe failed")


def udp_quic_latency_ms(host: str, port: int, timeout: float = 2.0) -> float | None:
    started = time.perf_counter()
    try:
        udp_quic_probe(host, port, timeout=timeout)
        return (time.perf_counter() - started) * 1000.0
    except OSError:
        return None


def profile_latency_ms(
    host: str, port: int, protocol: str = "", timeout: float = 2.0
) -> float | None:
    if str(protocol or "").casefold() in _HY2:
        return udp_quic_latency_ms(host, port, timeout=timeout)
    return tcp_connect_latency_ms(host, port, timeout=timeout)
