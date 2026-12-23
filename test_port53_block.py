"""Port 53 block selection. Does not add or remove firewall rules and does not start TUN."""

from __future__ import annotations

import logging
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from dns_guard import (
    RULE_NAME,
    IfRow,
    arm_port53_block,
    clear_port53_block,
    port53_filter_specs,
    read_address_types,
    read_if_rows,
    select_port53_aliases,
)
from engine import (
    LEGACY_TUN_NAMES,
    TUN_INTERFACE_NAME,
    Readiness,
    ReadinessReason,
    VlessProfile,
    build_singbox_config,
)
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


def _assert_filter_specs() -> None:
    specs = port53_filter_specs(0xABC)
    expect(len(specs) == 4, "one adapter gets four filters")
    protocols = {(item.layer, item.protocol) for item in specs}
    expect(protocols == {("v4", 17), ("v4", 6), ("v6", 17), ("v6", 6)}, "udp and tcp stay separate on ipv4 and ipv6")
    expect(all(item.remote_port == 53 for item in specs), "remote port 53")
    expect(all(item.luid == 0xABC for item in specs), "filter binds the adapter luid")
    expect(all(item.display_name == RULE_NAME for item in specs), "stable rule name")
    udp = [item for item in specs if item.protocol == 17]
    tcp = [item for item in specs if item.protocol == 6]
    expect(len(udp) == 2 and len(tcp) == 2, "udp and tcp are not combined on one filter")
    guard = (ROOT / "dns_guard.py").read_text(encoding="utf-8")
    folded = guard.casefold()
    expect("powershell" not in folded, "guard does not use powershell")
    expect("get-netfirewallrule" not in folded, "guard does not query windows firewall cmdlets")
    expect("new-netfirewallrule" not in folded, "guard does not add windows firewall cmdlets")
    expect("fwpmfilteradd0" in folded, "arm uses FwpmFilterAdd0")
    expect("fwpm_session_flag_dynamic" not in folded, "session is not dynamic-only")
    expect("cocreateinstance" in folded, "legacy firewall cleanup uses COM")
    expect("e2b3c97f" in folded, "legacy firewall cleanup uses NetFwPolicy2")
    expect("strict_route" not in folded, "guard does not set strict_route")
    expect("::/0" not in guard, "guard adds no ipv6 default route")


def _assert_hooks() -> None:
    helper = (ROOT / "engine_helper.py").read_text(encoding="utf-8")
    start = helper[helper.find("def _start_locked") : helper.find("def wait_ready")]
    probe = start.find("_probe_path")
    steal = start.find("_enable_default_route")
    started = start.find("start_singbox")
    arm = start.find("arm_port53_block()")
    wait = start.find("wait_until_ready")
    ready = start.find("if ready.ok:")
    expect(0 <= probe < steal < started < arm < wait, "block arms after sing-box start, before ready")
    expect(arm < ready, "arm is not on the ready path")
    expect("arm_port53_block()" not in start[ready:], "ready path does not arm again")
    wait_src = helper[helper.find("def wait_ready") : helper.find("def recover")]
    expect("arm_port53_block" not in wait_src, "wait_ready does not arm")
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    expect("arm_port53_block" not in app, "GUI start does not arm")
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
        self.started = False
        self.stopped = False

    def alive(self) -> bool:
        return self.started and not self.stopped

    def start_singbox(self, config_path: Path, *, port: int, secret: str) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def note_shown_failure(self) -> str:
        return ""


