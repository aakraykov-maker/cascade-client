"""Stage 3 sing-box config: hostname vs IP, ULA, IPv6 reject. No TUN start."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import (
    TUN_IPV6_ULA,
    TUN_IPV6_ULA_ROUTE,
    VlessProfile,
    build_singbox_config,
    check_config,
    children_bypass_status,
    server_direct_cidr,
    write_runtime_config,
)


DOC_V4 = "192.0.2.1"
DOC_V6 = "2001:db8::1"
DOC_HOST = "example.invalid"
DUMMY_ID = "00000000-0000-0000-0000-000000000000"


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _profile(host: str) -> VlessProfile:
    return VlessProfile(host=host, port=443, uuid=DUMMY_ID, remark="t")


def _reject_index(rules: list[dict]) -> int:
    for i, rule in enumerate(rules):
        if rule.get("ip_version") == 6 and rule.get("action") == "reject":
            return i
    raise SystemExit("fail: missing ipv6 reject")


def _last_direct_ip_index(rules: list[dict]) -> int | None:
    last: int | None = None
    for i, rule in enumerate(rules):
        if rule.get("outbound") == "direct" and rule.get("ip_cidr"):
            last = i
    return last


def _assert_common(conf: dict) -> None:
    tun = conf["inbounds"][0]
    expect(TUN_IPV6_ULA not in tun["address"], "tun has no ipv6 ula address")
    expect(all(":" not in item for item in tun["address"]), "tun address is ipv4 only")
    expect(tun["strict_route"] is False, "strict_route false")
    route_address = tun.get("route_address") or []
    expect(TUN_IPV6_ULA_ROUTE not in route_address, "no ula route_address")
    expect("::/0" not in route_address, "no ipv6 default via tun")
    expect("2000::/3" not in route_address, "no public ipv6 via tun")
    expect(conf["route"]["auto_detect_interface"] is True, "auto_detect_interface")
    rules = conf["route"]["rules"]
    reject_at = _reject_index(rules)
    last_direct = _last_direct_ip_index(rules)
    if last_direct is not None:
        expect(reject_at > last_direct, "reject after server-direct and lan-direct")
    expect(
        rules[reject_at]
        == {
            "ip_version": 6,
            "action": "reject",
            "method": "default",
            "no_drop": True,
        },
        "reject is immediate RST/ICMP, not drop",
    )
    expect(rules[reject_at].get("method") != "drop", "ipv6 is not silently dropped")
    expect(rules[reject_at].get("no_drop") is True, "flood still replies unreachable")
    proxy = next(item for item in conf["outbounds"] if item.get("tag") == "proxy")
    expect("network" not in proxy, "proxy outbound has no network key")
    expect(proxy.get("packet_encoding") == "xudp", "proxy packet_encoding xudp")
    return proxy


def _check(profile: VlessProfile, *, lan_direct: bool, label: str, steal_default: bool = False) -> None:
    with TemporaryDirectory(prefix="cascade-s3-") as raw:
        dest = Path(raw) / "run.json"
        write_runtime_config(profile, dest, lan_direct=lan_direct, steal_default=steal_default)
        try:
            check_config(dest)
        except RuntimeError as exc:
            raise SystemExit(f"fail: sing-box check {label}: {exc}") from exc
        loaded = json.loads(dest.read_text(encoding="utf-8"))
        tun = loaded["inbounds"][0]
        expect(tun["auto_route"] is steal_default, f"{label} auto_route matches steal_default")
        written_routes = tun.get("route_address") or []
        expect(TUN_IPV6_ULA_ROUTE not in written_routes, f"{label} no ula route_address")
        expect("::/0" not in written_routes, f"{label} no ipv6 default via tun")


def main() -> int:
    expect(server_direct_cidr(DOC_V4) == f"{DOC_V4}/32", "v4 /32")
    expect(server_direct_cidr(DOC_V6) == f"{DOC_V6}/128", "v6 /128")
    expect(server_direct_cidr(f"[{DOC_V6}]") == f"{DOC_V6}/128", "bracket v6 /128")
    expect(server_direct_cidr(DOC_HOST) is None, "hostname has no cidr")

    v4 = build_singbox_config(_profile(DOC_V4), [], lan_direct=False)
    proxy_v4 = _assert_common(v4)
    expect("domain_resolver" not in proxy_v4, "ip outbound has no domain_resolver")
    expect(
        any(rule.get("ip_cidr") == [f"{DOC_V4}/32"] for rule in v4["route"]["rules"]),
        "ipv4 server-direct /32",
    )
    expect(not any(DOC_HOST in str(rule) for rule in v4["route"]["rules"]), "no hostname cidr on v4")

    v6 = build_singbox_config(_profile(DOC_V6), [], lan_direct=False)
    proxy_v6 = _assert_common(v6)
    expect("domain_resolver" not in proxy_v6, "ipv6 outbound has no domain_resolver")
    expect(
        any(rule.get("ip_cidr") == [f"{DOC_V6}/128"] for rule in v6["route"]["rules"]),
        "ipv6 server-direct /128",
    )
    expect(
        not any(rule.get("ip_cidr") == [f"{DOC_V6}/32"] for rule in v6["route"]["rules"]),
        "ipv6 is not /32",
    )

    host = build_singbox_config(_profile(DOC_HOST), [], lan_direct=False)
    proxy_host = _assert_common(host)
    expect(proxy_host.get("domain_resolver") == "local", "hostname domain_resolver local")
    expect(
        not any(f"{DOC_HOST}/32" in (rule.get("ip_cidr") or []) for rule in host["route"]["rules"]),
        "hostname has no ip_cidr server-direct",
    )
    expect(
        not any(rule.get("ip_cidr") for rule in host["route"]["rules"] if rule.get("outbound") == "direct"),
        "hostname lan-off has no direct ip_cidr",
    )

    lan_on = build_singbox_config(_profile(DOC_V4), [], lan_direct=True)
    _assert_common(lan_on)
    rules_on = lan_on["route"]["rules"]
    reject_at = _reject_index(rules_on)
    lan_at = next(
        i for i, rule in enumerate(rules_on) if "10.0.0.0/8" in (rule.get("ip_cidr") or [])
    )
    server_at = next(
        i for i, rule in enumerate(rules_on) if rule.get("ip_cidr") == [f"{DOC_V4}/32"]
    )
    expect(server_at < lan_at < reject_at, "server-direct then lan-direct then reject")

    lan_off = build_singbox_config(_profile(DOC_V4), [], lan_direct=False)
    expect(
        not any("10.0.0.0/8" in (rule.get("ip_cidr") or []) for rule in lan_off["route"]["rules"]),
        "lan off has no lan cidrs",
    )
    expect(_reject_index(lan_off["route"]["rules"]) > 0, "reject still present when lan off")

    bypassed = build_singbox_config(
        _profile(DOC_V4),
        [],
        lan_direct=True,
        bypass_domains=["example.ru"],
        bypass_cidrs=["203.0.113.0/24"],
    )
    _assert_common(bypassed)
    rules_user = bypassed["route"]["rules"]
    lan_at_user = next(
        i for i, rule in enumerate(rules_user) if "10.0.0.0/8" in (rule.get("ip_cidr") or [])
    )
    cidr_at = next(
        i
        for i, rule in enumerate(rules_user)
        if rule.get("ip_cidr") == ["203.0.113.0/24"] and rule.get("outbound") == "direct"
    )
    suffix_at = next(
        i
        for i, rule in enumerate(rules_user)
        if rule.get("domain_suffix") == ["example.ru"] and rule.get("outbound") == "direct"
    )
    expect(
        lan_at_user < cidr_at < suffix_at < _reject_index(rules_user),
        "user cidr and suffix sit after lan-direct and before ipv6 reject",
    )
    expect(bypassed["dns"].get("reverse_mapping") is True, "dns reverse_mapping")
    empty = build_singbox_config(
        _profile(DOC_V4),
        [],
        lan_direct=False,
        bypass_domains=[],
        bypass_cidrs=[],
    )
    expect(
        not any(rule.get("domain_suffix") == ["example.ru"] for rule in empty["route"]["rules"]),
        "empty domain list adds no suffix rule",
    )
    expect(
        not any(rule.get("ip_cidr") == ["203.0.113.0/24"] for rule in empty["route"]["rules"]),
        "empty cidr list adds no cidr rule",
    )

    legacy = build_singbox_config(_profile(DOC_V4), ["game.exe"], lan_direct=False)
    expect(
        any(rule.get("process_name") == ["game.exe"] for rule in legacy["route"]["rules"]),
        "legacy basename uses process_name",
    )
    expect(
        not any("process_path" in rule for rule in legacy["route"]["rules"]),
        "legacy basename has no process_path",
    )
    pathed = build_singbox_config(
        _profile(DOC_V4),
        [r"C:\Games\foo.exe", r"D:\Tools\foo.exe", "legacy.exe"],
        lan_direct=False,
    )
    expect(
        any(rule.get("process_name") == ["legacy.exe"] for rule in pathed["route"]["rules"]),
        "mixed list keeps process_name",
    )
    expect(
        any(
            rule.get("process_path") == [r"C:\Games\foo.exe", r"D:\Tools\foo.exe"]
            for rule in pathed["route"]["rules"]
        ),
        "full paths use process_path",
    )
    expect(
        children_bypass_status() == "unsupported_no_native_descendant_matcher",
        "children stay unsupported",
    )
    expect(
        not any("process_path_regex" in rule for rule in pathed["route"]["rules"]),
        "no descendant matcher",
    )
    with TemporaryDirectory(prefix="cascade-s3-path-") as raw:
        dest = Path(raw) / "bypass-path.json"
        dest.write_text(json.dumps(pathed, indent=2), encoding="utf-8")
        try:
            check_config(dest)
        except RuntimeError as exc:
            raise SystemExit(f"fail: sing-box check process_path: {exc}") from exc

    _check(_profile(DOC_V4), lan_direct=False, label="ipv4")
    _check(_profile(DOC_V6), lan_direct=False, label="ipv6")
    _check(_profile(DOC_HOST), lan_direct=False, label="hostname")
    _check(_profile(DOC_V4), lan_direct=True, label="lan_on")
    _check(_profile(DOC_V4), lan_direct=False, label="lan_off")
    _check(_profile(DOC_HOST), lan_direct=False, label="steal_on", steal_default=True)
    print("sing-box stage3 tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
