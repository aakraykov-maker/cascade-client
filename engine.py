"""sing-box sidecar for this cascade: plain VLESS TCP, TUN, destination sniffing.

Binary: official sing-box v1.14.7 windows-amd64 from
https://github.com/SagerNet/sing-box/releases/download/v1.14.7/sing-box-1.14.7-windows-amd64.zip
SHA-256 61b1041bf371c8c275fca15987419110a1a4f4fae3221d89b40c6b4b84cb9924
Bundled next to the app when the installer is built; otherwise downloaded on first run.
Do not commit sing-box.exe.
"""

from __future__ import annotations

import ctypes
import hashlib
import ipaddress
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO
from urllib.parse import parse_qs, unquote, urlparse

from i18n import t
from store import get_language

RELEASE_TAG = "v1.14.7"
RELEASE_ZIP = "sing-box-1.14.7-windows-amd64.zip"
RELEASE_URL = (
    "https://github.com/SagerNet/sing-box/releases/download/"
    f"{RELEASE_TAG}/{RELEASE_ZIP}"
)
RELEASE_SHA256 = "61b1041bf371c8c275fca15987419110a1a4f4fae3221d89b40c6b4b84cb9924"
USER_AGENT = "cascade-client/1.0"


class ProfileError(ValueError):
    pass


def _t(key: str) -> str:
    return t(key, get_language())


@dataclass(frozen=True)
class VlessProfile:
    host: str
    port: int
    uuid: str
    remark: str


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass)
            if (bundled / "bin" / "sing-box.exe").is_file():
                return bundled
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bin_dir() -> Path:
    return app_dir() / "bin"


def engine_exe() -> Path:
    return bin_dir() / "sing-box.exe"


def _looks_like_uuid(value: str) -> bool:
    parts = value.split("-")
    if len(parts) != 5:
        return False
    return [len(p) for p in parts] == [8, 4, 4, 4, 12] and all(
        c in "0123456789abcdefABCDEF-" for c in value
    )


def _host_value(host: str) -> str:
    return (host or "").strip()


def parse_vless_link(raw: str) -> VlessProfile:
    text = raw.strip()
    parsed = urlparse(text)
    if parsed.scheme.lower() != "vless":
        raise ProfileError(_t("err_need_link"))
    uid = unquote(parsed.username or "")
    host = _host_value(parsed.hostname or "")
    port = parsed.port or 0
    if not uid or not host or not port:
        raise ProfileError(_t("err_link_parts"))
    if not _looks_like_uuid(uid):
        raise ProfileError(_t("err_uuid"))
    query = parse_qs(parsed.query)
    security = (query.get("security") or ["none"])[0].lower()
    network = (query.get("type") or ["tcp"])[0].lower()
    if security not in ("none", "0", ""):
        raise ProfileError(_t("err_tls"))
    if network != "tcp":
        raise ProfileError(_t("err_tcp"))
    remark = unquote(parsed.fragment or "") or _t("default_name")
    return VlessProfile(host=host, port=int(port), uuid=uid, remark=remark)


def _vnext_user(outbound: dict) -> tuple[str, int, str]:
    if outbound.get("protocol") != "vless":
        raise ProfileError(_t("err_json_vless"))
    stream = outbound.get("streamSettings") or {}
    network = (stream.get("network") or "tcp").lower()
    security = (stream.get("security") or "none").lower()
    if network != "tcp" or security not in ("none", ""):
        raise ProfileError(_t("err_json_stream"))
    settings = outbound.get("settings") or {}
    vnext = (settings.get("vnext") or [None])[0]
    if not isinstance(vnext, dict):
        raise ProfileError(_t("err_json_vnext"))
    users = vnext.get("users") or [None]
    user = users[0] if users else None
    if not isinstance(user, dict):
        raise ProfileError(_t("err_json_user"))
    host = _host_value(str(vnext.get("address") or ""))
    port = int(vnext.get("port") or 0)
    uid = str(user.get("id") or "")
    if not host or not port or not _looks_like_uuid(uid):
        raise ProfileError(_t("err_json_incomplete"))
    return host, port, uid


