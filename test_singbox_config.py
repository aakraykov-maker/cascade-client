"""sing-box config shape. Static `sing-box check` only; does not start TUN."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import VlessProfile, build_singbox_config, tun_inet_is_rfc1918

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "bin" / "sing-box.exe"
SAMPLE_UUID = "00000000-0000-0000-0000-000000000000"


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _profile(host: str) -> VlessProfile:
    return VlessProfile(host=host, port=41821, uuid=SAMPLE_UUID, remark="t")


def _check(payload: dict, dest: Path) -> None:
    expect(ENGINE.is_file(), "bundled sing-box.exe missing")
    path = dest / "check.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    completed = subprocess.run(
        [str(ENGINE), "check", "-c", str(path)],
        capture_output=True,
        text=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    err = (completed.stderr or completed.stdout or "").strip()
    expect(completed.returncode == 0, f"sing-box check failed: {err[-300:]}")


def _proxy(payload: dict) -> dict:
    for item in payload["outbounds"]:
        if item.get("tag") == "proxy":
            return item
    raise SystemExit("fail: no proxy outbound")


def _direct_cidrs(payload: dict) -> list[list[str]]:
    out: list[list[str]] = []
    for rule in payload["route"]["rules"]:
        cidrs = rule.get("ip_cidr")
        if cidrs and rule.get("outbound") == "direct":
            out.append(list(cidrs))
    return out


def test_hostname_and_ip_literals() -> None:
    with TemporaryDirectory(prefix="cascade-sb-check-") as raw:
        dest = Path(raw)
        v4 = build_singbox_config(_profile("203.0.113.10"), [])
        expect(["203.0.113.10/32"] in _direct_cidrs(v4), "ipv4 /32 direct")
        expect("domain_resolver" not in _proxy(v4), "ipv4 needs no outbound resolver")
        _check(v4, dest)

        v6 = build_singbox_config(_profile("2001:db8::10"), [])
        expect(["2001:db8::10/32"] not in _direct_cidrs(v6), "ipv6 is not /32")
        expect(["2001:db8::10/128"] in _direct_cidrs(v6), "ipv6 /128 direct")
        expect("domain_resolver" not in _proxy(v6), "ipv6 needs no outbound resolver")
        _check(v6, dest)

        host = build_singbox_config(_profile("example.invalid"), [])
        expect(host["route"]["auto_detect_interface"] is True, "hostname uses auto_detect")
        expect(
            not any("example.invalid" in (row[0] if row else "") for row in _direct_cidrs(host)),
            "hostname has no ip_cidr direct",
        )
        expect(_proxy(host).get("domain_resolver") == "local", "hostname outbound resolver")
        _check(host, dest)


def test_ipv6_ula_and_reject() -> None:
    with TemporaryDirectory(prefix="cascade-sb-v6-") as raw:
        dest = Path(raw)
        payload = build_singbox_config(_profile("203.0.113.10"), [], lan_direct=True)
        tun = payload["inbounds"][0]
        expect("fdfe:dcba:9876::1/126" in tun["address"], "tun has IPv6 ULA")
        expect(tun["strict_route"] is False, "strict_route stays off")
        rules = payload["route"]["rules"]
        reject = [
            i
            for i, rule in enumerate(rules)
            if rule.get("ip_version") == 6 and rule.get("action") == "reject"
        ]
        expect(len(reject) == 1, "one ipv6 reject")
        idx = reject[0]
        server_idx = next(
            i
            for i, rule in enumerate(rules)
            if rule.get("ip_cidr") == ["203.0.113.10/32"]
        )
        lan_idx = next(
            i for i, rule in enumerate(rules) if "10.0.0.0/8" in (rule.get("ip_cidr") or [])
        )
        expect(idx > server_idx, "reject after server-direct")
        expect(idx > lan_idx, "reject after lan-direct")
        _check(payload, dest)


def test_dns_through_proxy() -> None:
    with TemporaryDirectory(prefix="cascade-sb-dns-") as raw:
        dest = Path(raw)
        payload = build_singbox_config(_profile("example.invalid"), [])
        tun = payload["inbounds"][0]
        expect(tun.get("dns_mode") != "disabled", "disabled dns_mode blocks TUN DNS")
        expect(tun["strict_route"] is False, "strict_route stays off")
        expect(
            any(
                rule.get("action") == "hijack-dns" and rule.get("port") == 53
                for rule in payload["route"]["rules"]
            ),
            "port 53 hijack-dns",
        )
        servers = payload["dns"]["servers"]
        expect(
            any(item.get("type") == "local" and item.get("tag") == "local" for item in servers),
            "local resolver for outbound hostname",
        )
        proxy_dns = [item for item in servers if item.get("detour") == "proxy"]
        expect(len(proxy_dns) == 1, "one proxy-detour dns server")
        expect(proxy_dns[0].get("type") == "udp", "proxy dns is udp")
        expect(payload["dns"].get("final") == proxy_dns[0].get("tag"), "final is house-path dns")
        expect(_proxy(payload).get("domain_resolver") == "local", "outbound hostname uses local")
        expect(tun_inet_is_rfc1918(), "tun inet is RFC1918")
        with_api = build_singbox_config(_profile("example.invalid"), [], clash_port=9, clash_secret="x")
        expect(with_api.get("experimental", {}).get("clash_api", {}).get("external_controller") == "127.0.0.1:9", "clash api")
        _check(payload, dest)
        _check(with_api, dest)


def main() -> int:
    test_hostname_and_ip_literals()
    test_ipv6_ula_and_reject()
    test_dns_through_proxy()
    print("sing-box config tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
