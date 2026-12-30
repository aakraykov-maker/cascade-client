"""Elevated engine helper. One UAC to install; later connects use this process."""

from __future__ import annotations

import ctypes
import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from bypass_rules import validate_cidr_list, validate_domain_list
from client_log import helper_logger
from dns_guard import (
    arm_ipv6_block,
    arm_port53_block,
    clear_ipv6_block,
    clear_port53_block,
    flush_resolver_cache,
)
from connection import (
    IFACE_GONE_REASON,
    dns_health_from_lines,
    judge_health,
    local_health_ok,
)
from engine import (
    LEGACY_TUN_NAMES,
    READY_DEADLINE_SEC,
    TUN_INTERFACE_NAME,
    ClashMonitor,
    EngineSupervisor,
    ReadinessReason,
    PROTOCOL_HY2,
    PROTOCOL_VLESS,
    probe_server_kind,
    VlessProfile,
    _looks_like_spki_pin,
    _looks_like_uuid,
    attach_clash_api,
    build_singbox_config,
    bypass_start_entries,
    check_config,
    drop_leftover_tun,
    may_steal_default_route,
    reserve_loopback_port,
    stop_engine_images,
    tun_adapter_present,
    wait_until_ready,
)
from helper_pipe import Pipe, PipeServer, client_pid, connect_pipe, owned_by_admin, pipe_exists, pipe_name, server_pid
from version import APP_VERSION

LEGACY_HELPER_ADDR = ("127.0.0.1", 41791)
HELPER_PROTO = 6
EVENT_INTERVAL_SEC = 1.0
AUTH_TOKEN = "DarkMCascadeEngine"
TASK_NAME = "DarkMCascadeEngine"
READY_WAIT_SEC = 25.0
SLOW_HELPER_WAIT_SEC = 10.0
MAX_MESSAGE_BYTES = 1_000_000
PROBE_FAIL_TIMEOUT_SEC = 2.0
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SID_SYSTEM = "*S-1-5-18:(F)"
_SID_ADMINS = "*S-1-5-32-544:(F)"
_NAME_SAM_COMPATIBLE = 2
_WTS_USER_NAME = 5
_WTS_DOMAIN_NAME = 7
ERR_FIELDS = "Параметры подключения отклонены."
ERR_PATH = "Файл конфигурации не принимается."
ERR_ACL = "Не удалось защитить файл подключения."
_PATH_KEYS = {"config", "path", "config_path", "file", "dest", "config_file"}
_START_KEYS = {
    "op",
    "auth",
    "host",
    "port",
    "uuid",
    "protocol",
    "password",
    "insecure",
    "spkiPin",
    "obfs",
    "obfs_password",
    "bypass",
    "lan_direct",
    "security",
    "sni",
    "fp",
    "pbk",
    "sid",
    "flow",
    "type",
    "bypass_domains",
    "bypass_cidrs",
}
_PLAIN_SECURITY = {"", "none", "0"}
_HY2_SECURITY = {"", "none", "0", "tls"}
_OPTIONAL_LIMITS = {
    "security": 32,
    "type": 32,
    "sni": 253,
    "fp": 64,
    "pbk": 128,
    "sid": 128,
    "flow": 64,
    "protocol": 32,
    "password": 256,
    "spkiPin": 64,
    "obfs": 32,
    "obfs_password": 256,
}
_HOST_RE = re.compile(
    r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
)
_helper_root_override: Path | None = None
_OWN_TUN_ALIASES = frozenset(name.casefold() for name in (TUN_INTERFACE_NAME, *LEGACY_TUN_NAMES))
_AF_INET = 2
_GAA_SKIP_ANYCAST = 0x0002
_GAA_SKIP_MULTICAST = 0x0004
_GAA_SKIP_DNS = 0x0008
_IF_OPER_UP = 1
_ERROR_BUFFER_OVERFLOW = 111
_iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
_iphlpapi.GetAdaptersAddresses.argtypes = [
    wintypes.ULONG,
    wintypes.ULONG,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.ULONG),
]
_iphlpapi.GetAdaptersAddresses.restype = wintypes.ULONG
_iphlpapi.GetIpForwardTable2.argtypes = [wintypes.USHORT, ctypes.POINTER(ctypes.c_void_p)]
_iphlpapi.GetIpForwardTable2.restype = wintypes.ULONG
_iphlpapi.FreeMibTable.argtypes = [ctypes.c_void_p]
_iphlpapi.FreeMibTable.restype = None


def helper_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).resolve()), "--engine-helper"]
    script = str((Path(__file__).resolve().parent / "cascade_entry.py"))
    return [sys.executable, script, "--engine-helper"]


def set_helper_root(path: Path | None) -> None:
    """Tests point the secret and run dir at a temp folder. Production uses ProgramData."""
    global _helper_root_override
    _helper_root_override = path


def helper_data_root() -> Path:
    if _helper_root_override is not None:
        return _helper_root_override
    base = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    return Path(base) / "DarkMCascade"


def secret_path() -> Path:
    return helper_data_root() / "helper.secret"


def run_config_path() -> Path:
    return helper_data_root() / "run" / "config.json"


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _quote_task_arg(part: str) -> str:
    if any(ch in part for ch in ' \t"'):
        return '"' + part.replace('"', "'") + '"'
    return part