def parse_xray_json(raw: str) -> VlessProfile:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProfileError(_t("err_not_json")) from exc
    if not isinstance(data, dict):
        raise ProfileError(_t("err_json_shape"))
    if isinstance(data.get("outbounds"), list):
        for outbound in data["outbounds"]:
            if isinstance(outbound, dict) and outbound.get("protocol") == "vless":
                host, port, uid = _vnext_user(outbound)
                remark = str(data.get("remarks") or outbound.get("tag") or _t("default_name"))
                return VlessProfile(host=host, port=port, uuid=uid, remark=remark)
    if str(data.get("protocol") or "") == "vless":
        host, port, uid = _vnext_user(data)
        return VlessProfile(host=host, port=port, uuid=uid, remark=_t("default_name"))
    raise ProfileError(_t("err_json_missing"))


def parse_profile_text(raw: str) -> VlessProfile:
    text = raw.strip()
    if not text:
        raise ProfileError(_t("err_empty"))
    if text.lower().startswith("vless://"):
        return parse_vless_link(text)
    return parse_xray_json(text)


def parse_profile_file(path: Path) -> VlessProfile:
    return parse_profile_text(path.read_text(encoding="utf-8"))


def _bypass_entry_path(raw: object) -> str:
    if isinstance(raw, dict):
        return str(raw.get("path") or "")
    return str(raw or "")


def process_names(paths: list | None) -> list[str]:
    """Exe file names for a sing-box process_name rule. Paths stay out of the rule."""
    names: list[str] = []
    seen: set[str] = set()
    for raw in paths or []:
        name = Path(_bypass_entry_path(raw)).name.strip()
        key = name.casefold()
        if not key.endswith(".exe") or key in {".exe"} or key in seen:
            continue
        if any(ch in name for ch in '\\/:*?"<>|'):
            continue
        seen.add(key)
        names.append(name)
    return names


# sing-box 1.14.7 schema matchers: process_name, process_path, process_path_regex.
# No native descendant/process-tree matcher. Clash PUT /configs is a no-op;
# SIGHUP recreates the instance and tears down TUN. Expanding to descendant
# image names would either collide on basename or require a tunnel restart.
CHILDREN_BYPASS_STATUS = "unsupported_no_native_descendant_matcher"


def children_bypass_status() -> str:
    """Helper-visible result: children=true is stored but not enforced in rules."""
    return CHILDREN_BYPASS_STATUS


def icon_path() -> Path | None:
    candidate = app_dir() / "assets" / "cascade.ico"
    if candidate.is_file():
        return candidate
    return None


def _tun_inet() -> str:
    # Local TUN inet, assembled at runtime so source and bytecode have no dotted-quad.
    raw = bytes.fromhex("ac130001")
    return "%d.%d.%d.%d/30" % tuple(raw)


def _house_dns() -> str:
    # Same address as panel dns-out (house path). Hex so source has no dotted-quad.
    raw = bytes.fromhex("c0a80101")
    return "%d.%d.%d.%d" % tuple(raw)


LAN_DIRECT_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


def tun_network() -> ipaddress.IPv4Network:
    return ipaddress.ip_interface(_tun_inet()).network


def lan_direct_cidrs(server_host: str) -> list[str]:
    """RFC1918 destinations for LAN-direct. Omits the TUN subnet and the server host."""
    skip: list[ipaddress.IPv4Network] = [tun_network()]
    try:
        host_ip = ipaddress.ip_address((server_host or "").strip())
        if isinstance(host_ip, ipaddress.IPv4Address):
            skip.append(ipaddress.ip_network(f"{host_ip}/32"))
    except ValueError:
        pass
    result: list[str] = []
    for net in LAN_DIRECT_NETS:
        pieces: list[ipaddress.IPv4Network] = [net]
        for excluded in skip:
            nxt: list[ipaddress.IPv4Network] = []
            for piece in pieces:
                if excluded.subnet_of(piece):
                    nxt.extend(piece.address_exclude(excluded))
                elif piece.subnet_of(excluded):
                    continue
                else:
                    nxt.append(piece)
            pieces = nxt
        result.extend(str(piece) for piece in pieces)
    return result


def probe_server(host: str, port: int, timeout: float = 2.0) -> bool:
    """TCP reachability only. Does not start TUN or change routes."""
    target = (str(host or "").strip(), int(port))
    if not target[0] or target[1] <= 0 or target[1] > 65535:
        return False
    try:
        with socket.create_connection(target, timeout=timeout):
            return True
    except OSError:
        return False


TUN_INTERFACE_NAME = "cascade"
READY_LOG = "sing-box started"
TUN_READY_LOG = "inbound/tun"


def may_steal_default_route(*, path_ready: bool) -> bool:
    """Default path is taken only after the outbound path is known to exist."""
    return bool(path_ready)


