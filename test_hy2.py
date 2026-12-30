"""Hysteria2 parse, redaction, payload, helper, and mixed inbound. No TUN."""

from __future__ import annotations

import base64
import json
import socket
import subprocess
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import (
    ProfileError,
    VlessProfile,
    build_singbox_config,
    check_config,
    engine_exe,
    parse_profile_text,
    probe_server_kind,
)
from engine_helper import ERR_FIELDS, parse_start_message, start_config_document
from pack_payload import assert_clean_bytes
from redact import redact_text

DUMMY_ID = "00000000-0000-4000-8000-000000000099"
DUMMY_PIN = "00:" * 31 + "00"
DUMMY_SPKI = "aa" * 32
DUMMY_SPKI_B64 = base64.b64encode(bytes.fromhex(DUMMY_SPKI)).decode("ascii")
HY2_LINK = (
    f"hysteria2://{DUMMY_ID}@example.invalid:41821/"
    f"?sni=example.invalid&insecure=1&pinSHA256={DUMMY_PIN}#mylaptop"
)
HY2_ALIAS = (
    f"hy2://{DUMMY_ID}@example.invalid:41821/"
    f"?sni=example.invalid&insecure=1&pinSHA256={DUMMY_PIN}#mylaptop"
)
HY2_PINNED = (
    f"hysteria2://{DUMMY_ID}@example.invalid:41821/"
    f"?sni=example.invalid&insecure=1&spkiPin={DUMMY_SPKI}#mylaptop"
)
VLESS_LINK = (
    "vless://00000000-0000-4000-8000-000000000000@example.invalid:443#admin"
)


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _free_tcp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _assert_parse() -> None:
    profile = parse_profile_text(HY2_LINK)
    expect(profile.protocol == "hysteria2", "hysteria2 protocol")
    expect(profile.host == "example.invalid", "hy2 host")
    expect(profile.port == 41821, "hy2 port")
    expect(profile.password == DUMMY_ID, "hy2 password")
    expect(profile.uuid == "", "hy2 uuid stays empty")
    expect(profile.remark == "mylaptop", "hy2 remark is the fragment")
    expect(profile.sni == "example.invalid", "hy2 sni")
    expect(profile.insecure is True, "hy2 insecure")
    expect(profile.pin_sha256 == DUMMY_PIN, "hy2 pin stored")
    expect(profile.spki_pin == "", "old link has no spkiPin")
    alias = parse_profile_text(HY2_ALIAS)
    expect(alias.protocol == "hysteria2", "hy2 alias protocol")
    expect(alias.remark == "mylaptop", "hy2 alias remark is the fragment")
    pinned = parse_profile_text(HY2_PINNED)
    expect(pinned.spki_pin == DUMMY_SPKI, "spkiPin stored lowercase")
    upper = parse_profile_text(
        f"hysteria2://{DUMMY_ID}@example.invalid:41821/?spkiPin={'AA' * 32}#x"
    )
    expect(upper.spki_pin == DUMMY_SPKI, "spkiPin lowercased")
    vless = parse_profile_text(VLESS_LINK)
    expect(vless.protocol == "vless", "vless protocol unchanged")
    expect(vless.uuid.endswith("000"), "vless uuid")
    expect(vless.remark == "admin", "vless remark")
    try:
        parse_profile_text(
            f"hysteria2://{DUMMY_ID}@example.invalid:41821/?pinSHA256=zz#x"
        )
    except ProfileError:
        pass
    else:
        raise SystemExit("fail: bad pin must raise")
    try:
        parse_profile_text(
            f"hysteria2://{DUMMY_ID}@example.invalid:41821/?spkiPin=zz#x"
        )
    except ProfileError:
        pass
    else:
        raise SystemExit("fail: bad spkiPin must raise")