def helper_task_xml(account: str | None = None) -> str:
    """Task definition only. No secret and no config path.

    S4U plus highest runs at this user's logon, in that session, without a
    stored password. A service-account task stays in session 0 and does not
    come up for the logged-on user.
    """
    user = current_user_sam() if account is None else account
    user_xml = _xml_escape(user.strip())
    command = helper_command()
    exe = _xml_escape(command[0])
    args = _xml_escape(" ".join(_quote_task_arg(part) for part in command[1:]))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <URI>\\{TASK_NAME}</URI>
  </RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <UserId>{user_xml}</UserId>
      <LogonType>S4U</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user_xml}</UserId>
    </LogonTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{exe}</Command>
      <Arguments>{args}</Arguments>
      <WorkingDirectory>{_xml_escape(str(Path(command[0]).parent))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def task_xml_matches(xml: str) -> bool:
    """True only for a task that can start at logon with no interactive token."""
    folded = "".join(xml.split()).casefold()
    if "<logontrigger>" not in folded:
        return False
    if "<logontype>s4u</logontype>" not in folded:
        return False
    if "<runlevel>highestavailable</runlevel>" not in folded:
        return False
    if "interactivetoken" in folded or "serviceaccount" in folded:
        return False
    if "<userid>s-1-5-18</userid>" in folded:
        return False
    if "<disallowstartifonbatteries>false</disallowstartifonbatteries>" not in folded:
        return False
    if "<stopifgoingonbatteries>false</stopifgoingonbatteries>" not in folded:
        return False
    if "<disallowstartifonbatteries>true</disallowstartifonbatteries>" in folded:
        return False
    if "<stopifgoingonbatteries>true</stopifgoingonbatteries>" in folded:
        return False
    if "<executiontimelimit>pt0s</executiontimelimit>" not in folded:
        return False
    if "pt72h" in folded:
        return False
    if "<restartonfailure>" not in folded:
        return False
    if "<multipleinstancespolicy>ignorenew</multipleinstancespolicy>" not in folded:
        return False
    if "--engine-helper" not in folded:
        return False
    exe = "".join(_xml_escape(helper_command()[0]).split()).casefold()
    return exe in folded


def task_register_args(xml_path: Path) -> list[str]:
    return ["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(xml_path), "/F"]


def _decode_schtasks_xml(raw: bytes) -> str:
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff") or b"\x00" in raw[:80]:
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8", errors="replace")


def task_definition_current() -> bool:
    completed = _schtasks(["/Query", "/TN", TASK_NAME, "/XML"])
    if completed.returncode != 0:
        return False
    return task_xml_matches(_decode_schtasks_xml(completed.stdout or b""))


def secret_acl_args(path: Path, reader: str) -> list[str]:
    return [
        "icacls",
        str(path),
        "/inheritance:r",
        "/grant:r",
        _SID_SYSTEM,
        _SID_ADMINS,
        f"{reader}:(R)",
    ]


def run_dir_acl_args(path: Path) -> list[str]:
    return [
        "icacls",
        str(path),
        "/inheritance:r",
        "/grant:r",
        _SID_SYSTEM,
        _SID_ADMINS,
    ]


def apply_acl(args: list[str]) -> bool:
    if not args or args[0] != "icacls":
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(args, capture_output=True, check=False, creationflags=flags)
    return completed.returncode == 0


def current_user_sam() -> str:
    size = ctypes.c_ulong(300)
    buf = ctypes.create_unicode_buffer(300)
    if ctypes.windll.secur32.GetUserNameExW(_NAME_SAM_COMPATIBLE, buf, ctypes.byref(size)):
        return buf.value
    return os.environ.get("USERNAME", "")


def _wts_string(session_id: int, info_class: int) -> str:
    wts = ctypes.windll.wtsapi32
    wts.WTSQuerySessionInformationW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_ulong),
    ]
    wts.WTSQuerySessionInformationW.restype = ctypes.c_int
    wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    buf = ctypes.c_void_p()
    nbytes = ctypes.c_ulong(0)
    ok = wts.WTSQuerySessionInformationW(
        None,
        ctypes.c_ulong(session_id),
        ctypes.c_ulong(info_class),
        ctypes.byref(buf),
        ctypes.byref(nbytes),
    )
    if not ok or not buf.value:
        return ""
    try:
        return ctypes.wstring_at(buf.value)
    finally:
        wts.WTSFreeMemory(buf)


def interactive_user_sam() -> str | None:
    session = int(ctypes.windll.kernel32.WTSGetActiveConsoleSessionId())
    if session in {0, 0xFFFFFFFF}:
        return None
    user = _wts_string(session, _WTS_USER_NAME).strip()
    domain = _wts_string(session, _WTS_DOMAIN_NAME).strip()
    if not user:
        return None
    if domain:
        return f"{domain}\\{user}"
    return user


def acl_reader_account() -> str | None:
    me = current_user_sam().strip()
    if me.casefold() in {"nt authority\\system", "system"}:
        return interactive_user_sam()
    return me or None


def read_install_secret() -> str | None:
    try:
        text = secret_path().read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def ensure_install_secret() -> bool:
    root = helper_data_root()
    root.mkdir(parents=True, exist_ok=True)
    path = secret_path()
    existing = read_install_secret()
    if not existing:
        path.write_text(secrets.token_urlsafe(32) + "\n", encoding="utf-8")
    reader = acl_reader_account()
    if reader:
        return apply_acl(secret_acl_args(path, reader))
    if existing:
        return True
    return apply_acl(run_dir_acl_args(path))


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


class _Channel:
    """One persistent pipe to the helper. Replies match by id; events go to the subscriber."""

    def __init__(self, pipe: Pipe) -> None:
        self.pipe = pipe
        self.alive = True
        self._lock = threading.Lock()
        self._next = 0
        self._waiting: dict[int, list] = {}
        threading.Thread(target=self._read, name="cascade-pipe", daemon=True).start()

    def _read(self) -> None:
        try:
            while True:
                message = self.pipe.recv()
                if message.get("event") == "state":
                    listener = _event_listener
                    if listener is not None:
                        listener(message)
                    continue
                with self._lock:
                    slot = self._waiting.pop(message.get("id"), None)
                if slot is not None:
                    slot[1] = message.get("reply")
                    slot[0].set()
        except (OSError, ValueError):
            pass
        finally:
            self.close()

    def close(self) -> None:
        with self._lock:
            self.alive = False
            waiting, self._waiting = self._waiting, {}
        for slot in waiting.values():
            slot[0].set()
        self.pipe.close()

    def call(self, body: dict, timeout: float) -> dict:
        slot = [threading.Event(), None]
        with self._lock:
            if not self.alive:
                raise OSError("helper closed")
            self._next += 1
            key = self._next
            self._waiting[key] = slot
        try:
            self.pipe.send({"id": key, "body": body})
            if not slot[0].wait(timeout):
                raise TimeoutError("helper timeout")
        finally:
            with self._lock:
                self._waiting.pop(key, None)
        if not isinstance(slot[1], dict):
            raise OSError("helper closed")
        return slot[1]


_channel: _Channel | None = None
_channel_lock = threading.Lock()
_event_listener = None
_pipe_path: str | None = None


def helper_pipe_name() -> str:
    global _pipe_path
    if _pipe_path is None:
        _pipe_path = pipe_name()
    return _pipe_path


def _open_channel(timeout: float) -> _Channel:
    global _channel
    with _channel_lock:
        if _channel is not None and _channel.alive:
            return _channel
        pipe = connect_pipe(helper_pipe_name(), MAX_MESSAGE_BYTES, timeout=min(timeout, 1.0))
        # Обычный GUI не может открыть процесс S4U-helper, поэтому проверяем владельца канала.
        if not owned_by_admin(pipe):
            image = _process_image_path(server_pid(pipe))
            if not image or _norm_image_path(image) != helper_image_path():
                pipe.close()
                raise OSError("foreign helper pipe")
        channel = _Channel(pipe)
        _channel = channel
    if _event_listener is not None:
        try:
            channel.call({"op": "subscribe", "auth": read_install_secret() or ""}, timeout)
        except OSError:
            channel.close()
            raise
    return channel


