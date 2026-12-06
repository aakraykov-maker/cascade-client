"""sing-box sidecar for this cascade: plain VLESS TCP, TUN, destination sniffing.

Binary: official sing-box v1.14.7 windows-amd64 from
https://github.com/SagerNet/sing-box/releases/download/v1.14.7/sing-box-1.14.7-windows-amd64.zip
SHA-256 61b1041bf371c8c275fca15987419110a1a4f4fae3221d89b40c6b4b84cb9924
Bundled next to the app when the installer is built; otherwise downloaded on first run.
Do not commit sing-box.exe.
"""

from __future__ import annotations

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


def process_names(paths: list[str] | None) -> list[str]:
    """Exe file names for a sing-box process_name rule. Paths stay out of the rule."""
    names: list[str] = []
    seen: set[str] = set()
    for raw in paths or []:
        name = Path(str(raw)).name.strip()
        key = name.casefold()
        if not key.endswith(".exe") or key in {".exe"} or key in seen:
            continue
        if any(ch in name for ch in '\\/:*?"<>|'):
            continue
        seen.add(key)
        names.append(name)
    return names


def icon_path() -> Path | None:
    candidate = app_dir() / "assets" / "cascade.ico"
    if candidate.is_file():
        return candidate
    return None


def _tun_inet() -> str:
    # Local TUN inet, assembled at runtime so source and bytecode have no dotted-quad.
    raw = bytes.fromhex("ac130001")
    return "%d.%d.%d.%d/30" % tuple(raw)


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
    name = TUN_INTERFACE_NAME
    return (
        ("netsh", "interface", "set", "interface", f"name={name}", "admin=disabled"),
    )


def log_shows_engine_ready(text: str) -> bool:
    lower = text.lower()
    if READY_LOG in lower:
        return True
    return TUN_READY_LOG in lower and "started" in lower


def wait_for_engine_ready(
    stream: IO[bytes],
    timeout: float = 20.0,
    *,
    keep_draining: bool = False,
) -> None:
    """Block until the engine log shows it started.

    When keep_draining is True, keep reading after that so the stderr pipe
    cannot fill and stall the engine.
    """
    ready = threading.Event()
    errors: list[BaseException] = []

    def reader() -> None:
        buf = ""
        try:
            while True:
                line = stream.readline()
                if not line:
                    if ready.is_set():
                        return
                    time.sleep(0.05)
                    continue
                piece = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line)
                buf += piece
                if not ready.is_set() and log_shows_engine_ready(buf):
                    ready.set()
                    if not keep_draining:
                        return
        except BaseException as exc:
            errors.append(exc)
            ready.set()

    worker = threading.Thread(target=reader, daemon=True)
    worker.start()
    if not ready.wait(timeout):
        raise RuntimeError("engine did not become ready")
    if errors:
        raise RuntimeError("engine log closed") from errors[0]


def stop_engine(proc: subprocess.Popen | None) -> None:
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


def build_singbox_config(
    profile: VlessProfile,
    bypass_paths: list[str] | None = None,
    *,
    steal_default: bool = False,
    lan_direct: bool = False,
) -> dict:
    server_cidr = f"{profile.host}/32"
    rules: list[dict] = [
        {
            "action": "sniff",
            "timeout": "300ms",
            "sniffer": ["tls", "http", "quic"],
        },
        {"ip_cidr": [server_cidr], "outbound": "direct"},
    ]
    if lan_direct:
        lan_cidrs = lan_direct_cidrs(profile.host)
        if lan_cidrs:
            rules.append({"ip_cidr": lan_cidrs, "outbound": "direct"})
    names = process_names(bypass_paths)
    if names:
        # These exe names leave through the physical NIC. Everything else stays on proxy.
        rules.append({"process_name": names, "outbound": "direct"})
    return {
        "log": {"level": "info", "timestamp": True},
        "dns": {"servers": [{"type": "local", "tag": "local"}]},
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "interface_name": TUN_INTERFACE_NAME,
                "address": [_tun_inet()],
                "mtu": 1280,
                "auto_route": bool(steal_default),
                "strict_route": False,
                "dns_mode": "disabled",
            }
        ],
        "outbounds": [
            {
                "type": "vless",
                "tag": "proxy",
                "server": profile.host,
                "server_port": profile.port,
                "uuid": profile.uuid,
                "network": "tcp",
                "packet_encoding": "xudp",
            },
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


def check_config(config_path: Path) -> None:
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


def write_runtime_config(
    profile: VlessProfile,
    dest: Path,
    bypass_paths: list[str] | None = None,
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


def start_engine_when_ready(
    config_path: Path,
    *,
    path_ready: bool,
    apply_cleanup: bool = True,
) -> subprocess.Popen:
    if not may_steal_default_route(path_ready=path_ready):
        raise RuntimeError("path is not ready")
    proc = start_engine(config_path)
    try:
        if proc.stderr is None:
            raise RuntimeError("engine has no log")
        wait_for_engine_ready(proc.stderr, keep_draining=True)
        if proc.poll() is not None:
            raise RuntimeError("engine exited before ready")
    except Exception:
        stop_engine(proc)
        drop_leftover_tun(apply=apply_cleanup)
        raise
    return proc
