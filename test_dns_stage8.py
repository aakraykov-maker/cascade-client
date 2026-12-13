"""Stage 8 DNS stays the pre-tunnel section. Port 53 via the server cannot pick a resolver."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import VlessProfile, build_singbox_config, check_config, write_runtime_config

DOC_V4 = "192.0.2.1"
DOC_HOST = "example.invalid"
DUMMY_ID = "00000000-0000-0000-0000-000000000000"


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _profile(host: str) -> VlessProfile:
    return VlessProfile(host=host, port=443, uuid=DUMMY_ID, remark="t")


def _assert_dns(conf: dict) -> None:
    expect(conf["dns"] == {"servers": [{"type": "local", "tag": "local"}]}, "dns is local only")
    expect(conf["route"]["default_domain_resolver"] == "local", "route resolver is local")
    expect(conf["inbounds"][0]["dns_mode"] == "disabled", "tun dns stays disabled")
    expect(
        not any(rule.get("action") == "hijack-dns" for rule in conf["route"]["rules"]),
        "no hijack-dns",
    )
    expect(
        not any(server.get("detour") == "proxy" for server in conf["dns"]["servers"]),
        "no proxy dns detour",
    )


def main() -> int:
    _assert_dns(build_singbox_config(_profile(DOC_HOST), [], lan_direct=False))
    _assert_dns(build_singbox_config(_profile(DOC_V4), [], lan_direct=True))
    with TemporaryDirectory(prefix="cascade-s8-") as raw:
        dest = Path(raw) / "run.json"
        write_runtime_config(_profile(DOC_HOST), dest, lan_direct=False, steal_default=True)
        try:
            check_config(dest)
        except RuntimeError as exc:
            raise SystemExit(f"fail: sing-box check: {exc}") from exc
        loaded = json.loads(dest.read_text(encoding="utf-8"))
        _assert_dns(loaded)
    print("dns stage8 tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