def _call_once(payload: dict, timeout: float, auth: str) -> dict:
    body = dict(payload)
    body["auth"] = auth
    return _open_channel(timeout).call(body, timeout)


def subscribe_helper(listener) -> bool:
    """Receive pushed helper state on the persistent pipe. Reconnects when needed."""
    global _event_listener
    _event_listener = listener
    with _channel_lock:
        channel = _channel if _channel is not None and _channel.alive else None
    try:
        if channel is None:
            _open_channel(2.5)
            return True
        reply = channel.call({"op": "subscribe", "auth": read_install_secret() or ""}, 2.5)
        return bool(reply.get("ok"))
    except OSError:
        return False


def _ping_is_current(reply: object) -> bool:
    return (
        isinstance(reply, dict)
        and reply.get("ok") is True
        and reply.get("proto") == HELPER_PROTO
        and str(reply.get("version") or "") == APP_VERSION
    )


def helper_is_current(timeout: float = 1.0) -> bool:
    secret = read_install_secret()
    if not secret:
        return False
    try:
        reply = _call_once({"op": "ping"}, timeout=timeout, auth=secret)
    except OSError:
        return False
    return _ping_is_current(reply)


def ping_helper(timeout: float = 1.0) -> bool:
    return helper_is_current(timeout)


def _legacy_helper_open(timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection(LEGACY_HELPER_ADDR, timeout=timeout):
            return True
    except OSError:
        return False


def _quit_legacy_helper(timeout: float = 4.0) -> None:
    """Ask a pre-pipe helper on TCP 41791 to exit."""
    auths = [auth for auth in (read_install_secret() or "", AUTH_TOKEN) if auth]
    for auth in auths:
        try:
            with socket.create_connection(LEGACY_HELPER_ADDR, timeout=timeout) as sock:
                sock.sendall(json.dumps({"op": "quit", "auth": auth}).encode("utf-8") + b"\n")
                reply = json.loads(sock.recv(4096).split(b"\n", 1)[0] or b"{}")
        except (OSError, ValueError):
            continue
        if isinstance(reply, dict) and reply.get("error") != "denied":
            return


def helper_port_open(timeout: float = 0.4) -> bool:
    if pipe_exists(helper_pipe_name()):
        return True
    return _legacy_helper_open(timeout)


def wait_for_helper(timeout: float = READY_WAIT_SEC) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if ping_helper():
            return True
        time.sleep(0.25)
    return False


def helper_task_exists() -> bool:
    return _schtasks(["/Query", "/TN", TASK_NAME]).returncode == 0


def _task_is_running() -> bool:
    completed = _schtasks(["/Query", "/TN", TASK_NAME, "/FO", "LIST"])
    if completed.returncode != 0:
        return False
    text = _decode_schtasks_xml(completed.stdout or b"").casefold()
    for line in text.splitlines():
        if "status:" not in line and "состояние:" not in line:
            continue
        return "running" in line or "выполняется" in line
    return False


def try_run_existing_task() -> bool:
    """Start the registered helper. Do not end a logon start that is not stuck."""
    if not helper_task_exists():
        return False
    if wait_for_helper(2.0):
        return True
    if _task_is_running():
        end_helper_task()
        wait_for_helper_gone(3.0)
    completed = _schtasks(["/Run", "/TN", TASK_NAME])
    if completed.returncode != 0:
        return wait_for_helper(8.0)
    return wait_for_helper(12.0)


def warm_existing_helper() -> bool:
    """Ping or start a current helper task. No UAC, recover, or TUN."""
    try:
        if helper_is_current():
            return True
        if helper_port_open():
            # чужой helper не трогаем: живой туннель не останавливаем
            return False
        if not task_definition_current():
            return False
        return try_run_existing_task()
    except Exception:
        # битый ответ порта не должен ронять прогрев
        return False


def install_helper_elevated() -> int:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if not ensure_install_secret():
        helper_logger().error("helper secret acl failed")
        return 1
    if not current_user_sam().strip():
        helper_logger().error("task account missing")
        return 1
    xml_file = tempfile.NamedTemporaryFile(
        prefix="cascade-task-", suffix=".xml", delete=False
    )
    xml_path = Path(xml_file.name)
    try:
        xml_file.write(helper_task_xml().encode("utf-16"))
        xml_file.close()
        created = subprocess.run(
            task_register_args(xml_path),
            capture_output=True,
            check=False,
            creationflags=flags,
        )
    finally:
        try:
            xml_path.unlink()
        except OSError:
            pass
    if created.returncode != 0:
        helper_logger().error("schtasks create code=%s", int(created.returncode))
        return 1
    if not task_definition_current():
        print("helper task xml was not registered", file=sys.stderr)
        return 1
    retire_other_helper()
    _schtasks(["/Run", "/TN", TASK_NAME])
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


def _proxy_type(config_path: Path) -> str:
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    outbounds = data.get("outbounds")
    if not isinstance(outbounds, list):
        return ""
    for item in outbounds:
        if isinstance(item, dict) and str(item.get("tag") or "") == "proxy":
            return str(item.get("type") or "")
    return ""


def _probe_path(host: str, port: int, protocol: str = "") -> bool:
    return (
        probe_server_kind(host, port, timeout=PROBE_FAIL_TIMEOUT_SEC, protocol=protocol)
        == "up"
    )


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
    return supervisor.note_shown_failure()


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
        self._lock = threading.Lock()
        self.monitor: ClashMonitor | None = None
        self.clean = False
        self.server: PipeServer | None = None

    def request_exit(self) -> None:
        with self._lock:
            self.exit_serve = True
            server = self.server
        if server is not None:
            server.close()
        self.stop()

    def start(self, config_path: Path) -> HelperStart:
        with self._lock:
            return self._start_locked(config_path)

    def _start_locked(self, config_path: Path) -> HelperStart:
        if self.supervisor is not None and self.supervisor.alive():
            return HelperStart("ready", ReadinessReason.READY.value)
        self._stop_locked()
        helper_logger().info("engine_start")
        host, port = _outbound_endpoint(config_path)
        path_ready = _probe_path(host, port, protocol=_proxy_type(config_path))
        if not may_steal_default_route(path_ready=path_ready):
            helper_logger().warning("engine_fail reason=unreachable")
            return HelperStart("unreachable", "unreachable")
        _enable_default_route(config_path)
        sup = EngineSupervisor()
        self.supervisor = sup
        self.clean = False
        api_port = reserve_loopback_port()
        secret = secrets.token_urlsafe(32)
        attach_clash_api(config_path, port=api_port, secret=secret)
        check_config(config_path)
        sup.start_singbox(config_path, port=api_port, secret=secret)
        arm_port53_block()
        arm_ipv6_block()
        ready = wait_until_ready(sup, timeout=READY_DEADLINE_SEC)
        if ready.ok:
            helper_logger().info("engine_ready")
            try:
                flush_resolver_cache()
            except Exception:
                helper_logger().warning("dns cache flush failed")
            return HelperStart("ready", ReadinessReason.READY.value)
        reason = ready.reason.value
        helper_logger().warning("engine_fail reason=%s", reason)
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
            helper_logger().info("engine_ready")
            return HelperStart("ready", ReadinessReason.READY.value)
        if not sup.alive():
            helper_logger().warning("engine_fail reason=%s", ReadinessReason.PROCESS_EXITED.value)
            return HelperStart("dead", ReadinessReason.PROCESS_EXITED.value, _detail(sup))
        helper_logger().warning("engine_fail reason=%s", ready.reason.value)
        return HelperStart("dead", ready.reason.value, _detail(sup))

    def recover(self) -> None:
        """Tear down a session whose GUI is gone, or leftover TUN with no engine.

        A live engine keeps its port-53 and internet IPv6 blocks. recover runs before the GUI
        re-sends watch, so a missing watch pid is not treated as a dead GUI
        while the tunnel is still up.
        """
        with self._lock:
            pid = self.watch_pid
            engine_alive = self.supervisor is not None and self.supervisor.alive()
            gui_alive = pid is not None and _pid_alive(pid)
            if engine_alive and (gui_alive or pid is None):
                return
            if not gui_alive:
                self.watch_pid = None
            self._stop_locked()

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        sup = self.supervisor
        self.supervisor = None
        if self.monitor is not None:
            self.monitor.stop()
            self.monitor = None
        if sup is None and self.clean:
            return
        if sup is not None:
            helper_logger().info("engine_stop")
            sup.stop()
        clear_port53_block()
        clear_ipv6_block()
        drop_leftover_tun(apply=True)
        self.clean = True
        # Idle leftover cleanup runs before every start, including unreachable
        # before steal. Flush only when this stop tore down a brought-up session.
        if sup is not None:
            try:
                flush_resolver_cache()
            except Exception:
                helper_logger().warning("dns cache flush failed")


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


def _same_secret(given: str, expected: str) -> bool:
    if not given or not expected:
        return False
    return secrets.compare_digest(given, expected)


def _authorized(message: dict) -> bool:
    given = str(message.get("auth") or "")
    return _same_secret(given, read_install_secret() or "")


def _has_path_key(message: dict) -> bool:
    for key in message:
        folded = str(key).casefold()
        if folded in _PATH_KEYS or "path" in folded:
            return True
    return False


def _plain_optional(value: object, limit: int) -> bool:
    if value is None:
        return True
    if not isinstance(value, str) or len(value) > limit:
        return False
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in value):
        return False
    return True