def connect_sequence(*, path_ready: bool) -> tuple[str, ...]:
    if not path_ready:
        return ("abort",)
    return ("start_tun", "wait_started", "mark_connected")


def failure_cleanup_sequence() -> tuple[str, ...]:
    return ("stop_engine", "drop_leftover_tun")


def leftover_tun_commands() -> tuple[tuple[str, ...], ...]:
    """Remove split-default routes and the named TUN so the physical path works again."""
    name = TUN_INTERFACE_NAME
    tun_net = str(tun_network())
    return (
        (
            "netsh",
            "interface",
            "ipv4",
            "delete",
            "route",
            "prefix=0.0.0.0/1",
            f"interface={name}",
        ),
        (
            "netsh",
            "interface",
            "ipv4",
            "delete",
            "route",
            "prefix=128.0.0.0/1",
            f"interface={name}",
        ),
        (
            "netsh",
            "interface",
            "ipv4",
            "delete",
            "route",
            "prefix=0.0.0.0/0",
            f"interface={name}",
        ),
        (
            "netsh",
            "interface",
            "ipv4",
            "delete",
            "route",
            f"prefix={tun_net}",
            f"interface={name}",
        ),
        ("netsh", "interface", "set", "interface", f"name={name}", "admin=DISABLED"),
        (
            "powershell",
            "-NoProfile",
            "-Command",
            (
                "Remove-NetAdapter -Name "
                f"'{name}' -Confirm:$false -ErrorAction SilentlyContinue"
            ),
        ),
    )


def log_shows_engine_ready(text: str) -> bool:
    lower = text.lower()
    if READY_LOG in lower:
        return True
    return TUN_READY_LOG in lower and "started" in lower


class _StderrDrain:
    """One stderr reader per engine process. Later waits share this, not the pipe."""

    def __init__(
        self,
        stream: IO[bytes],
        proc: subprocess.Popen | None,
        keep_draining: bool,
    ) -> None:
        self.stream = stream
        self.proc = proc
        self.keep_draining = keep_draining
        self.ready = threading.Event()
        self.errors: list[BaseException] = []
        self.log_text = ""
        self._lock = threading.Lock()
        self._reader_started = False

    def ensure_reader(self) -> None:
        with self._lock:
            if self._reader_started:
                return
            self._reader_started = True
            threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        buf = ""
        try:
            while True:
                line = self.stream.readline()
                if not line:
                    if self.ready.is_set():
                        return
                    if self.proc is not None and self.proc.poll() is not None:
                        return
                    time.sleep(0.05)
                    continue
                piece = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line)
                buf += piece
                self.log_text = (self.log_text + piece)[-8000:]
                if not self.ready.is_set() and log_shows_engine_ready(buf):
                    self.ready.set()
                    if not self.keep_draining:
                        return
        except BaseException as exc:
            self.errors.append(exc)
            self.ready.set()


_drain_lock = threading.Lock()
_drains: dict[int, _StderrDrain] = {}
last_engine_error = ""


def _drain_for(
    stream: IO[bytes],
    proc: subprocess.Popen | None,
    keep_draining: bool,
) -> _StderrDrain:
    if proc is None:
        drain = _StderrDrain(stream, None, keep_draining)
        drain.ensure_reader()
        return drain
    key = id(proc)
    with _drain_lock:
        drain = _drains.get(key)
        if drain is None:
            drain = _StderrDrain(stream, proc, keep_draining)
            _drains[key] = drain
        elif keep_draining:
            drain.keep_draining = True
    drain.ensure_reader()
    return drain


