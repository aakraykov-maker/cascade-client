"""Pure connection state machine. No Tk, no helper I/O."""

from __future__ import annotations

from enum import Enum


class ConnState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    ERROR = "error"


def tray_disconnect_action(*, connecting: bool, connected: bool) -> str:
    if connecting:
        return "cancel"
    if connected:
        return "disconnect"
    return "none"


def after_disconnect_on_cancel(pending) -> None:
    return None


def profile_change_while_connected(*, connected: bool) -> str:
    if connected:
        return "reconnect"
    return "select"


def apply_status_poll(state: ConnState, helper_state: str) -> ConnState:
    if helper_state == "connected":
        return ConnState.CONNECTED
    if state is ConnState.CONNECTING:
        return state
    if state is ConnState.CONNECTED:
        return ConnState.ERROR
    if helper_state == "engine_exited":
        return ConnState.ERROR
    return ConnState.DISCONNECTED


def health_lost(state: ConnState) -> ConnState:
    if state is ConnState.CONNECTED:
        return ConnState.ERROR
    return state
