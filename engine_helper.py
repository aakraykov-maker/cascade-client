"""Elevated engine helper. One UAC to install; later connects use this process."""

from __future__ import annotations

import ctypes
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pywintypes
import win32file
import win32pipe
import win32security
import win32service
import win32serviceutil

import engine
import helper_protocol
from engine import (
    VlessProfile,
    check_config,
    drop_leftover_tun,
    engine_fail_text,
    may_steal_default_route,
    start_engine,
    stop_engine,
    stop_engine_images,
    write_runtime_config,
)
from engine_supervisor import EngineSupervisor, tun_alias_exists
from client_log import helper_logger
import winutil
from helper_protocol import (
    AUTH_TOKEN,
    HELPER_PROTO,
    LEGACY_AUTH_TOKEN,
    PIPE_NAME,
    TASK_NAME,
    ensure_run_dir,
    helper_auth_token,
    helper_run_config_path,
    image_is_cascade,
    parse_start_fields,
    process_image_path,
    proto_is_current,
    read_helper_secret,
    service_install_dir,
)

HELPER_HOST = "127.0.0.1"
HELPER_PORT = 41791
READY_WAIT_SEC = 25.0
MAX_MESSAGE_BYTES = 1_000_000
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_PIPE_READMODE_MESSAGE = 2
PROBE_FAIL_TIMEOUT_SEC = 2.0
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def helper_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).resolve()), "--engine-service"]
    script = str((Path(__file__).resolve().parent / "app.py"))
    return [sys.executable, script, "--engine-service"]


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


def _close_handle(handle: int) -> None:
    if handle and handle != _INVALID_HANDLE:
        ctypes.windll.kernel32.CloseHandle(handle)