def _valid_host(value: object) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 253:
        return None
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in value):
        return None
    bare = value[1:-1] if value.startswith("[") and value.endswith("]") else value
    try:
        ipaddress.ip_address(bare)
    except ValueError:
        if _HOST_RE.fullmatch(value) is None:
            return None
        return value
    return bare


def _valid_bypass_name(value: object) -> bool:
    if not isinstance(value, str) or not value or len(value) > 200:
        return False
    if any(ch in value for ch in '\\/:*?"<>|') or any(ord(ch) < 32 for ch in value):
        return False
    folded = value.casefold()
    return folded.endswith(".exe") and folded != ".exe"


def _valid_bypass_entry(value: object) -> bool:
    """Basename as before, or an absolute .exe path. Config-file keys stay rejected."""
    if _valid_bypass_name(value):
        return True
    if not isinstance(value, str):
        return False
    return bool(bypass_start_entries([value]))


def _required_string_list(value: object) -> list[str] | None:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        return None
    return value


@dataclass(frozen=True)
class StartFields:
    host: str
    port: int
    uuid: str
    bypass: list[str]
    lan_direct: bool
    bypass_domains: list[str]
    bypass_cidrs: list[str]
    protocol: str = PROTOCOL_VLESS
    password: str = ""
    sni: str = ""
    insecure: bool = False
    spki_pin: str = ""
    obfs: str = ""
    obfs_password: str = ""


def _start_protocol(value: object) -> str | None:
    if value is None or value == "":
        return PROTOCOL_VLESS
    if not isinstance(value, str):
        return None
    folded = value.casefold()
    if folded == PROTOCOL_VLESS:
        return PROTOCOL_VLESS
    if folded in {PROTOCOL_HY2, "hy2"}:
        return PROTOCOL_HY2
    return None


