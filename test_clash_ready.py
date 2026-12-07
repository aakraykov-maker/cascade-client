"""Clash API ready check. Does not start sing-box with auto_route."""

from __future__ import annotations

from types import SimpleNamespace

import engine_helper
from engine_helper import EngineSession, handle_message
import helper_protocol


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    helper_protocol.read_helper_secret = lambda: "unit-test-secret"
    orig_ver = engine_helper._clash_version_ok
    orig_tun = engine_helper.tun_alias_exists
    orig_wait = engine_helper._wait_slice
    engine_helper._wait_slice = lambda handle, ms: 0

    session = EngineSession()
    session.clash_port = 9
    session.clash_secret = "s"
    session.proc = SimpleNamespace(poll=lambda: None, _handle=1)

    engine_helper._clash_version_ok = lambda sess: True
    engine_helper.tun_alias_exists = lambda name="cascade": True
    expect(engine_helper.wait_clash_ready(session, deadline_sec=0.5) == "ready", "ready")

    session.proc = SimpleNamespace(poll=lambda: 7, _handle=1)
    engine_helper._clash_version_ok = lambda sess: False
    engine_helper.tun_alias_exists = lambda name="cascade": False
    state = engine_helper.wait_clash_ready(session, deadline_sec=0.5)
    expect(state == "engine_exited", f"exited got {state}")

    session.proc = SimpleNamespace(poll=lambda: None, _handle=1)
    engine_helper._clash_version_ok = lambda sess: False
    engine_helper.tun_alias_exists = lambda name="cascade": True
    state = engine_helper.wait_clash_ready(session, deadline_sec=0.2)
    expect(state == "timeout", f"timeout got {state}")

    engine_helper._clash_version_ok = orig_ver
    engine_helper.tun_alias_exists = orig_tun
    engine_helper._wait_slice = orig_wait

    ping = handle_message(EngineSession(), {"op": "ping", "auth": "unit-test-secret"})
    expect(ping.get("ok") is True, "ping still works")
    print("clash ready tests ok")
    return 0


def test_main() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
