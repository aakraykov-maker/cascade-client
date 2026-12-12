"""Elevated engine helper. One UAC to install; later connects use this process."""

from __future__ import annotations

import ctypes
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from client_log import helper_logger
from connection import combine_rates, judge_health, rate_from_totals
from engine import (
    READY_DEADLINE_SEC,
    TUN_INTERFACE_NAME,
    EngineSupervisor,
    ReadinessReason,
    attach_clash_api,
    check_config,
    clash_version_ok,
    drop_leftover_tun,
    may_steal_default_route,
    read_clash_stats,
    reserve_loopback_port,
    stop_engine_images,
    tun_adapter_present,
    wait_until_ready,
)
from redact import redact_text

HELPER_HOST = "127.0.0.1"
HELPER_PORT = 41791
AUTH_TOKEN = "DarkMCascadeEngine"
TASK_NAME = "DarkMCascadeEngine"
READY_WAIT_SEC = 25.0
MAX_MESSAGE_BYTES = 1_000_000
PROBE_FAIL_TIMEOUT_SEC = 2.0
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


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


def _allow_helper_task_on_battery() -> None:
    """Vista defaults queue the task on battery; the helper must still start."""
    name = TASK_NAME.replace("'", "''")
    script = (
        f"$t = Get-ScheduledTask -TaskName '{name}'; "
        "$t.Settings.DisallowStartIfOnBatteries = $false; "
        "$t.Settings.StopIfGoingOnBatteries = $false; "
        "Set-ScheduledTask -InputObject $t"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        check=False,
        creationflags=flags,
    )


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
    _allow_helper_task_on_battery()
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
        with socket.create_connection((host, port), timeout=PROBE_FAIL_TIMEOUT_SEC):
            return True
    except OSError:
        return False


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return int(kernel32.GetLastError()) == _ERROR_ACCESS_DENIED
    try:
        code = ctypes.c_ulong(0)
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) == 0:
            return True
        return int(code.value) == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _watch_gui(session: EngineSession) -> None:
    with session._lock:
        pid = session.watch_pid
    if pid is None or _pid_alive(pid):
        return
    threading.Thread(
        target=_reap_dead_gui, args=(session, pid), daemon=True
    ).start()


@dataclass(frozen=True)
class HelperStart:
    state: str
    reason: str
    detail: str = ""


def _detail(supervisor: EngineSupervisor | None) -> str:
    if supervisor is None:
        return ""
    return redact_text(supervisor.failure_detail())[:180]


def _reap_dead_gui(session: EngineSession, pid: int) -> None:
    with session._lock:
        if session.watch_pid != pid:
            return
        if _pid_alive(pid):
            return
        session.watch_pid = None
    session.request_exit()


class EngineSession:
    def __init__(self) -> None:
        self.supervisor: EngineSupervisor | None = None
        self.watch_pid: int | None = None
        self.exit_serve = False
        self.listen_sock: socket.socket | None = None
        self._lock = threading.Lock()
        self.stat_down = -1
        self.stat_up = -1
        self.stat_at = 0.0

    def request_exit(self) -> None:
        with self._lock:
            self.exit_serve = True
            sock = self.listen_sock
            self.listen_sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        self.stop()

    def start(self, config_path: Path) -> HelperStart:
        with self._lock:
            return self._start_locked(config_path)

    def _start_locked(self, config_path: Path) -> HelperStart:
        self._stop_locked()
        host, port = _outbound_endpoint(config_path)
        path_ready = _probe_path(host, port)
        if not may_steal_default_route(path_ready=path_ready):
            return HelperStart("unreachable", "unreachable")
        _enable_default_route(config_path)
        sup = EngineSupervisor()
        self.supervisor = sup
        api_port = reserve_loopback_port()
        secret = secrets.token_urlsafe(32)
        attach_clash_api(config_path, port=api_port, secret=secret)
        check_config(config_path)
        sup.start_singbox(config_path, port=api_port, secret=secret)
        ready = wait_until_ready(sup, timeout=READY_DEADLINE_SEC)
        if ready.ok:
            return HelperStart("ready", ReadinessReason.READY.value)
        reason = ready.reason.value
        self._stop_locked()
        return HelperStart("dead", reason, _detail(sup))

    def wait_ready(self) -> HelperStart:
        with self._lock:
            sup = self.supervisor
            if sup is None or not sup.alive():
                return HelperStart("dead", ReadinessReason.PROCESS_EXITED.value, _detail(sup))
        try:
            ready = wait_until_ready(sup, timeout=READY_DEADLINE_SEC)
        except Exception:
            helper_logger().exception("helper wait ready")
            raise
        if ready.ok and sup.alive():
            return HelperStart("ready", ReadinessReason.READY.value)
        if not sup.alive():
            return HelperStart("dead", ReadinessReason.PROCESS_EXITED.value, _detail(sup))
        return HelperStart("dead", ready.reason.value, _detail(sup))

    def recover(self) -> None:
        """Tear down a session whose GUI is gone, or leftover TUN with no engine."""
        with self._lock:
            pid = self.watch_pid
            if pid is not None and _pid_alive(pid):
                if self.supervisor is None or not self.supervisor.alive():
                    self._stop_locked()
                return
            self.watch_pid = None
            self._stop_locked()

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        sup = self.supervisor
        self.supervisor = None
        self.stat_down = -1
        self.stat_up = -1
        self.stat_at = 0.0
        if sup is not None:
            sup.stop()
        drop_leftover_tun(apply=True)