def parse_start_message(message: dict) -> StartFields | str:
    if _has_path_key(message):
        return ERR_PATH
    unknown = [key for key in message if str(key) not in _START_KEYS]
    if unknown:
        return ERR_FIELDS
    host = _valid_host(message.get("host"))
    port = message.get("port")
    uid = message.get("uuid")
    bypass = message.get("bypass")
    lan_direct = message.get("lan_direct")
    domains_raw = _required_string_list(message.get("bypass_domains"))
    cidrs_raw = _required_string_list(message.get("bypass_cidrs"))
    protocol = _start_protocol(message.get("protocol"))
    if host is None:
        return ERR_FIELDS
    if protocol is None:
        return ERR_FIELDS
    if isinstance(port, bool) or not isinstance(port, int) or port < 1 or port > 65535:
        return ERR_FIELDS
    if not isinstance(bypass, list) or any(not _valid_bypass_entry(item) for item in bypass):
        return ERR_FIELDS
    if not isinstance(lan_direct, bool):
        return ERR_FIELDS
    if domains_raw is None or cidrs_raw is None:
        return ERR_FIELDS
    domains, domain_rejects = validate_domain_list(domains_raw)
    cidrs, cidr_rejects = validate_cidr_list(cidrs_raw)
    if domain_rejects or cidr_rejects:
        return ERR_FIELDS
    for name, limit in _OPTIONAL_LIMITS.items():
        if not _plain_optional(message.get(name), limit):
            return ERR_FIELDS
    security = message.get("security")
    kind = message.get("type")
    hy2 = protocol == PROTOCOL_HY2
    allowed_security = _HY2_SECURITY if hy2 else _PLAIN_SECURITY
    if security is not None and str(security).casefold() not in allowed_security:
        return ERR_FIELDS
    allowed_type = {"", "udp"} if hy2 else {"", "tcp"}
    if kind is not None and str(kind).casefold() not in allowed_type:
        return ERR_FIELDS
    extra_names = ("fp", "pbk", "sid", "flow") if hy2 else ("sni", "fp", "pbk", "sid", "flow")
    for name in extra_names:
        extra = message.get(name)
        if extra:
            return ERR_FIELDS
    insecure_raw = message.get("insecure")
    pin = message.get("spkiPin")
    password = message.get("password")
    sni = message.get("sni") if isinstance(message.get("sni"), str) else ""
    obfs = message.get("obfs") if isinstance(message.get("obfs"), str) else ""
    obfs_password = message.get("obfs_password") if isinstance(message.get("obfs_password"), str) else ""
    if hy2:
        if not isinstance(password, str) or not password:
            return ERR_FIELDS
        if uid is None or uid == "":
            uid = ""
        elif not isinstance(uid, str) or not _looks_like_uuid(uid):
            return ERR_FIELDS
        if insecure_raw is None:
            insecure = False
        elif insecure_raw is True:
            insecure = True
        elif insecure_raw is False:
            insecure = False
        else:
            return ERR_FIELDS
        if pin in (None, ""):
            pin_text = ""
        elif isinstance(pin, str) and _looks_like_spki_pin(pin):
            pin_text = pin.strip().lower()
        else:
            return ERR_FIELDS
        if obfs and obfs.lower() != "salamander":
            return ERR_FIELDS
        if obfs and not obfs_password:
            return ERR_FIELDS
        if obfs_password and not obfs:
            return ERR_FIELDS
    else:
        if not isinstance(uid, str) or not _looks_like_uuid(uid):
            return ERR_FIELDS
        if password:
            return ERR_FIELDS
        if insecure_raw not in (None, False):
            return ERR_FIELDS
        insecure = False
        if pin not in (None, ""):
            return ERR_FIELDS
        pin_text = ""
        if obfs or obfs_password:
            return ERR_FIELDS
        sni = ""
        password = ""
    return StartFields(
        host=host,
        port=port,
        uuid=uid,
        bypass=[str(item) for item in bypass],
        lan_direct=lan_direct,
        bypass_domains=domains,
        bypass_cidrs=cidrs,
        protocol=protocol,
        password=password or "",
        sni=sni or "",
        insecure=insecure,
        spki_pin=pin_text,
        obfs=obfs,
        obfs_password=obfs_password,
    )


def start_config_document(fields: StartFields) -> dict:
    if fields.protocol == PROTOCOL_HY2:
        profile = VlessProfile(
            host=fields.host,
            port=fields.port,
            uuid="",
            remark="",
            protocol=PROTOCOL_HY2,
            password=fields.password,
            sni=fields.sni,
            insecure=fields.insecure,
            spki_pin=fields.spki_pin,
            obfs=fields.obfs,
            obfs_password=fields.obfs_password,
        )
    else:
        profile = VlessProfile(host=fields.host, port=fields.port, uuid=fields.uuid, remark="")
    return build_singbox_config(
        profile,
        fields.bypass,
        steal_default=False,
        lan_direct=fields.lan_direct,
        bypass_domains=fields.bypass_domains,
        bypass_cidrs=fields.bypass_cidrs,
    )


class _SockaddrInet(ctypes.Union):
    _fields_ = [("raw", ctypes.c_byte * 28), ("align", wintypes.ULONG)]


class _IpAddressPrefix(ctypes.Structure):
    _fields_ = [("Prefix", _SockaddrInet), ("PrefixLength", ctypes.c_uint8)]


class _MibIpForwardRow2(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", wintypes.ULONG),
        ("DestinationPrefix", _IpAddressPrefix),
        ("NextHop", _SockaddrInet),
        ("SitePrefixLength", ctypes.c_uint8),
        ("ValidLifetime", wintypes.ULONG),
        ("PreferredLifetime", wintypes.ULONG),
        ("Metric", wintypes.ULONG),
        ("Protocol", wintypes.ULONG),
        ("Loopback", wintypes.BOOLEAN),
        ("AutoconfigureAddress", wintypes.BOOLEAN),
        ("Publish", wintypes.BOOLEAN),
        ("Immortal", wintypes.BOOLEAN),
        ("Age", wintypes.ULONG),
        ("Origin", wintypes.ULONG),
    ]


@dataclass(frozen=True)
class UplinkRoute:
    alias: str
    route_metric: int
    interface_metric: int
    up: bool
    has_ipv4: bool
    if_type: int


def winning_uplink_alias(rows: list[UplinkRoute]) -> str | None:
    """Up IPv4 default route with the lowest route metric plus interface metric."""
    best_alias: str | None = None
    best_metric: int | None = None
    for row in rows:
        if not row.up or not row.has_ipv4 or not row.alias:
            continue
        if row.alias.casefold() in _OWN_TUN_ALIASES:
            continue
        metric = row.route_metric + row.interface_metric
        if best_metric is None or metric < best_metric:
            best_metric = metric
            best_alias = row.alias
    return best_alias


def apply_uplink_bind(document: dict, alias: str | None) -> None:
    if not alias:
        return
    for outbound in document["outbounds"]:
        if outbound.get("tag") in {"proxy", "direct"}:
            outbound["bind_interface"] = alias


def _ipv4_present(unicast: int) -> bool:
    seen = 0
    while unicast and seen < 32:
        seen += 1
        nxt = int(ctypes.c_void_p.from_address(unicast + 8).value or 0)
        sockaddr = int(ctypes.c_void_p.from_address(unicast + 16).value or 0)
        if sockaddr and int(ctypes.c_ushort.from_address(sockaddr).value) == _AF_INET:
            octets = ctypes.string_at(sockaddr + 4, 4)
            if octets != b"\x00\x00\x00\x00" and octets[0] != 127:
                return True
        if not nxt or nxt == unicast:
            break
        unicast = nxt
    return False


