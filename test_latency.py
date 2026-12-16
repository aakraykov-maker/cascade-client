"""TCP connect latency. Does not start a tunnel."""

from __future__ import annotations

import socket
from pathlib import Path

from latency import tcp_connect_latency_ms


ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def test_closed_port_returns_none() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    try:
        result = tcp_connect_latency_ms("127.0.0.1", port, timeout=0.4)
        expect(result is None, "closed port returns None")
    finally:
        sock.close()


def test_listening_port_returns_latency() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = int(sock.getsockname()[1])
    timeout = 2.0
    try:
        result = tcp_connect_latency_ms("127.0.0.1", port, timeout=timeout)
        expect(isinstance(result, float), "listening port returns a float")
        expect(result >= 0.0, "latency is non-negative")
        expect(result < timeout * 1000.0, "latency is below the timeout")
    finally:
        sock.close()


def test_source_stays_off_gui_and_tunnel() -> None:
    src = ROOT.joinpath("latency.py").read_text(encoding="utf-8")
    expect("tkinter" not in src, "latency has no tkinter")
    expect("tun" not in src, "latency has no tun")
    expect("uplink" not in src, "latency has no uplink")


def main() -> int:
    test_closed_port_returns_none()
    test_listening_port_returns_latency()
    test_source_stays_off_gui_and_tunnel()
    print("latency tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