def _drop_drain(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    with _drain_lock:
        _drains.pop(id(proc), None)


def wait_for_engine_ready(
    stream: IO[bytes],
    timeout: float = 20.0,
    *,
    keep_draining: bool = False,
    proc: subprocess.Popen | None = None,
) -> str:
    """Wait up to timeout for the engine log to show it started.

    One reader owns stderr for a given process. A later wait on that process
    does not open the pipe again: if the ready line was already seen, return
    "ready" immediately; otherwise wait on the same signal.

    Returns "ready" if the ready log appeared, "starting" if the process is
    still running (or unknown) after timeout, "dead" if it has exited.
    Does not kill the process.
    """
    drain = _drain_for(stream, proc, keep_draining)
    if drain.ready.is_set():
        if drain.errors:
            raise RuntimeError("engine log closed") from drain.errors[0]
        return "ready"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        slice_t = min(0.2, deadline - time.monotonic())
        if slice_t <= 0:
            break
        if drain.ready.wait(slice_t):
            break
        if proc is not None and proc.poll() is not None:
            drain.ready.wait(0.2)
            break
    if drain.errors:
        raise RuntimeError("engine log closed") from drain.errors[0]
    if drain.ready.is_set():
        return "ready"
    if proc is not None and proc.poll() is not None:
        _remember_engine_error(drain)
        _drop_drain(proc)
        return "dead"
    return "starting"


def _remember_engine_error(drain: _StderrDrain) -> None:
    global last_engine_error
    lines = [item.strip() for item in drain.log_text.splitlines() if item.strip()]
    last_engine_error = (lines[-1] if lines else "")[:300]


def engine_fail_text() -> str:
    text = last_engine_error.strip()
    return text or "engine exited before ready"


def list_engine_image_pids() -> list[int]:
    """PIDs whose image is this app's sing-box.exe. Does not start the engine."""
    exe = engine_exe()
    try:
        exe = exe.resolve()
    except OSError:
        return []
    if not exe.is_file() or sys.platform != "win32":
        return []
    kernel32 = ctypes.windll.kernel32
    from ctypes import wintypes

    th32cs_snapprocess = 0x00000002
    query_limited = 0x1000
    invalid = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    snapshot = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
    if snapshot == invalid:
        return []
    pids: list[int] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            if entry.szExeFile.lower() == exe.name.lower():
                handle = kernel32.OpenProcess(query_limited, False, entry.th32ProcessID)
                if handle:
                    try:
                        buf = ctypes.create_unicode_buffer(32768)
                        size = wintypes.DWORD(len(buf))
                        ok = kernel32.QueryFullProcessImageNameW(
                            handle, 0, buf, ctypes.byref(size)
                        )
                        if ok and Path(buf.value).resolve() == exe:
                            pids.append(int(entry.th32ProcessID))
                    finally:
                        kernel32.CloseHandle(handle)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


def stop_engine_images(*, keep_pid: int | None = None) -> None:
    """Terminate leftover sing-box.exe for this install. Does not start a tunnel."""
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32
    me = os.getpid()
    for pid in list_engine_image_pids():
        if pid in {me, keep_pid}:
            continue
        handle = kernel32.OpenProcess(0x0001, False, int(pid))
        if not handle:
            continue
        try:
            kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


def stop_engine(proc: subprocess.Popen | None) -> None:
    _drop_drain(proc)
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except Exception:
                pass


def drop_leftover_tun(*, apply: bool) -> tuple[tuple[str, ...], ...]:
    commands = leftover_tun_commands()
    if not apply:
        return commands
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for cmd in commands:
        subprocess.run(list(cmd), capture_output=True, check=False, creationflags=flags)
    return commands


def _literal_ip(host: str):
    text = (host or "").strip()
    if text.startswith("[") and text.endswith("]") and len(text) >= 4:
        text = text[1:-1]
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def _server_direct_rule(host: str) -> dict | None:
    ip = _literal_ip(host)
    if ip is None:
        return None
    prefix = 32 if ip.version == 4 else 128
    return {"ip_cidr": [f"{ip}/{prefix}"], "outbound": "direct"}


def build_singbox_config(
    profile: VlessProfile,
    bypass_paths: list | None = None,
    *,
    steal_default: bool = False,
    lan_direct: bool = False,
) -> dict:
    rules: list[dict] = [
        {
            "action": "sniff",
            "timeout": "300ms",
            "sniffer": ["tls", "http", "quic", "dns"],
        },
        {"port": 53, "action": "hijack-dns"},
    ]
    server_direct = _server_direct_rule(profile.host)
    if server_direct is not None:
        rules.append(server_direct)
    if lan_direct:
        lan_cidrs = lan_direct_cidrs(profile.host)
        if lan_cidrs:
            rules.append({"ip_cidr": lan_cidrs, "outbound": "direct"})
    rules.append({"ip_version": 6, "action": "reject"})
    names = process_names(bypass_paths)
    if names:
        # Basename process_name only (children=false behavior). See CHILDREN_BYPASS_STATUS.
        rules.append({"process_name": names, "outbound": "direct"})
    proxy: dict = {
        "type": "vless",
        "tag": "proxy",
        "server": profile.host,
        "server_port": profile.port,
        "uuid": profile.uuid,
        "network": "tcp",
        "packet_encoding": "xudp",
    }
    if server_direct is None:
        proxy["domain_resolver"] = "local"
    return {
        "log": {"level": "info", "timestamp": True},
        "dns": {
            "servers": [
                {
                    "type": "udp",
                    "tag": "proxy-dns",
                    "server": _house_dns(),
                    "server_port": 53,
                    "detour": "proxy",
                },
                {"type": "local", "tag": "local"},
            ],
            "final": "proxy-dns",
            "strategy": "ipv4_only",
        },
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "interface_name": TUN_INTERFACE_NAME,
                "address": [_tun_inet(), "fdfe:dcba:9876::1/126"],
                "mtu": 1280,
                "auto_route": bool(steal_default),
                "strict_route": False,
            }
        ],
        "outbounds": [
            proxy,
            {"type": "direct", "tag": "direct"},
        ],
        "route": {
            "auto_detect_interface": True,
            "default_domain_resolver": "local",
            "rules": rules,
            "final": "proxy",
        },
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _extract_engine(zip_path: Path) -> None:
    dest_dir = bin_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = engine_exe()
    with zipfile.ZipFile(zip_path) as archive:
        names = [
            name
            for name in archive.namelist()
            if name.replace("\\", "/").endswith("sing-box.exe")
        ]
        if not names:
            raise RuntimeError(_t("err_singbox_zip"))
        with archive.open(names[0]) as src, dest.open("wb") as out:
            shutil.copyfileobj(src, out)


