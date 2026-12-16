from __future__ import annotations

import socket
import time


def tcp_connect_latency_ms(host: str, port: int, timeout: float = 2.0) -> float | None:
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout):
            return (time.perf_counter() - started) * 1000.0
    except OSError:
        return None
