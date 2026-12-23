"""Port 53 block selection. Does not add or remove firewall rules and does not start TUN."""

from __future__ import annotations

import base64
import logging
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dns_guard import (
    RULE_NAME,
    IfRow,
    arm_port53_block,
    clear_port53_block,
    firewall_script,
    read_address_types,
    read_if_rows,
    select_port53_aliases,
)
from engine import LEGACY_TUN_NAMES, TUN_INTERFACE_NAME, VlessProfile, build_singbox_config
from engine_helper import EngineSession

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _types(*rows: IfRow) -> dict[str, int]:
    return {row.alias.casefold(): row.if_type for row in rows}


def _assert_selection() -> None:
    ethernet = IfRow("Ethernet", 6, True, False)
    wifi = IfRow("Wi-Fi", 71, True, False)
    virtual = IfRow("VirtualUplink", 53, False, False)
    virtual_marked = IfRow("OtherVirtual", 53, True, False)
    other_virtual = IfRow("HyperVisor", 6, False, False)
    filt = IfRow("Ethernet-WFP", 6, True, True)
    loop = IfRow("Loopback Pseudo-Interface 1", 24, False, False)
    own = IfRow(TUN_INTERFACE_NAME, 6, True, False)
    legacy = IfRow(LEGACY_TUN_NAMES[0], 53, False, False)
    mismatch = IfRow("Ethernet", 6, True, False)
    rows = [ethernet, wifi, virtual, virtual_marked, other_virtual, filt, loop, own, legacy]
    chosen = select_port53_aliases(rows, _types(*rows))
    expect(chosen == ["Ethernet", "Wi-Fi"], "only hardware non-virtual adapters")
    disagreed = select_port53_aliases([mismatch], {"ethernet": 71})
    expect(disagreed == [], "ifType mismatch is not blocked")
    expect(select_port53_aliases([ethernet], {}) == ["Ethernet"], "missing cross-check still allows hardware")


def _decoded_names(script: str) -> list[str]:
    match = re.search(r"FromBase64String\('([A-Za-z0-9+/=]+)'\)", script)
    expect(match is not None, "aliases travel as base64")
    assert match is not None
    text = base64.b64decode(match.group(1)).decode("utf-8")
    return [line for line in text.split("\n") if line]


def _assert_script() -> None:
    names = ["Ethernet", "Wi-Fi 2"]
    script = firewall_script(names, add=True)
    expect(_decoded_names(script) == names, "script keeps the selected aliases")
    expect("RemotePort 53" in script, "remote port 53")
    expect("UDP" in script and "TCP" in script, "udp and tcp")
    expect("Outbound" in script and "Block" in script, "outbound block")
    expect(RULE_NAME in script, "stable rule name")
    folded = script.casefold()
    expect("strict_route" not in folded, "script does not set strict_route")
    expect("interfacetype" not in folded, "script does not use a blanket interface type")
    expect("::/0" not in script, "script adds no ipv6 default route")
    expect("Get-NetAdapter" in script, "arm checks that the alias can bind")
    expect("continue" in script, "arm skips an alias Windows Firewall cannot bind")
    cleared = firewall_script([], add=False)
    expect("Remove-NetFirewallRule" in cleared, "clear removes the rule")
    expect("New-NetFirewallRule" not in cleared, "clear does not add a rule")
    expect("FromBase64String" not in cleared, "clear carries no alias list")
    expect("exit 0" in cleared, "clear succeeds when the rule is already gone")


def _assert_hooks() -> None:
    helper = (ROOT / "engine_helper.py").read_text(encoding="utf-8")
    start = helper[helper.find("def _start_locked") : helper.find("def wait_ready")]
    ready = start.find("if ready.ok:")
    arm = start.find("arm_port53_block()")
    expect(0 <= ready < arm, "block arms only after the tunnel is ready")
    expect("clear_port53_block()" in helper[helper.find("def _stop_locked") : helper.find("def _start_reply")], "disconnect clears the block")
    serve = helper[helper.find("def serve") :]
    expect(serve.find("clear_port53_block()") < serve.find("while True"), "helper starts with the block off")
    guard = (ROOT / "dns_guard.py").read_text(encoding="utf-8")
    expect("strict_route" not in guard, "guard does not set strict_route")
    expect("::/0" not in guard and "fdfe:dcba" not in guard, "guard adds no ipv6 route")
    conf = build_singbox_config(
        VlessProfile(host="example.invalid", port=443, uuid="00000000-0000-0000-0000-000000000000", remark="t"),
        [],
    )
    tun = conf["inbounds"][0]
    expect(tun["strict_route"] is False, "strict_route stays off")
    expect("fdfe:dcba" not in str(tun.get("address")), "tun stays ipv4")
    expect("::/0" not in str(conf), "no ipv6 default route")


