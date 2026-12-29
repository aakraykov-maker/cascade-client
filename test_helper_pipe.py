"""Named pipe IPC and old-helper replacement. No TUN and no live helper."""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import engine_helper as eh
import helper_pipe


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _serve_test_helper(server: helper_pipe.PipeServer, session: eh.EngineSession, done: threading.Event) -> None:
    while not done.is_set():
        conn = server.accept(0.1)
        if conn is not None:
            threading.Thread(target=eh._serve_conn, args=(session, conn), daemon=True).start()
    server.close()


def _assert_pipe() -> None:
    sid = helper_pipe.current_user_sid()
    sddl = helper_pipe.pipe_sddl(sid)
    expect(sid in sddl and "WD" not in sddl and "AN" not in sddl, "pipe is limited to this user")
    server = helper_pipe.PipeServer(eh.helper_pipe_name(), eh.MAX_MESSAGE_BYTES)
    session = eh.EngineSession()
    done = threading.Event()
    worker = threading.Thread(target=_serve_test_helper, args=(server, session, done), daemon=True)
    worker.start()
    try:
        expect(eh.helper_is_current(), "ping over the pipe")
        eh._channel.close()
        with patch.object(eh, "owned_by_admin", return_value=True), patch.object(eh, "_process_image_path", return_value=""):
            expect(eh.helper_is_current(), "elevated helper pipe is trusted without its image path")
        eh._channel.close()
        with patch.object(eh, "owned_by_admin", return_value=False), patch.object(eh, "_process_image_path", return_value=""):
            expect(not eh.helper_is_current(), "unknown pipe owner is refused")
        expect(eh.helper_is_current(), "ping again")
        channel = eh._channel
        status = eh.helper_call({"op": "status"}, timeout=2.0, retry=False)
        expect(status.get("ok") is True and status.get("running") is False, "status over the pipe")
        expect(eh._channel is channel, "requests share one pipe")
        denied = eh._call_once({"op": "status"}, 2.0, "wrong")
        expect(denied.get("error") == "denied", "authorization still applies")

        events: list[dict] = []
        got = threading.Event()

        def listen(event: dict) -> None:
            events.append(event)
            got.set()

        expect(eh.subscribe_helper(listen), "subscribe")
        expect(got.wait(3.0), "helper pushes state")
        expect(events[0]["status"]["running"] is False and "health" in events[0], "event carries state")
        expect(eh._channel is channel, "events use the same pipe")
    finally:
        eh._event_listener = None
        if eh._channel is not None:
            eh._channel.close()
        done.set()
        worker.join(2.0)
    expect(not helper_pipe.pipe_exists(eh.helper_pipe_name()), "pipe is gone after shutdown")
    expect(not eh.helper_is_current(0.3), "missing helper is not current")


def _assert_legacy_replaced(version: str) -> None:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    addr = listener.getsockname()
    ops: list[str] = []

    def old_helper() -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            with conn:
                data = conn.recv(4096)
                if not data:
                    continue
                op = json.loads(data).get("op")
                ops.append(op)
                reply = {"ok": True, "proto": 4, "version": version}
                conn.sendall(json.dumps(reply).encode() + b"\n")
                if op == "quit":
                    listener.close()
                    return

    threading.Thread(target=old_helper, daemon=True).start()
    with (
        patch.object(eh, "LEGACY_HELPER_ADDR", addr),
        patch.object(eh, "end_helper_task") as end,
    ):
        expect(not eh.helper_is_current(), "old helper is not current")
        expect(eh.warm_existing_helper() is False, "warmup leaves the old helper alone")
        expect(eh.retire_other_helper() is False, "old helper is retired")
        expect(ops == ["quit"], "old helper was asked to quit")
        expect(end.called, "old helper task ended")
        expect(not eh.helper_port_open(), "old helper is gone")


def main() -> int:
    with TemporaryDirectory(prefix="cascade-pipe-") as raw:
        root = Path(raw)
        (root / "helper.secret").write_text("pipe-test-secret\n", encoding="utf-8")
        eh.set_helper_root(root)
        eh._pipe_path = helper_pipe.pipe_name() + f"-test-{os.getpid()}"
        try:
            with patch.object(eh, "LEGACY_HELPER_ADDR", ("127.0.0.1", 9)), patch.object(eh, "EVENT_INTERVAL_SEC", 0.1):
                _assert_pipe()
            for version in ("0.1.5release", "0.1.5releasetest.3"):
                _assert_legacy_replaced(version)
        finally:
            eh.set_helper_root(None)
            eh._pipe_path = None
    print("helper pipe tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
