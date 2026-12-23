"""DNS resolver cache flush sites. Does not start TUN, spawn ipconfig, or reset the stack."""

from __future__ import annotations

import logging
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from dns_guard import flush_resolver_cache
from engine import Readiness, ReadinessReason
from engine_helper import EngineSession

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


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


def _enter_start(stack: ExitStack, *, path_ready: bool, ready_ok: bool, flush: Mock) -> None:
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
    stack.enter_context(patch("engine_helper.arm_ipv6_block", return_value=["Ethernet"]))
    stack.enter_context(patch("engine_helper.clear_ipv6_block"))
    stack.enter_context(patch("engine_helper.drop_leftover_tun"))
    stack.enter_context(patch("engine_helper.flush_resolver_cache", flush))


def _method(src: str, name: str) -> str:
    token = f"def {name}("
    start = src.find(token)
    expect(start >= 0, f"missing {name}")
    rest = src[start + len(token) :]
    nxt = rest.find("\n    def ")
    return src[start:] if nxt < 0 else src[start : start + len(token) + nxt]


def _assert_source() -> None:
    helper = (ROOT / "engine_helper.py").read_text(encoding="utf-8")
    guard = (ROOT / "dns_guard.py").read_text(encoding="utf-8")
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    folded = (helper + "\n" + guard).casefold()
    expect("DnsFlushResolverCache" in guard, "flush uses DnsFlushResolverCache")
    expect("dnsapi" in guard, "flush loads dnsapi")
    expect("ipconfig" not in folded, "flush does not spawn ipconfig")
    expect("winsock" not in folded, "flush does not reset winsock")
    expect("int ip reset" not in folded, "flush does not reset the IP stack")
    start = _method(helper, "_start_locked")
    started = start.find("start_singbox")
    ready = start.find("if ready.ok:")
    arm = start.find("arm_port53_block()")
    wait = start.find("wait_until_ready")
    flushed = start.find("flush_resolver_cache()")
    expect(0 <= started < arm < wait, "arm follows sing-box start and precedes ready wait")
    expect(0 <= ready < flushed, "successful start flushes after ready")
    expect("arm_port53_block()" not in start[ready:], "ready path does not arm")
    stop = _method(helper, "_stop_locked")
    module_next = stop.find("\ndef ")
    if module_next > 0:
        stop = stop[:module_next]
    expect("flush_resolver_cache()" in stop, "stop flushes after teardown")
    expect(stop.find("drop_leftover_tun") < stop.find("flush_resolver_cache()"), "stop flushes after tun drop")
    recover = _method(helper, "recover")
    expect("flush_resolver_cache" not in recover, "recover itself does not flush")
    restore = _method(app, "_restore_connected_watch")
    expect("flush_resolver_cache" not in restore, "GUI reattach does not flush")
    expect("recover_stale_path" not in restore, "GUI reattach does not recover-stop")
    expect("teardown_vpn_session" not in restore, "GUI reattach does not disconnect")
    boot = _method(app, "_boot_session")
    expect("recover_stale_path" not in boot, "GUI boot warmup does not recover-stop")
    expect("_ensure_helper" not in boot, "GUI boot warmup does not ensure helper")
    expect("except Exception" in boot, "GUI boot warmup exception still finishes boot")
    reattach = _method(app, "_reattach_snapshot")
    expect("recover_stale_path" not in reattach, "GUI reattach snapshot does not recover")
    expect("flush_resolver_cache" not in reattach, "GUI reattach snapshot does not flush")