def _adapters_by_index() -> dict[int, tuple[str, int, bool, bool, int]] | None:
    if sys.platform != "win32":
        return None
    flags = _GAA_SKIP_ANYCAST | _GAA_SKIP_MULTICAST | _GAA_SKIP_DNS
    size = wintypes.ULONG(16 * 1024)
    for _ in range(3):
        buf = ctypes.create_string_buffer(int(size.value))
        ret = _iphlpapi.GetAdaptersAddresses(_AF_INET, flags, None, buf, ctypes.byref(size))
        if ret == 0:
            break
        if ret != _ERROR_BUFFER_OVERFLOW:
            return None
    else:
        return None
    found: dict[int, tuple[str, int, bool, bool, int]] = {}
    addr = ctypes.addressof(buf)
    end = addr + len(buf)
    while addr and addr < end:
        length = int(ctypes.c_ulong.from_address(addr).value)
        if length < 112:
            break
        next_ptr = int(ctypes.c_void_p.from_address(addr + 8).value or 0)
        if length >= 220:
            if_index = int(ctypes.c_ulong.from_address(addr + 4).value)
            unicast = int(ctypes.c_void_p.from_address(addr + 24).value or 0)
            name_ptr = int(ctypes.c_void_p.from_address(addr + 72).value or 0)
            if_type = int(ctypes.c_ulong.from_address(addr + 100).value)
            oper = int(ctypes.c_ulong.from_address(addr + 104).value)
            interface_metric = int(ctypes.c_ulong.from_address(addr + 216).value)
            alias = ctypes.wstring_at(name_ptr) if name_ptr else ""
            found[if_index] = (alias, if_type, oper == _IF_OPER_UP, _ipv4_present(unicast), interface_metric)
        if not next_ptr or next_ptr == addr:
            break
        addr = next_ptr
    return found


def _ipv4_default_route_metrics() -> list[tuple[int, int]] | None:
    if sys.platform != "win32":
        return None
    table = ctypes.c_void_p()
    status = _iphlpapi.GetIpForwardTable2(_AF_INET, ctypes.byref(table))
    if status != 0 or not table.value:
        return None
    try:
        raw = int(table.value)
        count = int(ctypes.c_ulong.from_address(raw).value)
        row_size = ctypes.sizeof(_MibIpForwardRow2)
        routes: list[tuple[int, int]] = []
        for index in range(count):
            row = _MibIpForwardRow2.from_address(raw + 8 + index * row_size)
            family = int(ctypes.c_ushort.from_address(ctypes.addressof(row.DestinationPrefix.Prefix)).value)
            if family != _AF_INET or int(row.DestinationPrefix.PrefixLength) != 0:
                continue
            routes.append((int(row.InterfaceIndex), int(row.Metric)))
        return routes
    finally:
        _iphlpapi.FreeMibTable(table)


def enumerate_uplink_routes() -> list[UplinkRoute]:
    """Read IPv4 default routes. Does not change adapters, routes, or metrics."""
    adapters = _adapters_by_index()
    routes = _ipv4_default_route_metrics()
    if adapters is None or routes is None:
        return []
    rows: list[UplinkRoute] = []
    for if_index, route_metric in routes:
        found = adapters.get(if_index)
        if found is None:
            continue
        alias, if_type, up, has_ipv4, interface_metric = found
        rows.append(
            UplinkRoute(
                alias=alias,
                route_metric=route_metric,
                interface_metric=interface_metric,
                up=up,
                has_ipv4=has_ipv4,
                if_type=if_type,
            )
        )
    return rows


def write_start_config(fields: StartFields) -> Path:
    run = helper_data_root() / "run"
    run.mkdir(parents=True, exist_ok=True)
    if not apply_acl(run_dir_acl_args(run)):
        raise OSError("run acl")
    dest = run_config_path()
    document = start_config_document(fields)
    apply_uplink_bind(document, winning_uplink_alias(enumerate_uplink_routes()))
    dest.write_text(json.dumps(document, indent=2), encoding="utf-8")
    if not apply_acl(run_dir_acl_args(dest)):
        try:
            dest.unlink()
        except OSError:
            pass
        raise OSError("config acl")
    return dest


def handle_message(session: EngineSession, message: object) -> dict:
    if not isinstance(message, dict):
        return {"ok": False, "error": "bad message"}
    if not _authorized(message):
        return {"ok": False, "error": "denied"}
    op = str(message.get("op") or "")
    if op == "ping":
        return {"ok": True, "proto": HELPER_PROTO, "version": APP_VERSION}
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
        parsed = parse_start_message(message)
        if isinstance(parsed, str):
            reason = "path_rejected" if parsed == ERR_PATH else "bad_fields"
            return {"ok": False, "state": "dead", "reason": reason, "error": parsed}
        try:
            path = write_start_config(parsed)
        except OSError:
            helper_logger().exception("helper config acl")
            return {"ok": False, "state": "dead", "reason": "acl", "error": ERR_ACL}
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
        extra = _local_signals(session) if running else {
            "iface_gone": False,
            "api_ok": False,
            "dns_ok": True,
            "dns_state": "unknown",
            "adapter_present": False,
        }
        reply = {"ok": True, "running": running}
        reply.update(extra)
        return reply
    if op == "stats":
        return _stats_reply(session)
    if op == "subscribe":
        return {"ok": True}
    if op == "health":
        return _health_reply(session)
    return {"ok": False, "error": "unknown op"}


def _session_stats(session: EngineSession) -> dict | None:
    """Cached Clash numbers. Starts the one monitor loop for this engine on first use."""
    with session._lock:
        sup = session.supervisor
        if sup is None or not sup.alive():
            return None
        if session.monitor is None:
            session.monitor = ClashMonitor(int(sup.api_port), str(sup.api_secret))
            session.monitor.start()
        return session.monitor.snapshot()


def _stats_reply(session: EngineSession) -> dict:
    """Numbers only. The bearer is not copied into the reply or the log."""
    stats = _session_stats(session)
    if stats is None:
        return {
            "ok": True,
            "running": False,
            "hiccup": False,
            "up_bps": 0,
            "down_bps": 0,
            "upload_total": 0,
            "download_total": 0,
        }
    return {
        "ok": True,
        "running": True,
        "hiccup": not stats["ok"],
        "speed_known": stats["speed_known"],
        "up_bps": stats["up_bps"],
        "down_bps": stats["down_bps"],
        "upload_total": stats["upload_total"],
        "download_total": stats["download_total"],
    }


def _dns_state(session: EngineSession, clash: bool | None) -> str:
    with session._lock:
        sup = session.supervisor
        lines = sup.recent_stderr() if sup is not None else []
    logged = dns_health_from_lines(lines)
    if logged == "fail":
        return "fail"
    if clash is True or logged == "ok":
        return "ok"
    if clash is False:
        return "fail"
    return "unknown"


def _local_signals(session: EngineSession) -> dict:
    stats = _session_stats(session)
    if stats is None:
        return {
            "iface_gone": False,
            "api_ok": False,
            "dns_ok": True,
            "dns_state": "unknown",
            "adapter_present": False,
        }
    adapter = tun_adapter_present(TUN_INTERFACE_NAME)
    with session._lock:
        sup = session.supervisor
        iface_gone = bool(sup is not None and sup.tun_iface_gone())
    dns_state = _dns_state(session, stats["dns"])
    return {
        "iface_gone": iface_gone,
        "api_ok": bool(stats["ok"]),
        "dns_ok": local_health_ok(api_ok=True, dns_state=dns_state),
        "dns_state": dns_state,
        "adapter_present": adapter,
    }