def _start_reply(started: HelperStart) -> dict:
    if started.state == "ready":
        return {"ok": True, "state": "ready", "reason": started.reason}
    if started.state == "unreachable":
        return {
            "ok": False,
            "state": "unreachable",
            "reason": "unreachable",
            "error": "outbound path is not ready",
        }
    detail = started.detail.strip()
    return {
        "ok": False,
        "state": "dead",
        "reason": started.reason,
        "detail": detail,
        "error": detail or started.reason,
    }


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
    if op == "watch":
        try:
            pid = int(message.get("pid"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "bad pid"}
        if pid <= 0:
            return {"ok": False, "error": "bad pid"}
        with session._lock:
            session.watch_pid = pid
        return {"ok": True}
    if op == "start":
        path = Path(str(message.get("config") or ""))
        if not path.is_file():
            return {"ok": False, "error": "config missing"}
        try:
            started = session.start(path)
        except Exception as exc:
            helper_logger().exception("helper start op")
            session.stop()
            return {"ok": False, "state": "dead", "reason": "config", "error": str(exc)[:300]}
        return _start_reply(started)
    if op == "wait":
        try:
            started = session.wait_ready()
        except Exception as exc:
            helper_logger().exception("helper wait op")
            return {"ok": False, "state": "dead", "reason": "config", "error": str(exc)[:300]}
        return _start_reply(started)
    if op == "stop":
        session.stop()
        return {"ok": True}
    if op == "quit":
        session.request_exit()
        return {"ok": True}
    if op == "recover":
        session.recover()
        return {"ok": True}
    if op == "status":
        with session._lock:
            sup = session.supervisor
        running = sup is not None and sup.alive()
        return {"ok": True, "running": running}
    if op == "stats":
        return _stats_reply(session)
    if op == "health":
        return _health_reply(session)
    return {"ok": False, "error": "unknown op"}


def _session_api(session: EngineSession) -> tuple[bool, int, str]:
    with session._lock:
        sup = session.supervisor
        if sup is None:
            return False, 0, ""
        alive = sup.alive()
        return alive, int(sup.api_port), str(sup.api_secret)


def _stats_reply(session: EngineSession) -> dict:
    """Numbers only. The bearer is not copied into the reply or the log."""
    alive, port, secret = _session_api(session)
    zeros = {
        "ok": True,
        "running": False,
        "hiccup": False,
        "up_bps": 0,
        "down_bps": 0,
        "upload_total": 0,
        "download_total": 0,
    }
    if not alive:
        return zeros
    try:
        stats = read_clash_stats(port, secret)
    except OSError:
        helper_logger().warning("clash stats unavailable")
        return {
            "ok": True,
            "running": True,
            "hiccup": True,
            "speed_known": False,
            "up_bps": 0,
            "down_bps": 0,
            "upload_total": 0,
            "download_total": 0,
        }
    upload_total = int(stats["upload_total"])
    download_total = int(stats["download_total"])
    stream = None
    if stats["speed_known"]:
        stream = (int(stats["up_bps"]), int(stats["down_bps"]))
    now = time.monotonic()
    with session._lock:
        delta = None
        if session.stat_at > 0 and session.stat_down >= 0:
            delta = rate_from_totals(
                previous_down=session.stat_down,
                previous_up=session.stat_up,
                down=download_total,
                up=upload_total,
                elapsed=now - session.stat_at,
            )
        up_bps, down_bps, speed_known = combine_rates(stream=stream, delta=delta)
        session.stat_down = download_total
        session.stat_up = upload_total
        session.stat_at = now
    return {
        "ok": True,
        "running": True,
        "hiccup": False,
        "speed_known": speed_known,
        "up_bps": up_bps,
        "down_bps": down_bps,
        "upload_total": upload_total,
        "download_total": download_total,
    }


def _health_reply(session: EngineSession) -> dict:
    alive, port, secret = _session_api(session)
    if not alive:
        verdict = judge_health(engine_alive=False, api_ok=False, adapter_present=False)
    else:
        api_ok = clash_version_ok(port, secret)
        adapter = tun_adapter_present(TUN_INTERFACE_NAME)
        verdict = judge_health(engine_alive=True, api_ok=api_ok, adapter_present=adapter)
    return {"ok": True, "healthy": verdict.healthy, "reason": verdict.reason}


def _serve_conn(session: EngineSession, conn: socket.socket) -> None:
    try:
        conn.settimeout(120.0)
        message = _recv_json(conn)
        _send_json(conn, handle_message(session, message))
    except (OSError, ValueError, json.JSONDecodeError):
        helper_logger().exception("helper connection")
    finally:
        conn.close()
        _watch_gui(session)


def serve() -> int:
    helper_logger().info("helper listen")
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
    session.listen_sock = sock
    stop_engine_images()
    drop_leftover_tun(apply=True)
    try:
        while True:
            with session._lock:
                if session.exit_serve:
                    break
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                _watch_gui(session)
                continue
            except OSError:
                with session._lock:
                    if session.exit_serve:
                        break
                raise
            if addr[0] != "127.0.0.1":
                conn.close()
                _watch_gui(session)
                continue
            threading.Thread(
                target=_serve_conn, args=(session, conn), daemon=True
            ).start()
    finally:
        session.stop()
        sock.close()
    return 0


def teardown_vpn_session(*, timeout: float = 20.0) -> dict:
    """Stop the engine through the helper and drop leftover TUN routes."""
    return helper_call({"op": "stop"}, timeout=timeout, retry=False)


def _helper_pids() -> list[int]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    script = (
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.CommandLine -and $_.CommandLine -match '--engine-helper' } | "
        "ForEach-Object { $_.ProcessId }"
    )
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        creationflags=flags,
    )
    pids: list[int] = []
    for line in (completed.stdout or "").splitlines():
        text = line.strip()
        if text.isdigit():
            pids.append(int(text))
    return pids