def _assert_clear_absent_is_success() -> None:
    old = os.environ.get("LOCALAPPDATA")
    try:
        with TemporaryDirectory(prefix="cascade-p53-clear-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("helper")
            with patch("dns_guard._clear_port53_filters", return_value=(1, "not found")):
                clear_port53_block()
            log_path = Path(raw) / "CascadeClient" / "logs" / "helper.log"
            _close_logger("helper")
            text = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
            expect("port 53 block clear failed" not in text, "missing rule clear is success")
            with patch("dns_guard._clear_port53_filters", return_value=(0, "")):
                clear_port53_block()
            _close_logger("helper")
            text = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
            expect("port 53 block clear failed" not in text, "absent filter clear is success")
            with patch(
                "dns_guard._clear_port53_filters",
                return_value=(1, "Access denied"),
            ):
                with patch("dns_guard._port53_block_present", return_value=True):
                    clear_port53_block()
            _close_logger("helper")
            text = log_path.read_text(encoding="utf-8")
            expect("port 53 block clear failed code=1" in text, "real clear failure still logs")
            expect("Access denied" in text, "real clear failure keeps the error text")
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
                patch("dns_guard._clear_port53_filters", return_value=(0, "")),
                patch(
                    "dns_guard._arm_port53_filters",
                    return_value=(1, "The specified interface was not found", []),
                ),
            ):
                aliases = arm_port53_block()
            expect(aliases == [], "failed arm returns no aliases")
            _close_logger("helper")
            text = (Path(raw) / "CascadeClient" / "logs" / "helper.log").read_text(encoding="utf-8")
            expect("port 53 block failed code=1" in text, "failed arm logs the code")
            expect("interface was not found" in text, "failed arm logs the error text")
            expect("port 53 block armed" not in text, "failed arm is not logged as armed")
            ethernet_luid = IfRow("Ethernet", 6, True, False, 11)
            ghost = IfRow("Ghost", 6, True, False, 0)
            with (
                patch("dns_guard.read_if_rows", return_value=[ethernet_luid, ghost]),
                patch("dns_guard.read_address_types", return_value={"ethernet": 6, "ghost": 6}),
                patch("dns_guard._clear_port53_filters", return_value=(0, "")),
                patch(
                    "dns_guard._arm_port53_filters",
                    return_value=(0, "", ["Ethernet"]),
                ) as armed,
            ):
                aliases = arm_port53_block()
            expect(aliases == ["Ethernet"], "ghost alias is not required for a successful arm")
            expect(armed.call_args[0][0] == ["Ethernet", "Ghost"], "arm still sees the selected aliases")
            _close_logger("helper")
    finally:
        _close_logger("helper")
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def _enter_start(
    stack: ExitStack,
    *,
    path_ready: bool,
    ready_ok: bool,
    arm: Mock,
    clear: Mock,
) -> None:
    ready = Readiness(ready_ok, ReadinessReason.READY if ready_ok else ReadinessReason.DEADLINE)
    stack.enter_context(patch("engine_helper._outbound_endpoint", return_value=("example.invalid", 443)))
    stack.enter_context(patch("engine_helper._probe_path", return_value=path_ready))
    stack.enter_context(patch("engine_helper.may_steal_default_route", return_value=path_ready))
    stack.enter_context(patch("engine_helper._enable_default_route"))
    stack.enter_context(patch("engine_helper.EngineSupervisor", _FakeSupervisor))
    stack.enter_context(patch("engine_helper.reserve_loopback_port", return_value=12345))
    stack.enter_context(patch("engine_helper.attach_clash_api"))
    stack.enter_context(patch("engine_helper.check_config"))
    stack.enter_context(patch("engine_helper.wait_until_ready", return_value=ready))
    stack.enter_context(patch("engine_helper.arm_port53_block", arm))
    stack.enter_context(patch("engine_helper.clear_port53_block", clear))
    stack.enter_context(patch("engine_helper.arm_ipv6_block", return_value=["Ethernet"]))
    stack.enter_context(patch("engine_helper.clear_ipv6_block"))
    stack.enter_context(patch("engine_helper.drop_leftover_tun"))
    stack.enter_context(patch("engine_helper.flush_resolver_cache"))