def _health_reply(session: EngineSession) -> dict:
    alive = _session_stats(session) is not None
    signals = _local_signals(session)
    if not alive:
        verdict = judge_health(engine_alive=False, api_ok=False, adapter_present=False)
    elif signals["iface_gone"]:
        verdict = judge_health(engine_alive=True, api_ok=True, adapter_present=True)
        return {
            "ok": True,
            "healthy": False,
            "reason": IFACE_GONE_REASON,
            **signals,
        }
    else:
        verdict = judge_health(
            engine_alive=True,
            api_ok=bool(signals["api_ok"]),
            adapter_present=bool(signals["adapter_present"]),
        )
    return {
        "ok": True,
        "healthy": verdict.healthy,
        "reason": verdict.reason,
        **signals,
    }


def _state_event(session: EngineSession) -> dict:
    health = _health_reply(session)
    stats = _stats_reply(session)
    status = {"ok": True, "running": bool(stats.get("running"))}
    for key in ("iface_gone", "api_ok", "dns_ok", "dns_state", "adapter_present"):
        status[key] = health.get(key)
    return {"event": "state", "status": status, "stats": stats, "health": health}


def _push_events(session: EngineSession, conn: Pipe, closed: threading.Event) -> None:
    while not closed.wait(EVENT_INTERVAL_SEC):
        try:
            conn.send(_state_event(session))
        except OSError:
            return


def _answer(session: EngineSession, conn: Pipe, key: object, body: object) -> None:
    try:
        reply = handle_message(session, body)
    except (OSError, ValueError):
        helper_logger().exception("helper connection")
        reply = {"ok": False, "error": "helper error"}
    try:
        conn.send({"id": key, "reply": reply})
    except OSError:
        pass
    _watch_gui(session)


def _serve_conn(session: EngineSession, conn: Pipe) -> None:
    if not _pipe_client_allowed(client_pid(conn)):
        conn.close()
        return
    closed = threading.Event()
    pushing = False
    try:
        while True:
            message = conn.recv()
            key, body = message.get("id"), message.get("body")
            if isinstance(body, dict) and body.get("op") == "subscribe":
                reply = handle_message(session, body)
                if reply.get("ok") and not pushing:
                    pushing = True
                    threading.Thread(target=_push_events, args=(session, conn, closed), daemon=True).start()
                conn.send({"id": key, "reply": reply})
                continue
            threading.Thread(target=_answer, args=(session, conn, key, body), daemon=True).start()
    except OSError:
        pass
    except ValueError:
        helper_logger().exception("helper connection")
    finally:
        closed.set()
        conn.close()
        _watch_gui(session)


def _normal_priority() -> None:
    # Задача планировщика запускает helper с пониженным приоритетом, и движок его наследует.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    me = wintypes.HANDLE(kernel32.GetCurrentProcess())
    kernel32.SetPriorityClass(me, 0x20)
    memory = wintypes.ULONG(5)
    kernel32.SetProcessInformation(me, 0, ctypes.byref(memory), ctypes.sizeof(memory))
    io = wintypes.ULONG(2)
    ctypes.WinDLL("ntdll").NtSetInformationProcess(me, 33, ctypes.byref(io), ctypes.sizeof(io))


def serve() -> int:
    helper_logger().info("helper listen")
    _normal_priority()
    if not ensure_install_secret():
        helper_logger().error("helper secret acl failed")
        return 1
    session = EngineSession()
    try:
        server = PipeServer(helper_pipe_name(), MAX_MESSAGE_BYTES)
    except OSError as exc:
        helper_logger().warning("helper pipe unavailable %s", exc)
        return 0 if helper_is_current() else 1
    session.server = server
    stop_engine_images()
    clear_port53_block()
    clear_ipv6_block()
    drop_leftover_tun(apply=True)
    session.clean = True
    try:
        while True:
            with session._lock:
                if session.exit_serve:
                    break
            conn = server.accept(1.0)
            if conn is None:
                _watch_gui(session)
                continue
            threading.Thread(target=_serve_conn, args=(session, conn), daemon=True).start()
    finally:
        server.close()
        session.stop()
    return 0


def teardown_vpn_session(*, timeout: float = 20.0) -> dict:
    """Stop the engine through the helper and drop leftover TUN routes."""
    return helper_call({"op": "stop"}, timeout=timeout, retry=False)


_TH32CS_SNAPPROCESS = 0x00000002
_PROCESS_COMMAND_LINE_INFORMATION = 60
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", ctypes.c_void_p),
    ]


def _norm_image_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def helper_image_path() -> str:
    return _norm_image_path(helper_command()[0])


def _pipe_client_allowed(pid: int) -> bool:
    """Same Cascade image as this helper. From source: this interpreter."""
    if pid <= 0:
        return False
    image = _process_image_path(pid)
    if not image:
        return False
    return _norm_image_path(image) == helper_image_path()


def _process_image_path(pid: int) -> str:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(int(size.value))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value
    finally:
        kernel32.CloseHandle(handle)