def _assert_outbound() -> None:
    profile = parse_profile_text(HY2_LINK)
    conf = build_singbox_config(profile, [])
    proxy = next(item for item in conf["outbounds"] if item.get("tag") == "proxy")
    expect(proxy.get("type") == "hysteria2", "outbound type")
    expect(proxy.get("password") == DUMMY_ID, "outbound password")
    tls = proxy.get("tls") or {}
    expect(tls.get("enabled") is True, "tls enabled")
    expect(tls.get("insecure") is True, "insecure only from the link")
    expect("certificate_public_key_sha256" not in tls, "old pin is not a public-key hash")
    pinned_tls = build_singbox_config(parse_profile_text(HY2_PINNED), [])["outbounds"][0]["tls"]
    expect(
        pinned_tls.get("certificate_public_key_sha256") == [DUMMY_SPKI_B64],
        "spkiPin becomes public-key sha256",
    )
    expect("insecure" not in pinned_tls, "pinned tls omits insecure")
    expect(conf["inbounds"][0].get("type") == "tun", "tun inbound kept")
    expect(conf["route"]["final"] == "proxy", "final proxy")
    with TemporaryDirectory(prefix="cascade-hy2-tun-") as raw:
        dest = Path(raw) / "tun.json"
        dest.write_text(json.dumps(conf, indent=2), encoding="utf-8")
        check_config(dest)
    vless_conf = build_singbox_config(parse_profile_text(VLESS_LINK), [])
    vless_proxy = next(item for item in vless_conf["outbounds"] if item.get("tag") == "proxy")
    expect(vless_proxy.get("type") == "vless", "vless outbound unchanged")
    expect(vless_proxy.get("packet_encoding") == "xudp", "vless xudp kept")
    secure = parse_profile_text(
        f"hysteria2://{DUMMY_ID}@example.invalid:41821/?sni=example.invalid&insecure=0#{DUMMY_ID[:8]}"
    )
    secure_tls = build_singbox_config(secure, [])["outbounds"][0]["tls"]
    expect("insecure" not in secure_tls, "insecure omitted when the link says 0")


def _assert_redact_and_pack() -> None:
    masked = redact_text(HY2_LINK + " password=hy2-unit-auth")
    expect(DUMMY_ID not in masked, "auth redacted")
    expect("hysteria2://[redacted]" in masked, "hy2 link redacted")
    expect("hy2-unit-auth" not in masked, "password field redacted")
    try:
        assert_clean_bytes(Path("leak.txt"), HY2_LINK.encode("utf-8"))
    except SystemExit:
        pass
    else:
        raise SystemExit("fail: pack must refuse a hysteria2 link")
    assert_clean_bytes(Path("ok.txt"), b"no profile here")


def _assert_helper() -> None:
    vless = {
        "op": "start",
        "host": "example.invalid",
        "port": 443,
        "uuid": "00000000-0000-0000-0000-000000000000",
        "bypass": [],
        "lan_direct": False,
        "bypass_domains": [],
        "bypass_cidrs": [],
    }
    fields = parse_start_message(vless)
    expect(not isinstance(fields, str), "vless start still parses")
    expect(fields.protocol == "vless", "vless default protocol")
    hy2 = {
        "op": "start",
        "host": "example.invalid",
        "port": 41821,
        "protocol": "hysteria2",
        "password": DUMMY_ID,
        "sni": "example.invalid",
        "insecure": True,
        "bypass": [],
        "lan_direct": False,
        "bypass_domains": [],
        "bypass_cidrs": [],
    }
    hy2_fields = parse_start_message(hy2)
    expect(not isinstance(hy2_fields, str), "hy2 start parses")
    doc = start_config_document(hy2_fields)
    proxy = next(item for item in doc["outbounds"] if item.get("tag") == "proxy")
    expect(proxy.get("type") == "hysteria2", "helper builds hy2 outbound")
    expect("certificate_public_key_sha256" not in (proxy.get("tls") or {}), "helper does not pin without spkiPin")
    expect((proxy.get("tls") or {}).get("insecure") is True, "helper keeps insecure without pin")
    expect(parse_start_message({**hy2, "pinSHA256": DUMMY_PIN}) == ERR_FIELDS, "helper drops pinSHA256")
    pinned_fields = parse_start_message({**hy2, "spkiPin": DUMMY_SPKI, "insecure": True})
    expect(not isinstance(pinned_fields, str), "hy2 start with spkiPin parses")
    pinned_doc = start_config_document(pinned_fields)
    pinned_tls = next(item for item in pinned_doc["outbounds"] if item.get("tag") == "proxy")["tls"]
    expect(
        pinned_tls.get("certificate_public_key_sha256") == [DUMMY_SPKI_B64],
        "helper pins SPKI",
    )
    expect("insecure" not in pinned_tls, "helper omits insecure when pinned")
    expect(parse_start_message({**hy2, "spkiPin": "zz"}) == ERR_FIELDS, "helper rejects bad spkiPin")