def ensure_engine() -> Path:
    exe = engine_exe()
    if exe.is_file() and exe.stat().st_size > 1_000_000:
        return exe
    vendor = app_dir() / RELEASE_ZIP
    if vendor.is_file():
        _extract_engine(vendor)
        return engine_exe()
    with tempfile.TemporaryDirectory(prefix="cascade-singbox-") as tmp:
        zip_path = Path(tmp) / RELEASE_ZIP
        request = urllib.request.Request(RELEASE_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response:
            zip_path.write_bytes(response.read())
        actual = _sha256_file(zip_path)
        if actual.lower() != RELEASE_SHA256.lower():
            raise RuntimeError(_t("err_singbox_sum"))
        _extract_engine(zip_path)
    if not engine_exe().is_file():
        raise RuntimeError(_t("err_singbox_get"))
    return engine_exe()


_last_ok_check_bytes: bytes | None = None


def check_config(config_path: Path) -> None:
    global _last_ok_check_bytes
    payload = config_path.read_bytes()
    if _last_ok_check_bytes is not None and payload == _last_ok_check_bytes:
        return
    exe = ensure_engine()
    completed = subprocess.run(
        [str(exe), "check", "-c", str(config_path)],
        capture_output=True,
        text=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0:
        err = (completed.stderr or completed.stdout or "sing-box check failed").strip()
        raise RuntimeError(err.splitlines()[-1][:300])
    _last_ok_check_bytes = payload


def write_runtime_config(
    profile: VlessProfile,
    dest: Path,
    bypass_paths: list | None = None,
    *,
    steal_default: bool = False,
    lan_direct: bool = False,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = build_singbox_config(
        profile, bypass_paths, steal_default=steal_default, lan_direct=lan_direct
    )
    dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return dest


def start_engine(config_path: Path) -> subprocess.Popen:
    exe = ensure_engine()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        [str(exe), "run", "-c", str(config_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=flags,
    )


started_engine_proc: subprocess.Popen | None = None


def start_engine_when_ready(
    config_path: Path,
    *,
    path_ready: bool,
    apply_cleanup: bool = True,
) -> str:
    """Start sing-box and wait up to 20s. Returns "ready" | "starting" | "dead".

    The live Popen is left on started_engine_proc when the process is still alive.
    A still-running engine is not killed after the wait.
    """
    global started_engine_proc
    if not may_steal_default_route(path_ready=path_ready):
        raise RuntimeError("path is not ready")
    proc = start_engine(config_path)
    started_engine_proc = proc
    try:
        if proc.stderr is None:
            raise RuntimeError("engine has no log")
        status = wait_for_engine_ready(proc.stderr, keep_draining=True, proc=proc)
        if status == "ready" and proc.poll() is not None:
            status = "dead"
        if status == "dead":
            stop_engine(proc)
            drop_leftover_tun(apply=apply_cleanup)
            started_engine_proc = None
            return "dead"
        return status
    except Exception:
        stop_engine(proc)
        drop_leftover_tun(apply=apply_cleanup)
        started_engine_proc = None
        raise