def _assert_arm_with_steal() -> None:
    order: list[str] = []
    arm = Mock(side_effect=lambda: order.append("arm") or ["Ethernet"])
    clear = Mock(side_effect=lambda: order.append("clear"))
    session = EngineSession()
    original_start = _FakeSupervisor.start_singbox

    def _mark_start(self: _FakeSupervisor, config_path: Path, *, port: int, secret: str) -> None:
        order.append("start")
        original_start(self, config_path, port=port, secret=secret)

    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, arm=arm, clear=clear)
        stack.enter_context(
            patch(
                "engine_helper._probe_path",
                side_effect=lambda *_args, **_kwargs: order.append("probe") or True,
            )
        )
        stack.enter_context(
            patch(
                "engine_helper._enable_default_route",
                side_effect=lambda _path: order.append("auto_route"),
            )
        )
        stack.enter_context(patch.object(_FakeSupervisor, "start_singbox", _mark_start))
        stack.enter_context(
            patch(
                "engine_helper.wait_until_ready",
                side_effect=lambda *_args, **_kwargs: (
                    order.append("ready") or Readiness(True, ReadinessReason.READY)
                ),
            )
        )
        started = session._start_locked(Path("unused-arm-steal.json"))
    expect(started.state == "ready", "successful start stays ready")
    expect(
        order[:6] == ["clear", "probe", "auto_route", "start", "arm", "ready"],
        "arm happens after sing-box start and before wait_until_ready",
    )
    expect(arm.call_count == 1, "successful start arms once")
    expect(clear.call_count == 1, "fresh start clears leftover before steal")

    arm.reset_mock()
    clear.reset_mock()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, arm=arm, clear=clear)
        again = session._start_locked(Path("unused-already-ready.json"))
    expect(again.state == "ready", "already-ready start stays ready")
    expect(arm.call_count == 0, "already-ready start does not re-arm")
    expect(clear.call_count == 0, "already-ready start does not clear a live block")

    failed_arm = Mock(return_value=[])
    clear.reset_mock()
    fail_open = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, arm=failed_arm, clear=clear)
        opened = fail_open._start_locked(Path("unused-arm-fail.json"))
    expect(opened.state == "ready", "arm failure still returns ready")
    expect(failed_arm.call_count == 1, "failed arm is still attempted with steal")

    arm.reset_mock()
    clear.reset_mock()
    dead = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=False, arm=arm, clear=clear)
        failed = dead._start_locked(Path("unused-failed-ready.json"))
    expect(failed.state == "dead", "failed ready stays dead")
    expect(arm.call_count == 1, "failed ready still armed with steal")
    expect(clear.call_count == 2, "failed ready after steal clears the block")
    expect(dead.supervisor is None, "failed start tears the session down")

    arm.reset_mock()
    clear.reset_mock()
    idle = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=False, ready_ok=False, arm=arm, clear=clear)
        unreachable = idle._start_locked(Path("unused-unreachable.json"))
    expect(unreachable.state == "unreachable", "unreachable before steal stays unreachable")
    expect(arm.call_count == 0, "unreachable before steal does not arm")

    arm.reset_mock()
    clear.reset_mock()
    boom = EngineSession()

    def _raise_start(self: _FakeSupervisor, config_path: Path, *, port: int, secret: str) -> None:
        raise RuntimeError("start boom")

    raised = False
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, arm=arm, clear=clear)
        stack.enter_context(patch.object(_FakeSupervisor, "start_singbox", _raise_start))
        try:
            boom._start_locked(Path("unused-start-raise.json"))
        except RuntimeError:
            raised = True
        expect(raised, "start_singbox failure still raises")
        expect(arm.call_count == 0, "start_singbox failure before arm does not arm")
        boom._stop_locked()
        expect(clear.call_count >= 1, "start_singbox failure cleanup still clears")


def _assert_live_tunnel_keeps_block() -> None:
    cleared: list[str] = []

    def _mark_clear() -> None:
        cleared.append("clear")

    session = EngineSession()
    session.supervisor = _FakeSupervisor()
    session.supervisor.started = True
    session.watch_pid = None
    with (
        patch("engine_helper.clear_port53_block", side_effect=_mark_clear),
        patch("engine_helper.clear_ipv6_block"),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.arm_port53_block") as arm,
        patch("engine_helper.arm_ipv6_block"),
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
        patch("engine_helper.clear_ipv6_block"),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.flush_resolver_cache"),
    ):
        session.recover()
    expect(cleared == ["clear"], "recover clears the block after the GUI is gone")
    expect(session.supervisor is None, "recover stops the engine after the GUI is gone")


def main() -> int:
    _assert_selection()
    _assert_filter_specs()
    _assert_hooks()
    _assert_live_selection()
    _assert_clear_absent_is_success()
    _assert_arm_failure_logs()
    _assert_arm_with_steal()
    _assert_live_tunnel_keeps_block()
    print("port 53 block tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
