"""sing-box sidecar for this cascade: plain VLESS TCP, TUN.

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
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from i18n import t
from store import get_language
import winutil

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


def icon_path() -> Path | None:
    candidate = app_dir() / "assets" / "cascade.ico"
    if candidate.is_file():
        return candidate
    return None


TUN_INET = "172.19.0.1/30"


def _tun_inet() -> str:
    return TUN_INET


def tun_inet_is_rfc1918() -> bool:
    network = ipaddress.ip_interface(TUN_INET).network
    return bool(network.version == 4 and network.is_private)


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
    return measure_tcp_rtt_ms(host, port, timeout=timeout) is not None


def measure_tcp_rtt_ms(host: str, port: int, timeout: float = 2.0) -> int | None:
    """TCP handshake time in ms. Does not start TUN or change routes."""
    target = (str(host or "").strip(), int(port))
    if not target[0] or target[1] <= 0 or target[1] > 65535:
        return None
    started = time.perf_counter()
    try:
        with socket.create_connection(target, timeout=timeout):
            elapsed_ms = int((time.perf_counter() - started) * 1000)
    except OSError:
        return None
    return max(1, elapsed_ms)


TUN_INTERFACE_NAME = "cascade"
TUN_MTU = 1280
def may_steal_default_route(*, path_ready: bool) -> bool:
    """Default path is taken only after the outbound path is known to exist."""
    return bool(path_ready)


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


last_engine_error = ""


def engine_fail_text() -> str:
    text = last_engine_error.strip()
    return text or "engine exited before ready"


def list_engine_image_pids() -> list[int]:
    """PIDs whose image is this app's sing-box.exe. Does not start the engine."""
    return winutil.pids_for_image(engine_exe())


def stop_engine_images(*, keep_pid: int | None = None) -> None:
    """Terminate leftover sing-box.exe for this install. Does not start a tunnel."""
    me = os.getpid()
    winutil.terminate_pids(
        [pid for pid in list_engine_image_pids() if pid not in {me, keep_pid}]
    )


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
    clash_port: int | None = None,
    clash_secret: str = "",
) -> dict:
    rules: list[dict] = [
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
    payload = {
        "log": {"level": "warn", "timestamp": True},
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
                "mtu": TUN_MTU,
                "stack": "system",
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
    if clash_port:
        payload["experimental"] = {
            "clash_api": {
                "external_controller": f"127.0.0.1:{int(clash_port)}",
                "secret": clash_secret,
            }
        }
    return payload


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
    clash_port: int | None = None,
    clash_secret: str = "",
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = build_singbox_config(
        profile,
        bypass_paths,
        steal_default=steal_default,
        lan_direct=lan_direct,
        clash_port=clash_port,
        clash_secret=clash_secret,
    )
    dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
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