def _assert_live_selection() -> None:
    rows = read_if_rows()
    types = read_address_types()
    expect(rows is not None and types is not None, "adapter tables readable")
    assert rows is not None and types is not None
    chosen = {alias.casefold() for alias in select_port53_aliases(rows, types)}
    own = {name.casefold() for name in (TUN_INTERFACE_NAME, *LEGACY_TUN_NAMES)}
    hardware_seen = False
    for row in rows:
        key = row.alias.strip().casefold()
        if not key:
            continue
        other = types.get(key)
        want = (
            row.hardware
            and not row.filter_interface
            and row.if_type not in {24, 53}
            and key not in own
            and not any(ord(ch) < 32 for ch in row.alias)
            and (other is None or other == row.if_type)
        )
        if want:
            hardware_seen = True
        expect((key in chosen) is want, "live selection does not match the hardware rule")
    expect(hardware_seen, "this pc has a hardware adapter to block")
    expect(not (chosen & own), "own tun is not blocked")


def _close_logger(name: str) -> None:
    log = logging.getLogger(name)
    for handler in list(log.handlers):
        handler.flush()
        handler.close()
        log.removeHandler(handler)


class _FakeSupervisor:
    def __init__(self) -> None:
        self.stopped = False

    def alive(self) -> bool:
        return not self.stopped

    def stop(self) -> None:
        self.stopped = True


def _assert_clear_absent_is_success() -> None:
    old = os.environ.get("LOCALAPPDATA")
    try:
        with TemporaryDirectory(prefix="cascade-p53-clear-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("helper")
            with patch("dns_guard._run_powershell", return_value=(1, "")) as run:
                run.side_effect = [(1, ""), (1, "")]
                clear_port53_block()
            log_path = Path(raw) / "CascadeClient" / "logs" / "helper.log"
            _close_logger("helper")
            text = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
            expect("port 53 block clear failed" not in text, "missing rule clear is success")
            with patch(
                "dns_guard._run_powershell",
                return_value=(1, "stderr=Remove-NetFirewallRule : Access denied"),
            ):
                with patch("dns_guard._port53_rules_present", return_value=True):
                    clear_port53_block()
            _close_logger("helper")
            text = log_path.read_text(encoding="utf-8")
            expect("port 53 block clear failed code=1" in text, "real clear failure still logs")
            expect("Access denied" in text, "real clear failure keeps powershell text")
            _close_logger("helper")
    finally:
        _close_logger("helper")
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def _assert_arm_failure_logs() -> None:
    old = os.environ.get("LOCALAPPDATA")
    ethernet = IfRow("Ethernet", 6, True, False)
    try:
        with TemporaryDirectory(prefix="cascade-p53-arm-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("helper")
            with (
                patch("dns_guard.read_if_rows", return_value=[ethernet]),
                patch("dns_guard.read_address_types", return_value={"ethernet": 6}),
                patch(
                    "dns_guard._run_powershell",
                    return_value=(1, "stderr=The specified interface was not found"),
                ),
            ):
                aliases = arm_port53_block()
            expect(aliases == [], "failed arm returns no aliases")
            _close_logger("helper")
            text = (Path(raw) / "CascadeClient" / "logs" / "helper.log").read_text(encoding="utf-8")
            expect("port 53 block failed code=1" in text, "failed arm logs the code")
            expect("interface was not found" in text, "failed arm logs powershell text")
            expect("port 53 block armed" not in text, "failed arm is not logged as armed")
    finally:
        _close_logger("helper")
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def _assert_live_tunnel_keeps_block() -> None:
    cleared: list[str] = []

    def _mark_clear() -> None:
        cleared.append("clear")

    session = EngineSession()
    session.supervisor = _FakeSupervisor()
    session.watch_pid = None
    with (
        patch("engine_helper.clear_port53_block", side_effect=_mark_clear),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.arm_port53_block") as arm,
        patch("engine_helper.flush_resolver_cache"),
    ):
        session.recover()
        started = session._start_locked(Path("unused-live-start.json"))
    expect(cleared == [], "recover and start do not clear a live tunnel block")
    expect(started.state == "ready", "start of a live tunnel stays ready")
    expect(arm.call_count == 0, "live start does not re-arm by tearing the tunnel down")
    expect(session.supervisor is not None and session.supervisor.alive(), "live engine stays up")

    session.watch_pid = 1
    with (
        patch("engine_helper._pid_alive", return_value=False),
        patch("engine_helper.clear_port53_block", side_effect=_mark_clear),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.flush_resolver_cache"),
    ):
        session.recover()
    expect(cleared == ["clear"], "recover clears the block after the GUI is gone")
    expect(session.supervisor is None, "recover stops the engine after the GUI is gone")


def main() -> int:
    _assert_selection()
    _assert_script()
    _assert_hooks()
    _assert_live_selection()
    _assert_clear_absent_is_success()
    _assert_arm_failure_logs()
    _assert_live_tunnel_keeps_block()
    print("port 53 block tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