def _terminate_pid(pid: int) -> None:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x0001, False, int(pid))
    if not handle:
        return
    try:
        kernel32.TerminateProcess(handle, 1)
    finally:
        kernel32.CloseHandle(handle)


def stop_helper_process(*, timeout: float = 12.0) -> dict:
    """Stop the tunnel, then exit the helper process so install files are not held."""
    reply = helper_call({"op": "quit"}, timeout=timeout, retry=False)
    if not reply.get("ok"):
        helper_call({"op": "stop"}, timeout=min(8.0, timeout), retry=False)
    end_helper_task()
    me = os.getpid()
    for pid in _helper_pids():
        if pid != me:
            _terminate_pid(pid)
    wait_for_helper_gone(min(3.0, timeout))
    return reply


def wait_for_helper_gone(timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not ping_helper():
            return True
        time.sleep(0.2)
    return not ping_helper()


def recover_stale_path(*, timeout: float = 8.0) -> dict:
    """Drop leftover routes/adapter if no engine is running (crash leftovers)."""
    return helper_call({"op": "recover"}, timeout=timeout, retry=False)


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
    if helper_task_exists():
        return
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        params = "--install-helper"
    else:
        exe = sys.executable
        script = str(Path(__file__).resolve().parent / "app.py")
        params = f'"{script}" --install-helper'
    ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
