"""Stage 8 DNS: hijack port 53, house resolver via proxy, local only for the hostname."""

from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import (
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


def _servers(conf: dict) -> list[dict]:
    servers = conf["dns"]["servers"]
    expect(isinstance(servers, list), "dns servers list")
    return servers


def _tagged(conf: dict, tag: str) -> dict:
    found = [row for row in _servers(conf) if row.get("tag") == tag]
    expect(len(found) == 1, f"one {tag} dns server")
    return found[0]


def _local_mentions(conf: dict) -> list[str]:
    mentions: list[str] = []
    for rule in conf["dns"].get("rules") or []:
        if rule.get("server") == "local":
            mentions.append("dns-rule")
    proxy = next(item for item in conf["outbounds"] if item.get("tag") == "proxy")
    if proxy.get("domain_resolver") == "local":
        mentions.append("outbound")
    if conf["route"].get("default_domain_resolver") == "local":
        mentions.append("default")
    if conf["dns"].get("final") == "local":
        mentions.append("final")
    return mentions


def _assert_shared(conf: dict) -> None:
    rules = conf["route"]["rules"]
    expect(rules[0] == {"port": 53, "action": "hijack-dns"}, "hijack-dns is the first route rule")
    expect(
        sum(1 for rule in rules if rule.get("action") == "hijack-dns") == 1,
        "one hijack-dns rule",
    )
    house = _tagged(conf, "house")
    expect(house.get("type") == "udp", "house dns is udp")
    expect(house.get("detour") == "proxy", "house dns detours via proxy")
    expect(house.get("server_port") == 53, "house dns port 53")
    expect(house.get("server") == house_resolver(), "house dns uses house_resolver")
    expect(house.get("server") == _panel_house_gateway(), "house dns matches panel gateway")
    expect(house.get("server") not in {"8.8.8.8", "1.1.1.1", "8.8.4.4", "1.0.0.1"}, "not a foreign resolver")
    local = _tagged(conf, "local")
    expect(local.get("type") == "local", "local dns type")
    expect(local.get("detour") == "direct", "local dns stays off the tunnel")
    expect(conf["dns"].get("final") == "house", "default dns is the house resolver")
    expect(conf["dns"].get("strategy") == "ipv4_only", "ipv4 only, matching server UseIPv4")
    expect(conf["route"].get("default_domain_resolver") == "house", "route resolver is house")
    tun = conf["inbounds"][0]
    expect(tun.get("dns_mode") == "native", "windows uses the tun resolver")
    expect(tun.get("strict_route") is False, "strict_route stays off")


def main() -> int:
    host = build_singbox_config(_profile(DOC_HOST), [], lan_direct=False)
    _assert_shared(host)
    rules = host["dns"].get("rules") or []
    expect(len(rules) == 1, "one local dns rule")
    expect(
        rules[0] == {"domain": [DOC_HOST], "action": "route", "server": "local"},
        "local dns rule is only the outbound hostname",
    )
    proxy = next(item for item in host["outbounds"] if item.get("tag") == "proxy")
    expect(proxy.get("domain_resolver") == "local", "hostname outbound uses local")
    expect(_local_mentions(host) == ["dns-rule", "outbound"], "local is not the default resolver")

    ip_conf = build_singbox_config(_profile(DOC_V4), [], lan_direct=True)
    _assert_shared(ip_conf)
    expect(not ip_conf["dns"].get("rules"), "ip profile has no local dns rule")
    ip_proxy = next(item for item in ip_conf["outbounds"] if item.get("tag") == "proxy")
    expect("domain_resolver" not in ip_proxy, "ip outbound has no domain_resolver")
    expect(_local_mentions(ip_conf) == [], "ip profile does not send lookups to local")
    expect(ip_conf["route"]["rules"][0]["action"] == "hijack-dns", "hijack stays ahead of lan-direct")

    with TemporaryDirectory(prefix="cascade-s8-") as raw:
        dest = Path(raw) / "run.json"
        write_runtime_config(_profile(DOC_HOST), dest, lan_direct=False, steal_default=True)
        try:
            check_config(dest)
        except RuntimeError as exc:
            raise SystemExit(f"fail: sing-box check: {exc}") from exc
        loaded = json.loads(dest.read_text(encoding="utf-8"))
        expect(loaded["dns"]["final"] == "house", "written final is house")
        expect(loaded["inbounds"][0]["dns_mode"] == "native", "written tun dns is native")
        expect(loaded["route"]["rules"][0]["action"] == "hijack-dns", "written hijack-dns")
    print("dns stage8 tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