def _process_command_line(pid: int) -> str:
    """Command line via NtQueryInformationProcess. Empty when the query is denied."""
    kernel32 = ctypes.windll.kernel32
    ntdll = ctypes.windll.ntdll
    ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        needed = ctypes.c_ulong(0)
        status = int(
            ntdll.NtQueryInformationProcess(
                handle, _PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(needed)
            )
        ) & 0xFFFFFFFF
        size = int(needed.value) if needed.value else 4096
        if status not in {0, _STATUS_INFO_LENGTH_MISMATCH} and size <= 0:
            return ""
        buf = ctypes.create_string_buffer(size)
        status = int(
            ntdll.NtQueryInformationProcess(
                handle,
                _PROCESS_COMMAND_LINE_INFORMATION,
                buf,
                size,
                ctypes.byref(needed),
            )
        )
        if status != 0:
            return ""
        info = _UNICODE_STRING.from_buffer_copy(buf.raw[: ctypes.sizeof(_UNICODE_STRING)])
        if not info.Buffer or info.Length == 0:
            return ""
        return ctypes.wstring_at(info.Buffer, info.Length // 2)
    finally:
        kernel32.CloseHandle(handle)


def _snapshot_pids() -> list[int]:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    snap = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    snap_value = int(snap or 0)
    if snap_value in {0, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF}:
        return []
    found: list[int] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return []
        while True:
            found.append(int(entry.th32ProcessID))
            if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
        return found
    finally:
        kernel32.CloseHandle(snap)


def _is_helper_pid(pid: int, image: str) -> bool:
    path = _process_image_path(pid)
    if not path or _norm_image_path(path) != image:
        return False
    command = _process_command_line(pid)
    return "--engine-helper" in command


def _helper_pids() -> list[int]:
    image = helper_image_path()
    pids: list[int] = []
    for pid in _snapshot_pids():
        if pid <= 0:
            continue
        if _is_helper_pid(pid, image):
            pids.append(pid)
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


def stop_helper_process(*, timeout: float = 25.0) -> dict:
    """Ask the helper to exit after tunnel cleanup. Kill leftovers so install files are not held."""
    if not pipe_exists(helper_pipe_name()) and _legacy_helper_open():
        _quit_legacy_helper(timeout)
    reply = helper_call({"op": "quit"}, timeout=timeout, retry=False)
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
        if not helper_port_open(0.05) and not _helper_pids():
            return True
        time.sleep(0.05)
    return not helper_port_open(0.05) and not _helper_pids()


def _await_helper_ping(timeout: float) -> dict | None:
    """First ping reply within timeout. None when nothing answered."""
    secret = read_install_secret()
    if not secret:
        return {"ok": False, "error": "denied"}
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            return _call_once({"op": "ping"}, timeout=remaining, auth=secret)
        except ValueError:
            return {"ok": False, "error": "bad helper reply"}
        except OSError:
            time.sleep(0.25)


def retire_other_helper() -> bool:
    """Quit a helper whose proto or version is not this build. True when a slow current helper answered."""
    if not pipe_exists(helper_pipe_name()) and _legacy_helper_open():
        _quit_legacy_helper()
        end_helper_task()
        wait_for_helper_gone(4.0)
        return False
    if not helper_port_open() and not _task_is_running():
        return False
    reply = _await_helper_ping(SLOW_HELPER_WAIT_SEC)
    if _ping_is_current(reply):
        return True
    helper_call({"op": "quit"}, timeout=4.0, retry=False)
    end_helper_task()
    wait_for_helper_gone(4.0)
    return False


def recover_stale_path(*, timeout: float = 8.0) -> dict:
    """Drop leftover routes/adapter if no engine is running (crash leftovers)."""
    return helper_call({"op": "recover"}, timeout=timeout, retry=False)


def _auths_for(_op: str) -> list[str]:
    return [read_install_secret() or ""]


def helper_call(payload: dict, timeout: float = 60.0, *, retry: bool = True) -> dict:
    deadline = time.time() + timeout
    last_err = "helper missing"
    op = str(payload.get("op") or "")
    auths = _auths_for(op)
    while time.time() < deadline:
        remaining = max(0.5, deadline - time.time())
        denied = False
        for auth in auths:
            try:
                reply = _call_once(payload, timeout=remaining, auth=auth)
            except OSError as exc:
                last_err = str(exc)
                denied = False
                break
            if not isinstance(reply, dict):
                return {"ok": False, "error": "bad helper reply"}
            if reply.get("error") == "denied" and auth != auths[-1]:
                denied = True
                continue
            return reply
        if denied:
            return {"ok": False, "error": "denied"}
        if not retry:
            return {"ok": False, "error": last_err}
        time.sleep(0.2)
    return {"ok": False, "error": last_err}


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", ctypes.c_ulong),
        ("hwnd", wintypes.HWND),
        ("lpVerb", ctypes.c_wchar_p),
        ("lpFile", ctypes.c_wchar_p),
        ("lpParameters", ctypes.c_wchar_p),
        ("lpDirectory", ctypes.c_wchar_p),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", ctypes.c_wchar_p),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SEE_MASK_NOASYNC = 0x00000100
_SEE_MASK_FLAG_NO_UI = 0x00000400
_GA_ROOT = 2
_WAIT_TIMEOUT = 0x00000102
_STILL_RUNNING = 259


def elevation_started(inst_app: int) -> bool:
    """ShellExecute codes 32 and below mean the consent dialog did not start a process."""
    return int(inst_app) > 32


def consent_execute_mask() -> int:
    """Keep the process handle. NOASYNC and NO_UI return without a visible approval."""
    return _SEE_MASK_NOCLOSEPROCESS


def elevation_owner_from_ancestor(window_id: int, ancestor: int) -> int:
    """Use only the top-level hwnd. A child owner makes Windows skip the shield."""
    if not window_id:
        return 0
    return int(ancestor or 0)


def _top_level_hwnd(window_id: int) -> int:
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    return int(user32.GetAncestor(wintypes.HWND(window_id), _GA_ROOT) or 0)


def elevation_owner_hwnd(window_id: int) -> int:
    if not window_id:
        return 0
    return elevation_owner_from_ancestor(int(window_id), _top_level_hwnd(int(window_id)))


def shell_execute_info_size() -> int:
    return ctypes.sizeof(_ShellExecuteInfo)


def request_install_helper(owner_hwnd: int = 0) -> bool:
    """Show the real system approval and wait until the elevated register exits.

    Must run on the window thread. NOASYNC skips the dialog and can report success
    without an elevated process. If Windows elevates with no prompt, the process
    still runs and this waits for it.
    """
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        params = "--install-helper"
    else:
        exe = sys.executable
        script = str(Path(__file__).resolve().parent / "cascade_entry.py")
        params = f'"{script}" --install-helper'
    owner = elevation_owner_hwnd(owner_hwnd)
    if owner:
        user32 = ctypes.windll.user32
        user32.AllowSetForegroundWindow(0xFFFFFFFF)
        user32.SetForegroundWindow(owner)
    info = _ShellExecuteInfo()
    info.cbSize = shell_execute_info_size()
    info.fMask = consent_execute_mask()
    info.hwnd = owner
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = params
    info.nShow = 1
    shell32 = ctypes.windll.shell32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        helper_logger().error("ShellExecuteExW code=%s", int(ctypes.get_last_error()))
        return False
    if not elevation_started(int(info.hInstApp or 0)):
        return False
    handle = int(info.hProcess or 0)
    if not handle:
        return False
    kernel32 = ctypes.windll.kernel32
    code = wintypes.DWORD()
    try:
        waited = kernel32.WaitForSingleObject(handle, 120_000)
        if int(waited) == _WAIT_TIMEOUT:
            return False
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) == 0:
            return False
    finally:
        kernel32.CloseHandle(handle)
    return int(code.value) == 0 and int(code.value) != _STILL_RUNNING
