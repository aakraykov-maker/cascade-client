"""Stage 2 piece 4: SOCKS5 UDP via mixed inbound. No TUN, 127.0.0.1 only.

BEFORE adds "network": "tcp" on a copy of the proxy outbound.
AFTER is build_singbox_config (no network key, packet_encoding xudp).
"""

from __future__ import annotations

import json
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import VlessProfile, build_singbox_config, check_config, engine_exe

DUMMY_ID = "00000000-0000-0000-0000-000000000000"
NEEDLE = "UDP is not supported by outbound"
DEST_PORT = 9
_IP_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _free_tcp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _local_config(sink_port: int, mixed_port: int) -> dict:
    profile = VlessProfile(
        host="127.0.0.1", port=sink_port, uuid=DUMMY_ID, remark="t"
    )
    conf = build_singbox_config(profile, [], lan_direct=False)
    conf["inbounds"] = [
        {
            "type": "mixed",
            "tag": "mixed-in",
            "listen": "127.0.0.1",
            "listen_port": mixed_port,
        }
    ]
    proxy = next(item for item in conf["outbounds"] if item.get("tag") == "proxy")
    proxy["server"] = "127.0.0.1"
    proxy["server_port"] = sink_port
    proxy.pop("domain_resolver", None)
    conf["route"]["rules"] = [
        rule
        for rule in conf["route"]["rules"]
        if not (rule.get("outbound") == "direct" and rule.get("ip_cidr"))
    ]
    conf["route"]["default_domain_resolver"] = "local"
    conf["dns"] = {
        "servers": [{"type": "local", "tag": "local", "detour": "direct"}],
        "final": "local",
        "strategy": "ipv4_only",
    }
    return conf


def _assert_loopback(conf: dict, *, tcp_network: bool) -> None:
    inbound = conf["inbounds"][0]
    expect(inbound.get("type") == "mixed", "inbound is mixed")
    expect(inbound.get("listen") == "127.0.0.1", "mixed listen is loopback")
    expect(all(item.get("type") != "tun" for item in conf["inbounds"]), "no tun inbound")
    proxy = next(item for item in conf["outbounds"] if item.get("tag") == "proxy")
    expect(proxy.get("server") == "127.0.0.1", "proxy server is loopback")
    expect(proxy.get("packet_encoding") == "xudp", "packet_encoding xudp")
    if tcp_network:
        expect(proxy.get("network") == "tcp", "before network tcp")
    else:
        expect("network" not in proxy, "after has no network key")
    ips = set(_IP_RE.findall(json.dumps(conf)))
    expect(ips == {"127.0.0.1"}, "config addresses are loopback only")


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    buf = b""
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise RuntimeError("short socks reply")
        buf += chunk
    return buf


def _socks5_udp_datagram(mixed_port: int) -> None:
    tcp = socket.create_connection(("127.0.0.1", mixed_port), timeout=3)
    tcp.settimeout(3)
    try:
        tcp.sendall(b"\x05\x01\x00")
        greeting = _recv_exact(tcp, 2)
        if greeting != b"\x05\x00":
            raise RuntimeError("socks greeting rejected")
        tcp.sendall(b"\x05\x03\x00\x01\x00\x00\x00\x00\x00\x00")
        head = _recv_exact(tcp, 4)
        if head[1] != 0:
            raise RuntimeError("udp associate refused")
        atyp = head[3]
        if atyp == 1:
            raw_addr = _recv_exact(tcp, 4)
            raw_port = _recv_exact(tcp, 2)
            relay_ip = socket.inet_ntoa(raw_addr)
            relay_port = int.from_bytes(raw_port, "big")
        elif atyp == 3:
            length = _recv_exact(tcp, 1)[0]
            raw_addr = _recv_exact(tcp, length)
            raw_port = _recv_exact(tcp, 2)
            relay_ip = raw_addr.decode("ascii")
            relay_port = int.from_bytes(raw_port, "big")
        else:
            raise RuntimeError("unexpected socks atyp")
        if relay_ip in ("0.0.0.0", ""):
            relay_ip = "127.0.0.1"
        if relay_ip != "127.0.0.1":
            raise RuntimeError("relay left loopback")
        packet = (
            b"\x00\x00\x00\x01"
            + socket.inet_aton("127.0.0.1")
            + DEST_PORT.to_bytes(2, "big")
            + b"x"
        )
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            udp.bind(("127.0.0.1", 0))
            udp.sendto(packet, ("127.0.0.1", relay_port))
            time.sleep(1.5)
        finally:
            udp.close()
    finally:
        tcp.close()