def _mixed_config(mixed_port: int, sink_port: int) -> dict:
    profile = VlessProfile(
        host="127.0.0.1",
        port=sink_port,
        uuid="",
        remark="t",
        protocol="hysteria2",
        password=DUMMY_ID,
        sni="localhost",
        insecure=True,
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
    conf["route"]["default_domain_resolver"] = "local"
    conf["dns"] = {
        "servers": [{"type": "local", "tag": "local", "detour": "direct"}],
        "final": "local",
        "strategy": "ipv4_only",
    }
    return conf


def _socks_greeting(mixed_port: int) -> None:
    tcp = socket.create_connection(("127.0.0.1", mixed_port), timeout=3)
    tcp.settimeout(3)
    try:
        tcp.sendall(b"\x05\x01\x00")
        hello = tcp.recv(2)
        if hello != b"\x05\x00":
            raise RuntimeError("socks greeting rejected")
    finally:
        tcp.close()


def _assert_mixed() -> None:
    exe = engine_exe()
    expect(exe.is_file(), "sing-box binary missing")
    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.bind(("127.0.0.1", 0))
    sink_port = int(sink.getsockname()[1])
    mixed_port = _free_tcp_port()
    try:
        conf = _mixed_config(mixed_port, sink_port)
        expect(all(item.get("type") != "tun" for item in conf["inbounds"]), "mixed has no tun")
        proxy = next(item for item in conf["outbounds"] if item.get("tag") == "proxy")
        expect(proxy.get("type") == "hysteria2", "mixed outbound is hy2")
        expect(proxy.get("server") == "127.0.0.1", "mixed outbound is loopback")
        with TemporaryDirectory(prefix="cascade-hy2-") as raw:
            dest = Path(raw) / "run.json"
            dest.write_text(json.dumps(conf, indent=2), encoding="utf-8")
            check_config(dest)
            proc = subprocess.Popen(
                [str(exe), "run", "-c", str(dest)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                deadline = time.monotonic() + 5
                last_error = "mixed port did not accept"
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        err = (proc.stderr.read() if proc.stderr else b"").decode(
                            "utf-8", "replace"
                        )
                        raise SystemExit(f"fail: sing-box exited: {err.splitlines()[-1:]}")
                    try:
                        _socks_greeting(mixed_port)
                        last_error = ""
                        break
                    except OSError:
                        time.sleep(0.1)
                expect(not last_error, last_error)
            finally:
                if proc.poll() is None:
                    proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
    finally:
        sink.close()


def _assert_probe() -> None:
    tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    tcp.bind(("127.0.0.1", 0))
    tcp.listen(1)
    tcp_port = int(tcp.getsockname()[1])
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("127.0.0.1", 0))
    udp_port = int(udp.getsockname()[1])
    stop = False

    def echo() -> None:
        udp.settimeout(0.2)
        while not stop:
            try:
                data, addr = udp.recvfrom(2048)
            except OSError:
                continue
            try:
                udp.sendto(b"\xc0\x00\x00\x00\x00" + data[:8], addr)
            except OSError:
                return

    worker = threading.Thread(target=echo, daemon=True)
    worker.start()
    try:
        expect(
            probe_server_kind("127.0.0.1", tcp_port, timeout=0.8) == "up",
            "vless probe stays tcp",
        )
        expect(
            probe_server_kind("127.0.0.1", tcp_port, timeout=0.4, protocol="hysteria2")
            == "hiccup",
            "hy2 does not use tcp",
        )
        expect(
            probe_server_kind("127.0.0.1", udp_port, timeout=1.0, protocol="hysteria2")
            == "up",
            "hy2 probe uses udp",
        )
        expect(
            probe_server_kind("127.0.0.1", udp_port, timeout=0.4) == "hiccup",
            "default probe stays tcp",
        )
    finally:
        stop = True
        tcp.close()
        udp.close()


def main() -> int:
    _assert_parse()
    _assert_outbound()
    _assert_redact_and_pack()
    _assert_helper()
    _assert_probe()
    _assert_mixed()
    print("hy2 tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