def _pipe_read_json(handle: int) -> dict:
    kernel32 = ctypes.windll.kernel32
    buf = b""
    chunk = ctypes.create_string_buffer(4096)
    read = ctypes.c_ulong(0)
    while b"\n" not in buf:
        ok = kernel32.ReadFile(handle, chunk, 4096, ctypes.byref(read), None)
        if not ok or read.value == 0:
            raise OSError("helper closed")
        buf += chunk.raw[: read.value]
        if len(buf) > MAX_MESSAGE_BYTES:
            raise OSError("helper message too large")
    line = buf.split(b"\n", 1)[0]
    data = json.loads(line.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("helper reply is not an object")
    return data


def _pipe_write(handle: int, payload: dict) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
    written = ctypes.c_ulong(0)
    ok = ctypes.windll.kernel32.WriteFile(handle, raw, len(raw), ctypes.byref(written), None)
    if not ok or int(written.value) != len(raw):
        raise OSError("helper write failed")


def _call_once(payload: dict, timeout: float, *, auth: str | None = None) -> dict:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateFileW(
        PIPE_NAME,
        _GENERIC_READ | _GENERIC_WRITE,
        0,
        None,
        _OPEN_EXISTING,
        0,
        None,
    )
    if handle == _INVALID_HANDLE or not handle:
        raise OSError("helper missing")
    try:
        mode = ctypes.c_ulong(_PIPE_READMODE_MESSAGE)
        kernel32.SetNamedPipeHandleState(handle, ctypes.byref(mode), None, None)
        body = dict(payload)
        body["auth"] = auth if auth is not None else helper_auth_token()
        _pipe_write(handle, body)
        return _pipe_read_json(handle)
    finally:
        _close_handle(handle)


def _quit_legacy_tcp(*, timeout: float = 3.0) -> None:
    payload = json.dumps(
        {"op": "quit", "auth": LEGACY_AUTH_TOKEN}, ensure_ascii=False
    ).encode("utf-8") + b"\n"
    try:
        sock = socket.create_connection((HELPER_HOST, HELPER_PORT), timeout=timeout)
    except OSError:
        return
    try:
        sock.settimeout(timeout)
        sock.sendall(payload)
        sock.recv(4096)
    except OSError:
        return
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


def leftover_task_exists() -> bool:
    return _schtasks(["/Query", "/TN", TASK_NAME]).returncode == 0


def helper_service_exists() -> bool:
    scm = None
    handle = None
    try:
        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        handle = win32service.OpenService(
            scm, helper_protocol.SERVICE_NAME, win32service.SERVICE_QUERY_STATUS
        )
        return True
    except pywintypes.error:
        return False
    finally:
        if handle:
            win32service.CloseServiceHandle(handle)
        if scm:
            win32service.CloseServiceHandle(scm)


def helper_task_exists() -> bool:
    return helper_service_exists()


def try_run_existing_task() -> bool:
    if ping_helper():
        return True
    if not helper_service_exists():
        return False
    try:
        win32serviceutil.StartService(helper_protocol.SERVICE_NAME)
    except pywintypes.error:
        helper_logger().exception("start existing service")
        return False
    return wait_for_helper(12.0)


def _copy_service_payload(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if getattr(sys, "frozen", False):
        src_root = Path(sys.executable).resolve().parent
        exe = src_root / "Cascade.exe"
        if exe.is_file():
            shutil.copy2(exe, dest / "Cascade.exe")
        for rel in (Path("bin") / "sing-box.exe", Path("_internal") / "bin" / "sing-box.exe"):
            candidate = src_root / rel
            if candidate.is_file():
                (dest / "bin").mkdir(parents=True, exist_ok=True)
                shutil.copy2(candidate, dest / "bin" / "sing-box.exe")
                break


def install_helper_elevated() -> int:
    helper_protocol.helper_data_dir().mkdir(parents=True, exist_ok=True)
    sid = helper_protocol._process_user_sid()
    helper_protocol.save_installing_user_sid(sid)
    helper_protocol.ensure_helper_secret()
    dest = service_install_dir()
    _copy_service_payload(dest)
    _quit_legacy_tcp()
    if leftover_task_exists():
        _schtasks(["/Delete", "/TN", TASK_NAME, "/F"])
    exe = dest / "Cascade.exe"
    if exe.is_file():
        bin_path = f'"{exe}" --engine-service'
    else:
        parts = helper_command()
        bin_path = " ".join(f'"{p}"' for p in parts)
    scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CREATE_SERVICE)
    try:
        try:
            handle = win32service.CreateService(
                scm,
                helper_protocol.SERVICE_NAME,
                helper_protocol.SERVICE_DISPLAY,
                win32service.SERVICE_ALL_ACCESS,
                win32service.SERVICE_WIN32_OWN_PROCESS,
                win32service.SERVICE_AUTO_START,
                win32service.SERVICE_ERROR_NORMAL,
                bin_path,
                None,
                0,
                None,
                None,
                None,
            )
            win32service.CloseServiceHandle(handle)
        except pywintypes.error:
            helper_logger().exception("create service")
    finally:
        win32service.CloseServiceHandle(scm)
    try:
        win32serviceutil.StartService(helper_protocol.SERVICE_NAME)
    except pywintypes.error:
        helper_logger().exception("start service")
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
        self.proc: subprocess.Popen | None = None
        self.watch_pid: int | None = None
        self.exit_serve = False
        self.listen_sock: socket.socket | None = None
        self.allowed_gui: Path | None = None
        self.supervisor = EngineSupervisor()
        self.clash_port: int | None = None
        self.clash_secret = ""
        self.server_host = ""
        self.connected_since = 0.0
        self._lock = threading.Lock()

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

    def start(self, config_path: Path) -> str:
        with self._lock:
            return self._start_locked(config_path)

    def _start_locked(self, config_path: Path) -> str:
        self._stop_locked()
        host, port = _outbound_endpoint(config_path)
        path_ready = _probe_path(host, port)
        if not may_steal_default_route(path_ready=path_ready):
            return "unreachable"
        _enable_default_route(config_path)
        try:
            proc = start_engine(config_path)
            self.supervisor.attach(proc)
            self.proc = proc
            engine.started_engine_proc = proc
        except Exception:
            self.proc = None
            raise
        status = wait_clash_ready(self)
        if status == "ready":
            return "ready"
        if status == "timeout":
            self._stop_locked()
            return "timeout"
        self._stop_locked()
        return "engine_exited"

    def wait_ready(self) -> str:
        with self._lock:
            return wait_clash_ready(self)

    def recover(self) -> None:
        """Tear down a session whose GUI is gone, or leftover TUN with no engine."""
        with self._lock:
            pid = self.watch_pid
            if pid is not None and _pid_alive(pid):
                if self.proc is None or self.proc.poll() is not None:
                    self._stop_locked()
                return
            self.watch_pid = None
            self._stop_locked()

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        proc = self.proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        stop_engine(self.proc)
        self.supervisor.close_job()
        self.proc = None
        if tun_alias_exists():
            drop_leftover_tun(apply=True)


def _authorized(message: dict, op: str) -> bool:
    auth = str(message.get("auth") or "")
    secret = helper_protocol.read_helper_secret()
    if op in {"quit", "stop"}:
        return auth == secret or auth == LEGACY_AUTH_TOKEN
    return bool(secret) and auth == secret


def _watch_pid_allowed(session: EngineSession, pid: int) -> bool:
    image = helper_protocol.process_image_path(pid)
    return helper_protocol.image_is_cascade(image)


READY_DEADLINE_SEC = 8.0


def _wait_slice(handle: int, ms: int) -> int:
    return int(ctypes.windll.kernel32.WaitForSingleObject(int(handle), int(ms)))


def _clash_version_ok(session: EngineSession) -> bool:
    port = session.clash_port
    secret = session.clash_secret
    if not port or not secret:
        return False
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/version",
        headers={"Authorization": f"Bearer {secret}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=0.4) as resp:
            return int(getattr(resp, "status", 200) or 200) == 200
    except (OSError, urllib.error.URLError, ValueError):
        return False


def wait_clash_ready(session: EngineSession, *, deadline_sec: float = READY_DEADLINE_SEC) -> str:
    deadline = time.monotonic() + deadline_sec
    while time.monotonic() < deadline:
        proc = session.proc
        if proc is None or proc.poll() is not None:
            return "engine_exited"
        if _clash_version_ok(session) and tun_alias_exists():
            session.connected_since = time.time()
            return "ready"
        handle = getattr(proc, "_handle", None)
        remain_ms = int(max(1.0, (deadline - time.monotonic()) * 1000))
        slice_ms = min(200, remain_ms)
        if handle:
            _wait_slice(int(handle), slice_ms)
        else:
            return "timeout"
    proc = session.proc
    if proc is None or proc.poll() is not None:
        return "engine_exited"
    return "timeout"


def _clash_get_json(session: EngineSession, path: str) -> dict | None:
    port = session.clash_port
    secret = session.clash_secret
    if not port or not secret:
        return None
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        headers={"Authorization": f"Bearer {secret}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=0.8) as resp:
            if path == "/traffic":
                line = resp.readline()
                return json.loads(line.decode("utf-8"))
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None


def _clash_stats(session: EngineSession) -> dict:
    traffic = _clash_get_json(session, "/traffic") or {}
    conns = _clash_get_json(session, "/connections") or {}
    return {
        "ok": True,
        "up_bps": int(traffic.get("up") or 0),
        "down_bps": int(traffic.get("down") or 0),
        "up_total": int(conns.get("uploadTotal") or 0),
        "down_total": int(conns.get("downloadTotal") or 0),
    }


def _free_loopback_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _write_start_config(session: EngineSession, fields: dict) -> Path:
    helper_protocol.ensure_run_dir()
    dest = helper_protocol.helper_run_config_path()
    profile = VlessProfile(
        host=str(fields["host"]),
        port=int(fields["port"]),
        uuid=str(fields["uuid"]),
        remark="helper",
    )
    port = _free_loopback_port()
    secret = secrets.token_urlsafe(16)
    session.clash_port = port
    session.clash_secret = secret
    session.server_host = str(fields["host"])
    write_runtime_config(
        profile,
        dest,
        list(fields["bypass"]),
        steal_default=False,
        lan_direct=bool(fields["lan_direct"]),
        clash_port=port,
        clash_secret=secret,
    )
    check_config(dest)
    return dest


def handle_message(session: EngineSession, message: object) -> dict:
    if not isinstance(message, dict):
        return {"ok": False, "error": "bad message"}
    op = str(message.get("op") or "")
    if not _authorized(message, op):
        return {"ok": False, "error": "denied"}
    if op == "ping":
        return {"ok": True, "proto": HELPER_PROTO}
    if op == "watch":
        try:
            pid = int(message.get("pid"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "bad pid"}
        if pid <= 0 or not _watch_pid_allowed(session, pid):
            return {"ok": False, "error": "bad pid"}
        with session._lock:
            session.watch_pid = pid
        return {"ok": True}
    if op == "start":
        fields, err = parse_start_fields(message)
        if err or fields is None:
            return {"ok": False, "error": err or "bad start"}
        try:
            path = _write_start_config(session, fields)
            state = session.start(path)
        except Exception as exc:
            session.stop()
            return {"ok": False, "state": "dead", "error": str(exc)[:300]}
        if state == "ready":
            session.connected_since = time.time()
            return {"ok": True, "state": "ready"}
        if state == "unreachable":
            return {
                "ok": False,
                "state": "unreachable",
                "error": "outbound path is not ready",
            }
        if state == "timeout":
            return {"ok": False, "state": "timeout", "error": "engine ready timeout"}
        if state == "engine_exited":
            event = session.supervisor.event
            code = event.code if event is not None else None
            detail = (event.detail if event is not None else "") or engine_fail_text()
            return {
                "ok": False,
                "state": "engine_exited",
                "code": code,
                "error": str(detail)[:300],
            }
        return {"ok": False, "state": "dead", "error": engine_fail_text()}
    if op == "wait":
        try:
            state = session.wait_ready()
        except Exception as exc:
            helper_logger().exception("wait failed")
            return {"ok": False, "state": "dead", "error": str(exc)[:300]}
        if state == "ready":
            session.connected_since = time.time()
            return {"ok": True, "state": "ready"}
        if state == "timeout":
            return {"ok": False, "state": "timeout", "error": "engine ready timeout"}
        if state == "engine_exited":
            return {"ok": False, "state": "engine_exited", "error": engine_fail_text()}
        return {"ok": False, "state": state or "dead", "error": engine_fail_text()}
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
        proc = session.proc
        if proc is None:
            state = "idle"
            running = False
        elif proc.poll() is None:
            state = "connected"
            running = True
        else:
            state = "engine_exited"
            running = False
        return {
            "ok": True,
            "state": state,
            "since": session.connected_since,
            "server": session.server_host,
            "running": running,
        }
    if op == "stats":
        return _clash_stats(session)
    return {"ok": False, "error": "unknown op"}


def _pipe_security_attributes():
    sa = win32security.SECURITY_ATTRIBUTES()
    sd = win32security.SECURITY_DESCRIPTOR()
    sd.Initialize()
    acl = win32security.ACL()
    system_sid = win32security.ConvertStringSidToSid(helper_protocol.SID_SYSTEM)
    user_sid = win32security.ConvertStringSidToSid(helper_protocol.installing_user_sid())
    generic_all = win32file.GENERIC_READ | win32file.GENERIC_WRITE | win32file.GENERIC_ALL
    acl.AddAccessAllowedAce(win32security.ACL_REVISION, generic_all, system_sid)
    acl.AddAccessAllowedAce(win32security.ACL_REVISION, generic_all, user_sid)
    sd.SetSecurityDescriptorDacl(1, acl, 0)
    sa.SECURITY_DESCRIPTOR = sd
    sa.bInheritHandle = 0
    return sa


def _pipe_handle():
    sa = _pipe_security_attributes()
    return win32pipe.CreateNamedPipe(
        PIPE_NAME,
        win32pipe.PIPE_ACCESS_DUPLEX | win32file.FILE_FLAG_FIRST_PIPE_INSTANCE,
        win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT,
        1,
        65536,
        65536,
        0,
        sa,
    )


def _client_image_from_pipe(handle) -> Path | None:
    kernel32 = ctypes.windll.kernel32
    pid = ctypes.c_ulong(0)
    get_pid = getattr(kernel32, "GetNamedPipeClientProcessId", None)
    if get_pid is None:
        return None
    if not get_pid(int(handle), ctypes.byref(pid)):
        return None
    return process_image_path(int(pid.value))


def _serve_pipe_conn(session: EngineSession, handle) -> None:
    try:
        image = _client_image_from_pipe(handle)
        if not image_is_cascade(image):
            return
        session.allowed_gui = image.resolve()
        raw = win32file.ReadFile(handle, MAX_MESSAGE_BYTES)[1]
        if not raw.endswith(b"\n"):
            rest = b""
            while b"\n" not in rest and len(raw) < MAX_MESSAGE_BYTES:
                rest = win32file.ReadFile(handle, 4096)[1]
                raw += rest
        line = raw.split(b"\n", 1)[0]
        message = json.loads(line.decode("utf-8"))
        reply = handle_message(session, message)
        payload = json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n"
        win32file.WriteFile(handle, payload)
    except (OSError, ValueError, json.JSONDecodeError, pywintypes.error):
        helper_logger().exception("pipe connection failed")
    finally:
        try:
            win32file.CloseHandle(handle)
        except OSError:
            helper_logger().exception("pipe close failed")
        _watch_gui(session)


def serve() -> int:
    session = EngineSession()
    stop_engine_images()
    if tun_alias_exists():
        drop_leftover_tun(apply=True)
    try:
        while True:
            with session._lock:
                if session.exit_serve:
                    break
            try:
                handle = _pipe_handle()
            except pywintypes.error:
                return 0 if ping_helper() else 1
            try:
                win32pipe.ConnectNamedPipe(handle, None)
            except pywintypes.error:
                helper_logger().exception("pipe connect failed")
                try:
                    win32file.CloseHandle(handle)
                except OSError:
                    helper_logger().exception("pipe close failed")
                _watch_gui(session)
                continue
            _serve_pipe_conn(session, handle)
    finally:
        session.stop()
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


def stop_helper_process(*, timeout: float = 12.0) -> dict:
    """Stop the tunnel, then exit the helper process so install files are not held."""
    reply = helper_call({"op": "quit"}, timeout=timeout, retry=False)
    if not reply.get("ok"):
        helper_call({"op": "stop"}, timeout=min(8.0, timeout), retry=False)
    end_helper_task()
    me = os.getpid()
    winutil.terminate_pids([pid for pid in _helper_pids() if pid != me])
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
