"""Internet IPv6 block selection. Does not add or remove WFP filters and does not start TUN."""

from __future__ import annotations

import ipaddress
import logging
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from dns_guard import (
    IPV6_RULE_NAME,
    RULE_NAME,
    IfRow,
    arm_ipv6_block,
    clear_ipv6_block,
    ipv6_filter_specs,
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
_INTERNET = ipaddress.IPv6Network("2000::/3")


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
    expect(TUN_INTERFACE_NAME not in chosen, "own tun is not selected")


def _assert_filter_specs() -> None:
    specs = ipv6_filter_specs(0xABC)
    expect(len(specs) == 1, "one adapter gets one internet ipv6 filter")
    spec = specs[0]
    expect(spec.layer == "v6", "ipv6 layer only")
    expect(spec.remote_network == "2000::/3", "internet prefix is 2000::/3")
    expect(spec.prefix_length == 3, "prefix length is 3")
    expect(spec.luid == 0xABC, "filter binds the adapter luid")
    expect(spec.display_name == IPV6_RULE_NAME, "stable ipv6 rule name")
    expect(spec.display_name != RULE_NAME, "ipv6 name is distinct from port-53")
    expect(ipaddress.IPv6Address("2001:db8::1") in _INTERNET, "global ipv6 is in 2000::/3")
    expect(ipaddress.IPv6Address("fe80::1") not in _INTERNET, "link-local is outside 2000::/3")
    expect(ipaddress.IPv6Address("fd00::1") not in _INTERNET, "ula is outside 2000::/3")
    expect(ipaddress.IPv6Address("fc00::1") not in _INTERNET, "lan ula is outside 2000::/3")
    expect("fe80" not in spec.remote_network, "spec does not name link-local")
    expect(spec.remote_network != "::/0", "spec is not the ipv6 default route")
    guard = (ROOT / "dns_guard.py").read_text(encoding="utf-8")
    folded = guard.casefold()
    expect("powershell" not in folded, "guard does not use powershell")
    expect("netsh" not in folded, "guard does not use netsh")
    expect("disable_ipv6" not in folded, "guard does not disable ipv6")
    expect("stoproutingipv6" not in folded, "guard does not copy amnezia ipv6 stop")
    expect("fwpmfilteradd0" in folded, "arm uses FwpmFilterAdd0")
    expect("fwpm_session_flag_dynamic" not in folded, "session is not dynamic-only")
    expect("darkmcascadeipv6" in folded, "ipv6 display name is documented")
    expect("2000::/3" in guard, "guard records the internet prefix")
    expect("strict_route" not in folded, "guard does not set strict_route")
    expect("::/0" not in guard, "guard adds no ipv6 default route")
    expect("fdfe:dcba" not in guard, "guard adds no ipv6 tun address")


def _assert_hooks() -> None:
    helper = (ROOT / "engine_helper.py").read_text(encoding="utf-8")
    start = helper[helper.find("def _start_locked") : helper.find("def wait_ready")]
    probe = start.find("_probe_path")
    steal = start.find("_enable_default_route")
    started = start.find("start_singbox")
    arm53 = start.find("arm_port53_block()")
    arm6 = start.find("arm_ipv6_block()")
    wait = start.find("wait_until_ready")
    ready = start.find("if ready.ok:")
    expect(0 <= probe < steal < started < arm53 < arm6 < wait, "ipv6 block arms after sing-box start, before ready")
    expect(arm6 < ready, "ipv6 arm is not on the ready path")
    expect("arm_ipv6_block()" not in start[ready:], "ready path does not arm ipv6 again")
    wait_src = helper[helper.find("def wait_ready") : helper.find("def recover")]
    expect("arm_ipv6_block" not in wait_src, "wait_ready does not arm ipv6")
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    expect("arm_ipv6_block" not in app, "GUI start does not arm ipv6")
    stop = helper[helper.find("def _stop_locked") : helper.find("def _start_reply")]
    expect("clear_ipv6_block()" in stop, "disconnect clears the ipv6 block")
    serve = helper[helper.find("def serve") :]
    expect(serve.find("clear_ipv6_block()") < serve.find("while True"), "helper starts with the ipv6 block off")
    recover = helper[helper.find("def recover") : helper.find("def stop")]
    expect("clear_ipv6_block" not in recover, "recover itself does not clear ipv6")
    conf = build_singbox_config(
        VlessProfile(host="example.invalid", port=443, uuid="00000000-0000-0000-0000-000000000000", remark="t"),
        [],
    )
    tun = conf["inbounds"][0]
    expect(tun["strict_route"] is False, "strict_route stays off")
    expect(all(":" not in item for item in tun["address"]), "tun stays ipv4")
    expect("::/0" not in str(conf), "no ipv6 default route")
    expect("2000::/3" not in str(tun.get("route_address") or []), "no public ipv6 via tun")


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
        with TemporaryDirectory(prefix="cascade-ipv6-clear-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("helper")
            with patch("dns_guard._clear_ipv6_filters", return_value=(1, "not found")):
                clear_ipv6_block()
            log_path = Path(raw) / "CascadeClient" / "logs" / "helper.log"
            _close_logger("helper")
            text = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
            expect("ipv6 block clear failed" not in text, "missing filter clear is success")
            with patch("dns_guard._clear_ipv6_filters", return_value=(0, "")):
                clear_ipv6_block()
            _close_logger("helper")
            text = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
            expect("ipv6 block clear failed" not in text, "absent filter clear is success")
            with patch(
                "dns_guard._clear_ipv6_filters",
                return_value=(1, "Access denied"),
            ):
                with patch("dns_guard._ipv6_block_present", return_value=True):
                    clear_ipv6_block()
            _close_logger("helper")
            text = log_path.read_text(encoding="utf-8")
            expect("ipv6 block clear failed code=1" in text, "real clear failure still logs")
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
        with TemporaryDirectory(prefix="cascade-ipv6-arm-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("helper")
            with (
                patch("dns_guard.read_if_rows", return_value=[ethernet]),
                patch("dns_guard.read_address_types", return_value={"ethernet": 6}),
                patch("dns_guard._clear_ipv6_filters", return_value=(0, "")),
                patch(
                    "dns_guard._arm_ipv6_filters",
                    return_value=(1, "The specified interface was not found", []),
                ),
            ):
                aliases = arm_ipv6_block()
            expect(aliases == [], "failed arm returns no aliases")
            _close_logger("helper")
            text = (Path(raw) / "CascadeClient" / "logs" / "helper.log").read_text(encoding="utf-8")
            expect("ipv6 block failed code=1" in text, "failed arm logs the code")
            expect("interface was not found" in text, "failed arm logs the error text")
            expect("ipv6 block armed" not in text, "failed arm is not logged as armed")
            ethernet_luid = IfRow("Ethernet", 6, True, False, 11)
            ghost = IfRow("Ghost", 6, True, False, 0)
            with (
                patch("dns_guard.read_if_rows", return_value=[ethernet_luid, ghost]),
                patch("dns_guard.read_address_types", return_value={"ethernet": 6, "ghost": 6}),
                patch("dns_guard._clear_ipv6_filters", return_value=(0, "")),
                patch(
                    "dns_guard._arm_ipv6_filters",
                    return_value=(0, "", ["Ethernet"]),
                ) as armed,
            ):
                aliases = arm_ipv6_block()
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
    stack.enter_context(patch("engine_helper.arm_port53_block", return_value=["Ethernet"]))
    stack.enter_context(patch("engine_helper.clear_port53_block"))
    stack.enter_context(patch("engine_helper.arm_ipv6_block", arm))
    stack.enter_context(patch("engine_helper.clear_ipv6_block", clear))
    stack.enter_context(patch("engine_helper.drop_leftover_tun"))
    stack.enter_context(patch("engine_helper.flush_resolver_cache"))


def _assert_arm_with_steal() -> None:
    order: list[str] = []
    arm = Mock(side_effect=lambda: order.append("arm6") or ["Ethernet"])
    clear = Mock(side_effect=lambda: order.append("clear6"))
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
                "engine_helper.arm_port53_block",
                side_effect=lambda: order.append("arm53") or ["Ethernet"],
            )
        )
        stack.enter_context(
            patch(
                "engine_helper.clear_port53_block",
                side_effect=lambda: order.append("clear53"),
            )
        )
        stack.enter_context(
            patch(
                "engine_helper.wait_until_ready",
                side_effect=lambda *_args, **_kwargs: (
                    order.append("ready") or Readiness(True, ReadinessReason.READY)
                ),
            )
        )
        started = session._start_locked(Path("unused-ipv6-arm-steal.json"))
    expect(started.state == "ready", "successful start stays ready")
    expect(
        order[:8] == ["clear53", "clear6", "probe", "auto_route", "start", "arm53", "arm6", "ready"],
        "ipv6 arm happens after sing-box start and before wait_until_ready",
    )
    expect(arm.call_count == 1, "successful start arms ipv6 once")
    expect(clear.call_count == 1, "fresh start clears leftover ipv6 before steal")

    arm.reset_mock()
    clear.reset_mock()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, arm=arm, clear=clear)
        again = session._start_locked(Path("unused-ipv6-already-ready.json"))
    expect(again.state == "ready", "already-ready start stays ready")
    expect(arm.call_count == 0, "already-ready start does not re-arm ipv6")
    expect(clear.call_count == 0, "already-ready start does not clear a live ipv6 block")

    failed_arm = Mock(return_value=[])
    clear.reset_mock()
    fail_open = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, arm=failed_arm, clear=clear)
        opened = fail_open._start_locked(Path("unused-ipv6-arm-fail.json"))
    expect(opened.state == "ready", "ipv6 arm failure still returns ready")
    expect(failed_arm.call_count == 1, "failed ipv6 arm is still attempted with steal")

    arm.reset_mock()
    clear.reset_mock()
    dead = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=False, arm=arm, clear=clear)
        failed = dead._start_locked(Path("unused-ipv6-failed-ready.json"))
    expect(failed.state == "dead", "failed ready stays dead")
    expect(arm.call_count == 1, "failed ready still armed ipv6 with steal")
    expect(clear.call_count == 2, "failed ready after steal clears the ipv6 block")
    expect(dead.supervisor is None, "failed start tears the session down")

    arm.reset_mock()
    clear.reset_mock()
    idle = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=False, ready_ok=False, arm=arm, clear=clear)
        unreachable = idle._start_locked(Path("unused-ipv6-unreachable.json"))
    expect(unreachable.state == "unreachable", "unreachable before steal stays unreachable")
    expect(arm.call_count == 0, "unreachable before steal does not arm ipv6")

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
            boom._start_locked(Path("unused-ipv6-start-raise.json"))
        except RuntimeError:
            raised = True
        expect(raised, "start_singbox failure still raises")
        expect(arm.call_count == 0, "start_singbox failure before arm does not arm ipv6")
        boom._stop_locked()
        expect(clear.call_count >= 1, "start_singbox failure cleanup still clears ipv6")