def _assert_api_success_and_failure() -> None:
    old = os.environ.get("LOCALAPPDATA")
    try:
        with TemporaryDirectory(prefix="cascade-dns-flush-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("helper")
            api = Mock(return_value=1)
            dnsapi = Mock()
            dnsapi.DnsFlushResolverCache = api
            with patch("dns_guard.ctypes.WinDLL", return_value=dnsapi) as load:
                flush_resolver_cache()
            expect(load.call_args[0][0] == "dnsapi", "loads dnsapi.dll")
            expect(api.call_count == 1, "successful flush calls DnsFlushResolverCache once")
            _close_logger("helper")
            text = (Path(raw) / "CascadeClient" / "logs" / "helper.log").read_text(encoding="utf-8")
            expect("dns cache flushed" in text, "successful flush is logged")

            _close_logger("helper")
            api = Mock(return_value=0)
            dnsapi = Mock()
            dnsapi.DnsFlushResolverCache = api
            with patch("dns_guard.ctypes.WinDLL", return_value=dnsapi):
                flush_resolver_cache()
            _close_logger("helper")
            text = (Path(raw) / "CascadeClient" / "logs" / "helper.log").read_text(encoding="utf-8")
            expect("dns cache flush failed" in text, "failed flush logs a warning")

            _close_logger("helper")
            with patch("dns_guard.ctypes.WinDLL", side_effect=OSError("dnsapi missing")):
                flush_resolver_cache()
            _close_logger("helper")
            text = (Path(raw) / "CascadeClient" / "logs" / "helper.log").read_text(encoding="utf-8")
            expect("dns cache flush failed" in text, "missing API logs a warning")
    finally:
        _close_logger("helper")
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def _with_temp_logs(fn):
    old = os.environ.get("LOCALAPPDATA")
    try:
        with TemporaryDirectory(prefix="cascade-dns-flush-session-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("helper")
            fn()
            _close_logger("helper")
    finally:
        _close_logger("helper")
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def _assert_session_sites() -> None:
    flushed = Mock()
    session = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, flush=flushed)
        started = session._start_locked(Path("unused-ready.json"))
    expect(started.state == "ready", "successful start stays ready")
    expect(flushed.call_count == 1, "successful start flushes once")

    flushed.reset_mock()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, flush=flushed)
        again = session._start_locked(Path("unused-already-ready.json"))
    expect(again.state == "ready", "already-ready start stays ready")
    expect(flushed.call_count == 0, "already-ready start does not flush")

    flushed.reset_mock()
    session.watch_pid = None
    with (
        patch("engine_helper.clear_port53_block"),
        patch("engine_helper.clear_ipv6_block"),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.flush_resolver_cache", flushed),
    ):
        session.recover()
    expect(flushed.call_count == 0, "recover that keeps a live engine does not flush")
    expect(session.supervisor is not None and session.supervisor.alive(), "recover keeps the live engine")

    flushed.reset_mock()
    with (
        patch("engine_helper.clear_port53_block"),
        patch("engine_helper.clear_ipv6_block"),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.flush_resolver_cache", flushed),
    ):
        session._stop_locked()
    expect(flushed.call_count == 1, "stop after a live session flushes")
    expect(session.supervisor is None, "stop clears the supervisor")

    flushed.reset_mock()
    idle = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=False, ready_ok=False, flush=flushed)
        unreachable = idle._start_locked(Path("unused-unreachable.json"))
    expect(unreachable.state == "unreachable", "unreachable before steal stays unreachable")
    expect(flushed.call_count == 0, "unreachable before steal does not flush")
    expect(idle.supervisor is None, "unreachable before steal does not keep a supervisor")

    flushed.reset_mock()
    failed = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=False, flush=flushed)
        dead = failed._start_locked(Path("unused-failed-ready.json"))
    expect(dead.state == "dead", "failed ready stays dead")
    expect(flushed.call_count == 1, "failed start after bring-up flushes on teardown")
    expect(failed.supervisor is None, "failed start tears the session down")

    live = EngineSession()
    live.supervisor = _FakeSupervisor()
    live.supervisor.started = True
    with (
        patch("engine_helper.clear_port53_block"),
        patch("engine_helper.clear_ipv6_block"),
        patch("engine_helper.drop_leftover_tun"),
        patch("engine_helper.flush_resolver_cache", side_effect=RuntimeError("flush boom")),
    ):
        live._stop_locked()
    expect(live.supervisor is None, "flush exception does not fail disconnect")

    ready_fail = EngineSession()
    with ExitStack() as stack:
        _enter_start(stack, path_ready=True, ready_ok=True, flush=Mock(side_effect=RuntimeError("flush boom")))
        started = ready_fail._start_locked(Path("unused-flush-raise.json"))
    expect(started.state == "ready", "flush exception does not fail connect")


def _assert_flush_failure_does_not_fail_session() -> None:
    session = EngineSession()
    with ExitStack() as stack:
        ready = Readiness(True, ReadinessReason.READY)
        stack.enter_context(patch("engine_helper._outbound_endpoint", return_value=("example.invalid", 443)))
        stack.enter_context(patch("engine_helper._probe_path", return_value=True))
        stack.enter_context(patch("engine_helper.may_steal_default_route", return_value=True))
        stack.enter_context(patch("engine_helper._enable_default_route"))
        stack.enter_context(patch("engine_helper.EngineSupervisor", _FakeSupervisor))
        stack.enter_context(patch("engine_helper.reserve_loopback_port", return_value=12345))
        stack.enter_context(patch("engine_helper.attach_clash_api"))
        stack.enter_context(patch("engine_helper.check_config"))
        stack.enter_context(patch("engine_helper.wait_until_ready", return_value=ready))
        stack.enter_context(patch("engine_helper.arm_port53_block", return_value=["Ethernet"]))
        stack.enter_context(patch("engine_helper.clear_port53_block"))
        stack.enter_context(patch("engine_helper.arm_ipv6_block", return_value=["Ethernet"]))
        stack.enter_context(patch("engine_helper.clear_ipv6_block"))
        stack.enter_context(patch("engine_helper.drop_leftover_tun"))
        stack.enter_context(patch("dns_guard.ctypes.WinDLL", side_effect=OSError("dnsapi missing")))
        started = session._start_locked(Path("unused-flush-fail.json"))
    expect(started.state == "ready", "flush API failure does not fail connect")

    with (
        patch("engine_helper.clear_port53_block"),
        patch("engine_helper.clear_ipv6_block"),
        patch("engine_helper.drop_leftover_tun"),
        patch("dns_guard.ctypes.WinDLL", side_effect=OSError("dnsapi missing")),
    ):
        session._stop_locked()
    expect(session.supervisor is None, "flush API failure does not fail disconnect")


def main() -> int:
    _assert_source()
    _assert_api_success_and_failure()
    _with_temp_logs(_assert_session_sites)
    _with_temp_logs(_assert_flush_failure_does_not_fail_session)
    print("dns flush tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
