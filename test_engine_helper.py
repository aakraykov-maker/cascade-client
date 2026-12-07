"""Helper protocol and service command. Does not start sing-box, the service, or schtasks /Run."""

from __future__ import annotations

from pathlib import Path

import helper_protocol
from engine_helper import (
    EngineSession,
    helper_command,
    handle_message,
)
from helper_protocol import HELPER_PROTO, LEGACY_AUTH_TOKEN, PIPE_NAME, SERVICE_NAME

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _method(src: str, name: str) -> str:
    token = f"def {name}("
    start = src.find(token)
    expect(start >= 0, f"missing {name}")
    rest = src[start + len(token) :]
    nxt = rest.find("\n    def ")
    return src[start:] if nxt < 0 else src[start : start + len(token) + nxt]


def main() -> int:
    helper_protocol.read_helper_secret = lambda: "unit-test-secret"
    session = EngineSession()
    ping = handle_message(session, {"op": "ping", "auth": "unit-test-secret"})
    expect(ping == {"ok": True, "proto": HELPER_PROTO}, "ping")
    denied = handle_message(session, {"op": "ping"})
    expect(denied.get("ok") is False, "ping without auth")
    unknown = handle_message(session, {"op": "nope", "auth": "unit-test-secret"})
    expect(unknown.get("ok") is False, "unknown op")
    orig_stop = EngineSession._stop_locked

    def _fake_stop(self) -> None:
        self.proc = None

    EngineSession._stop_locked = _fake_stop
    try:
        quitting = EngineSession()
        quit_reply = handle_message(quitting, {"op": "quit", "auth": LEGACY_AUTH_TOKEN})
        expect(quit_reply.get("ok") is True, "quit ok")
        expect(quitting.exit_serve is True, "quit ends helper process")
    finally:
        EngineSession._stop_locked = orig_stop
    cmd = helper_command()
    expect("--engine-service" in " ".join(cmd), "service flag")
    expect(PIPE_NAME.endswith(SERVICE_NAME), "pipe name")
    helper_src = ROOT.joinpath("engine_helper.py").read_text(encoding="utf-8")
    expect("FILE_FLAG_FIRST_PIPE_INSTANCE" in helper_src, "first pipe instance")
    expect("CreateNamedPipe" in helper_src, "named pipe")
    expect('schtasks", "/Run"' not in helper_src and '"/Run", "/TN"' not in helper_src, "no schtasks run")
    expect("multiprocessing" not in helper_src, "no multiprocessing pipe")
    app_src = ROOT.joinpath("app.py").read_text(encoding="utf-8")
    connect = _method(app_src, "connect")
    expect("ping_helper" not in connect, "connect does not block on helper")
    expect("draw_connect(\"connecting\")" in connect, "connecting state from controller")
    expect("threading.Thread" in connect, "connect work is off the UI thread")
    ensure = _method(app_src, "_ensure_helper")
    expect("try_run_existing_task" in ensure, "existing service is started")
    expect("request_install_helper" in ensure, "missing service prompts UAC")
    expect("start_engine" not in ensure, "GUI does not start sing-box")
    expect("--engine-service" in app_src, "service CLI")
    expect("def teardown_vpn_session" in helper_src, "quit teardown API")
    expect('op == "quit"' in helper_src, "helper quit op")
    pipe = _method(helper_src, "_serve_pipe_conn")
    expect("helper_logger().exception" in pipe, "pipe errors logged")
    expect("apply_status_poll" in app_src, "status poll uses connection state")
    print("engine helper tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