def _run_once(exe: Path, config_path: Path, mixed_port: int) -> str:
    proc = subprocess.Popen(
        [str(exe), "run", "-c", str(config_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    chunks: list[str] = []

    def _read(stream) -> None:
        if stream is None:
            return
        for raw in stream:
            chunks.append(raw.decode("utf-8", "replace"))

    threads = [
        threading.Thread(target=_read, args=(proc.stdout,), daemon=True),
        threading.Thread(target=_read, args=(proc.stderr,), daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        deadline = time.monotonic() + 5
        last_error = ""
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                last_error = "sing-box exited before the datagram"
                break
            try:
                _socks5_udp_datagram(mixed_port)
                last_error = ""
                break
            except OSError:
                time.sleep(0.1)
        else:
            last_error = "mixed port did not accept"
        if not last_error:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if NEEDLE in "".join(chunks):
                    break
                time.sleep(0.05)
        if last_error and NEEDLE not in "".join(chunks):
            chunks.append(last_error + "\n")
    finally:
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        for thread in threads:
            thread.join(timeout=2)
    return "".join(chunks)


def _needle_line(text: str) -> str:
    for line in text.splitlines():
        if NEEDLE in line:
            return line.strip()
    return ""


def _version(exe: Path) -> str:
    completed = subprocess.run(
        [str(exe), "version"],
        capture_output=True,
        text=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    line = (completed.stdout or completed.stderr or "").splitlines()
    return line[0].strip() if line else "unknown"


def main() -> int:
    exe = engine_exe()
    expect(exe.is_file(), "sing-box binary missing")
    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.bind(("127.0.0.1", 0))
    sink_port = int(sink.getsockname()[1])
    mixed_port = _free_tcp_port()
    expect(sink_port != 53 and mixed_port != 53, "ports must not be 53")
    expect(DEST_PORT != 53, "datagram port must not be 53")
    try:
        built = _local_config(sink_port, mixed_port)
        before = json.loads(json.dumps(built))
        before_proxy = next(
            item for item in before["outbounds"] if item.get("tag") == "proxy"
        )
        before_proxy["network"] = "tcp"
        after = built
        _assert_loopback(before, tcp_network=True)
        _assert_loopback(after, tcp_network=False)
        with TemporaryDirectory(prefix="cascade-udp4-") as raw:
            root = Path(raw)
            before_path = root / "before.json"
            after_path = root / "after.json"
            before_path.write_text(json.dumps(before, indent=2), encoding="utf-8")
            after_path.write_text(json.dumps(after, indent=2), encoding="utf-8")
            check_config(before_path)
            check_config(after_path)
            before_log = _run_once(exe, before_path, mixed_port)
            after_log = _run_once(exe, after_path, mixed_port)
    finally:
        sink.close()

    before_hit = _needle_line(before_log)
    after_hit = _needle_line(after_log)
    status = "done" if before_hit and not after_hit else "failed"
    blocker = "none"
    if not before_hit:
        blocker = "BEFORE missing UDP line"
    elif after_hit:
        blocker = "AFTER still logged UDP line"
    print(f"STATUS: {status}")
    print(f"SING-BOX: {_version(exe)}")
    print(f"BEFORE: {before_hit or 'absent'}")
    print(f"AFTER: {'UDP line absent' if not after_hit else after_hit}")
    print(f"PORTS: mixed {mixed_port} sink {sink_port} (127.0.0.1)")
    print("TEST SCRIPT: test_singbox_udp_piece4.py")
    print("NOT DONE: prerelease")
    print(f"BLOCKER: {blocker}")
    return 0 if status == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
