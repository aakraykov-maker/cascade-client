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
    with TemporaryDirectory(prefix="cascade-s8-") as raw:
        dest = Path(raw) / "run.json"
        write_runtime_config(_profile(DOC_HOST), dest, lan_direct=False, steal_default=True)
        try:
            check_config(dest)
        except RuntimeError as exc:
            raise SystemExit(f"fail: sing-box check: {exc}") from exc
        loaded = json.loads(dest.read_text(encoding="utf-8"))
        _assert_shared(loaded)
    print("dns stage8 tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
