"""Connection state machine. No tunnel."""

from __future__ import annotations

from connection import (
    ConnState,
    after_disconnect_on_cancel,
    apply_status_poll,
    health_lost,
    profile_change_while_connected,
    tray_disconnect_action,
)


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    expect(
        tray_disconnect_action(connecting=True, connected=False) == "cancel",
        "tray disconnect while connecting cancels",
    )
    expect(
        tray_disconnect_action(connecting=False, connected=True) == "disconnect",
        "tray disconnect while up",
    )
    expect(after_disconnect_on_cancel("cb") is None, "cancel clears after-disconnect")
    expect(
        profile_change_while_connected(connected=True) == "reconnect",
        "switch profile reconnects",
    )
    expect(
        apply_status_poll(ConnState.CONNECTED, "engine_exited") is ConnState.ERROR,
        "engine exit is error",
    )
    expect(
        apply_status_poll(ConnState.CONNECTED, "idle") is ConnState.ERROR,
        "idle while connected is error",
    )
    expect(
        apply_status_poll(ConnState.CONNECTED, "connected") is ConnState.CONNECTED,
        "connected stays connected",
    )
    expect(health_lost(ConnState.CONNECTED) is ConnState.ERROR, "lost health is error")
    print("connection tests ok")
    return 0


def test_main() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