def _assert_live_tunnel_keeps_block() -> None:
    cleared: list[str] = []

    def _mark_clear() -> None:
        cleared.append("clear")

    session = EngineSession()
    session.supervisor = _FakeSupervisor()
    session.supervisor.started = True
    session.watch_pid = None
    with (
        patch("engine_helper.clear_port53_block"),
        patch("engine_helper.clear_ipv6_block", side_effect=_mark_clear),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.arm_port53_block"),
        patch("engine_helper.arm_ipv6_block") as arm,
        patch("engine_helper.flush_resolver_cache"),
    ):
        session.recover()
        started = session._start_locked(Path("unused-ipv6-live-start.json"))
    expect(cleared == [], "recover and start do not clear a live tunnel ipv6 block")
    expect(started.state == "ready", "start of a live tunnel stays ready")
    expect(arm.call_count == 0, "live start does not re-arm by tearing the tunnel down")
    expect(session.supervisor is not None and session.supervisor.alive(), "live engine stays up")

    session.watch_pid = 1
    with (
        patch("engine_helper._pid_alive", return_value=False),
        patch("engine_helper.clear_port53_block"),
        patch("engine_helper.clear_ipv6_block", side_effect=_mark_clear),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.flush_resolver_cache"),
    ):
        session.recover()
    expect(cleared == ["clear"], "recover clears the ipv6 block after the GUI is gone")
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
    print("ipv6 block tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
