"""Stage 8 DNS: house resolver via the tunnel, DoH names hijacked, no address ban."""

from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import (
    DOH_DOMAIN_SUFFIXES,
    VlessProfile,
    build_singbox_config,
    check_config,
    house_resolver,
    write_runtime_config,
)

DOC_V4 = "192.0.2.1"
DOC_HOST = "example.invalid"
DUMMY_ID = "00000000-0000-0000-0000-000000000000"
PANEL_LOGIC = Path(r"E:\Projects\cascade-panel\logic.py")


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _profile(host: str) -> VlessProfile:
    return VlessProfile(host=host, port=443, uuid=DUMMY_ID, remark="t")


def _panel_house_gateway() -> str:
    text = PANEL_LOGIC.read_text(encoding="utf-8")
    match = re.search(r'^HOUSE_GATEWAY = "([^"]+)"', text, re.M)
    if match is None:
        raise SystemExit("fail: panel HOUSE_GATEWAY missing")
    return match.group(1)


def _tagged(conf: dict, tag: str) -> dict:
    found = [row for row in conf["dns"]["servers"] if row.get("tag") == tag]
    expect(len(found) == 1, f"one {tag} dns server")
    return found[0]


def _assert_shared(conf: dict) -> None:
    rules = conf["route"]["rules"]
    expect(rules[0].get("action") == "sniff", "sniff is first")
    expect(rules[1] == {"port": 53, "action": "hijack-dns"}, "port 53 hijack-dns")
    expect(rules[2] == {"protocol": "dns", "action": "hijack-dns"}, "sniffed dns hijack")
    doh = rules[3]
    expect(doh.get("action") == "hijack-dns", "doh names hijack-dns")
    expect(doh.get("domain_suffix") == list(DOH_DOMAIN_SUFFIXES), "doh suffixes")
    expect("ip_cidr" not in doh and "ip" not in str(doh), "doh rule is not an address ban")
    house = _tagged(conf, "house")
    expect(house.get("type") == "udp", "house dns is udp")
    expect(house.get("detour") == "proxy", "house dns detours via proxy")
    expect(house.get("server") == house_resolver(), "house dns uses house_resolver")
    expect(house.get("server") == _panel_house_gateway(), "house dns matches panel gateway")
    local = _tagged(conf, "local")
    expect(local.get("type") == "local" and local.get("detour") == "direct", "local stays direct")
    expect(conf["dns"].get("final") == "house", "default dns is the house resolver")
    expect(conf["dns"].get("reverse_mapping") is True, "dns reverse_mapping")
    expect(conf["route"].get("default_domain_resolver") == "house", "route resolver is house")
    tun = conf["inbounds"][0]
    expect(tun.get("dns_mode") == "hijack", "windows tun dns mode is hijack")
    expect(tun.get("strict_route") is False, "strict_route stays off")
    expect("stack" not in tun, "stack stays unset")


def main() -> int:
    host = build_singbox_config(_profile(DOC_HOST), [], lan_direct=False)
    _assert_shared(host)
    rules = host["dns"].get("rules") or []
    expect(rules == [{"domain": [DOC_HOST], "action": "route", "server": "local"}], "local only for hostname")
    ip_conf = build_singbox_config(_profile(DOC_V4), [], lan_direct=True)
    _assert_shared(ip_conf)
    expect(not ip_conf["dns"].get("rules"), "ip profile has no local dns rule")
    bypassed = build_singbox_config(
        _profile(DOC_V4),
        [],
        lan_direct=True,
        bypass_domains=["example.ru", "localhost", ""],
        bypass_cidrs=["203.0.113.0/24", "0.0.0.0/0", "nope"],
    )
    _assert_shared(bypassed)
    route = bypassed["route"]["rules"]
    lan_at = next(i for i, rule in enumerate(route) if "10.0.0.0/8" in (rule.get("ip_cidr") or []))
    cidr_at = next(
        i
        for i, rule in enumerate(route)
        if rule.get("ip_cidr") == ["203.0.113.0/24"] and rule.get("outbound") == "direct"
    )
    suffix_at = next(
        i
        for i, rule in enumerate(route)
        if rule.get("domain_suffix") == ["example.ru"] and rule.get("outbound") == "direct"
    )
    reject_at = next(i for i, rule in enumerate(route) if rule.get("ip_version") == 6)
    expect(lan_at < cidr_at < suffix_at < reject_at, "user direct rules sit after lan and before ipv6 reject")
    expect(
        bypassed["dns"].get("rules")
        == [{"domain_suffix": ["example.ru"], "action": "route", "server": "house"}],
        "user suffix uses tunneled house dns",
    )
    dumped = json.dumps(bypassed)
    expect("localhost" not in dumped, "rejected domain stays out")
    expect("0.0.0.0/0" not in dumped, "rejected cidr stays out")
    empty = build_singbox_config(
        _profile(DOC_HOST),
        [],
        lan_direct=False,
        bypass_domains=[],
        bypass_cidrs=[],
    )
    expect(empty["dns"].get("reverse_mapping") is True, "empty lists still set reverse_mapping")
    expect(
        empty["dns"].get("rules") == [{"domain": [DOC_HOST], "action": "route", "server": "local"}],
        "empty suffix list keeps the exact hostname rule",
    )
    expect(
        not any(
            rule.get("outbound") == "direct" and "domain_suffix" in rule
            for rule in empty["route"]["rules"]
        ),
        "empty domain list adds no direct suffix rule",
    )
    expect(
        not any(
            rule.get("outbound") == "direct" and "ip_cidr" in rule
            for rule in empty["route"]["rules"]
        ),
        "empty cidr list adds no direct cidr rule",
    )
    with TemporaryDirectory(prefix="cascade-s8-") as raw:
        dest = Path(raw) / "run.json"
        write_runtime_config(_profile(DOC_HOST), dest, lan_direct=False, steal_default=True)
        user_dest = Path(raw) / "bypass.json"
        user_dest.write_text(json.dumps(bypassed, indent=2), encoding="utf-8")
        try:
            check_config(dest)
            check_config(user_dest)
        except RuntimeError as exc:
            raise SystemExit(f"fail: sing-box check: {exc}") from exc
        loaded = json.loads(dest.read_text(encoding="utf-8"))
        _assert_shared(loaded)
    print("dns stage8 tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
