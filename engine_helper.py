"""Elevated engine helper. One UAC to install; later connects use this process."""

from __future__ import annotations

import ctypes
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

from engine import (
    drop_leftover_tun,
    may_steal_default_route,
    start_engine_when_ready,
    stop_engine,
)

HELPER_HOST = "127.0.0.1"
HELPER_PORT = 41791
AUTH_TOKEN = "DarkMCascadeEngine"
TASK_NAME = "DarkMCascadeEngine"
READY_WAIT_SEC = 25.0
MAX_MESSAGE_BYTES = 1_000_000


def helper_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).resolve()), "--engine-helper"]
    script = str((Path(__file__).resolve().parent / "app.py"))
    return [sys.executable, script, "--engine-helper"]


def _task_create_args() -> list[str]:
    cmd = helper_command()
    quoted = " ".join(f'"{part}"' for part in cmd)
    return [
        "schtasks",
        "/Create",
        "/TN",
        TASK_NAME,
        "/TR",
        quoted,
        "/SC",
        "ONLOGON",
        "/RU",
        "SYSTEM",
        "/F",
    ]


def _schtasks(args: list[str]) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        ["schtasks", *args],
        capture_output=True,
        check=False,
        creationflags=flags,
    )


def end_helper_task() -> None:
    _schtasks(["/End", "/TN", TASK_NAME])


def _send_json(sock: socket.socket, payload: dict) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    sock.sendall(raw)


def _recv_json(sock: socket.socket) -> dict:
    buf = b""
    while b"\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise OSError("helper closed")
        buf += chunk
        if len(buf) > MAX_MESSAGE_BYTES:
            raise OSError("helper message too large")
    line = buf.split(b"\n", 1)[0]
    data = json.loads(line.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("helper reply is not an object")
    return data


def _call_once(payload: dict, timeout: float) -> dict:
    sock = socket.create_connection((HELPER_HOST, HELPER_PORT), timeout=timeout)
    try:
        sock.settimeout(timeout)
        body = dict(payload)
        body["auth"] = AUTH_TOKEN
        _send_json(sock, body)
        return _recv_json(sock)
    finally:
        sock.close()


def ping_helper(timeout: float = 1.0) -> bool:
    try:
        reply = _call_once({"op": "ping"}, timeout=timeout)
    except OSError:
        return False
    return isinstance(reply, dict) and bool(reply.get("ok"))


def wait_for_helper(timeout: float = READY_WAIT_SEC) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if ping_helper():
            return True
        time.sleep(0.25)
    return False


def helper_task_exists() -> bool:
    return _schtasks(["/Query", "/TN", TASK_NAME]).returncode == 0


def try_run_existing_task() -> bool:
    if not helper_task_exists():
        return False
    end_helper_task()
    completed = _schtasks(["/Run", "/TN", TASK_NAME])
    if completed.returncode != 0:
        return False
    return wait_for_helper(12.0)


def install_helper_elevated() -> int:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    created = subprocess.run(
        _task_create_args(),
        capture_output=True,
        check=False,
        creationflags=flags,
    )
    if created.returncode != 0:
        err = (created.stderr or created.stdout or b"").decode("utf-8", errors="replace")
        print(err[:400], file=sys.stderr)
        return 1
    _schtasks(["/Run", "/TN", TASK_NAME])
    if wait_for_helper(12.0):
        return 0
    detached = getattr(subprocess, "DETACHED_PROCESS", 0)
    new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        helper_command(),
        close_fds=True,
        creationflags=flags | detached | new_group,
    )
    return 0 if wait_for_helper(12.0) else 1


def _outbound_endpoint(config_path: Path) -> tuple[str, int]:
    data = json.loads(config_path.read_text(encoding="utf-8"))
    outbounds = data.get("outbounds")
    if not isinstance(outbounds, list):
        raise RuntimeError("config has no outbounds")
    for item in outbounds:
        if isinstance(item, dict) and str(item.get("tag") or "") == "proxy":
            host = str(item.get("server") or "")
            port = int(item.get("server_port") or 0)
            if host and port:
                return host, port
    raise RuntimeError("config has no proxy outbound")


def _enable_default_route(config_path: Path) -> None:
    data = json.loads(config_path.read_text(encoding="utf-8"))
    inbounds = data.get("inbounds")
    if not isinstance(inbounds, list):
        raise RuntimeError("config has no inbounds")
    for item in inbounds:
        if isinstance(item, dict) and str(item.get("type") or "") == "tun":
            item["auto_route"] = True
            item["strict_route"] = False
    config_path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _probe_path(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=8.0):
            return True
    except OSError:
        return False


class EngineSession:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None

    def start(self, config_path: Path) -> None:
        self.stop()
        host, port = _outbound_endpoint(config_path)
        path_ready = _probe_path(host, port)
        if not may_steal_default_route(path_ready=path_ready):
            raise RuntimeError("outbound path is not ready")
        _enable_default_route(config_path)
        self.proc = start_engine_when_ready(
            config_path, path_ready=True, apply_cleanup=True
        )

    def stop(self) -> None:
        stop_engine(self.proc)
        self.proc = None
        drop_leftover_tun(apply=True)


def _authorized(message: dict) -> bool:
    return str(message.get("auth") or "") == AUTH_TOKEN


def handle_message(session: EngineSession, message: object) -> dict:
    if not isinstance(message, dict):
        return {"ok": False, "error": "bad message"}
    if not _authorized(message):
        return {"ok": False, "error": "denied"}
    op = str(message.get("op") or "")
    if op == "ping":
        return {"ok": True}
    if op == "start":
        path = Path(str(message.get("config") or ""))
        if not path.is_file():
            return {"ok": False, "error": "config missing"}
        try:
            session.start(path)
        except Exception as exc:
            session.stop()
            return {"ok": False, "error": str(exc)[:300]}
        return {"ok": True}
    if op == "stop":
        session.stop()
        return {"ok": True}
    if op == "status":
        running = session.proc is not None and session.proc.poll() is None
        return {"ok": True, "running": running}
    return {"ok": False, "error": "unknown op"}


def serve() -> int:
    session = EngineSession()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((HELPER_HOST, HELPER_PORT))
    except OSError:
        sock.close()
        return 0 if ping_helper() else 1
    sock.listen(8)
    sock.settimeout(1.0)
    try:
        while True:
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                continue
            if addr[0] != "127.0.0.1":
                conn.close()
                continue
            try:
                conn.settimeout(120.0)
                message = _recv_json(conn)
                _send_json(conn, handle_message(session, message))
            except (OSError, ValueError, json.JSONDecodeError):
                pass
            finally:
                conn.close()
    finally:
        session.stop()
        sock.close()
    return 0


def helper_call(payload: dict, timeout: float = 60.0, *, retry: bool = True) -> dict:
    deadline = time.time() + timeout
    last_err = "helper missing"
    while time.time() < deadline:
        remaining = max(0.5, deadline - time.time())
        try:
            reply = _call_once(payload, timeout=remaining)
        except OSError as exc:
            last_err = str(exc)
            if not retry:
                return {"ok": False, "error": last_err}
            time.sleep(0.2)
            continue
        if isinstance(reply, dict):
            return reply
        return {"ok": False, "error": "bad helper reply"}
    return {"ok": False, "error": last_err}


def request_install_helper() -> None:
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        params = "--install-helper"
    else:
        exe = sys.executable
        script = str(Path(__file__).resolve().parent / "app.py")
        params = f'"{script}" --install-helper'
    ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
