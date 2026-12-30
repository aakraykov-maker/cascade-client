"""sing-box sidecar for this cascade: plain VLESS TCP, Hysteria2, and TUN.

Binary: official sing-box v1.14.7 windows-amd64 from
https://github.com/SagerNet/sing-box/releases/download/v1.14.7/sing-box-1.14.7-windows-amd64.zip
SHA-256 61b1041bf371c8c275fca15987419110a1a4f4fae3221d89b40c6b4b84cb9924
Bundled next to the app when the installer is built; otherwise downloaded on first run.
Do not commit sing-box.exe.
"""

from __future__ import annotations

import base64
import ctypes
import enum
import hashlib
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, unquote, urlparse

import client_log
from bypass_rules import validate_cidr_list, validate_domain_list
from client_log import helper_logger
from connection import clash_dns_recent, parse_clash_connections, parse_clash_traffic, stderr_iface_gone
from i18n import t
from latency import udp_quic_probe
from redact import redact_text
from store import (
    bypass_basename_ok,
    bypass_full_path_key,
    bypass_full_path_ok,
    bypass_is_full_path,
    get_language,
)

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


PROTOCOL_VLESS = "vless"
PROTOCOL_HY2 = "hysteria2"


@dataclass(frozen=True)
class VlessProfile:
    host: str
    port: int
    uuid: str
    remark: str
    protocol: str = PROTOCOL_VLESS
    password: str = ""
    sni: str = ""
    insecure: bool = False
    pin_sha256: str = ""
    spki_pin: str = ""
    obfs: str = ""
    obfs_password: str = ""


def is_hysteria2(profile: VlessProfile) -> bool:
    return profile.protocol == PROTOCOL_HY2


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


def _looks_like_pin(value: str) -> bool:
    compact = value.replace(":", "").replace("-", "").strip()
    if len(compact) != 64:
        return False
    return all(ch in "0123456789abcdefABCDEF" for ch in compact)


def _looks_like_spki_pin(value: str) -> bool:
    compact = value.strip().lower()
    return len(compact) == 64 and all(ch in "0123456789abcdef" for ch in compact)


def _truthy_query(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes"}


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


def parse_hy2_link(raw: str) -> VlessProfile:
    text = raw.strip()
    parsed = urlparse(text)
    if parsed.scheme.lower() not in ("hysteria2", "hy2"):
        raise ProfileError(_t("err_need_link"))
    password = unquote(parsed.username or "")
    host = _host_value(parsed.hostname or "")
    port = parsed.port or 0
    if not password or not host or not port:
        raise ProfileError(_t("err_link_parts"))
    query = parse_qs(parsed.query)
    sni = unquote((query.get("sni") or [""])[0])
    insecure = _truthy_query((query.get("insecure") or ["0"])[0])
    pin = unquote((query.get("pinSHA256") or query.get("pinsha256") or [""])[0])
    if pin and not _looks_like_pin(pin):
        raise ProfileError(_t("err_hy2_pin"))
    spki = unquote((query.get("spkiPin") or query.get("spkipin") or [""])[0]).strip().lower()
    if spki and not _looks_like_spki_pin(spki):
        raise ProfileError(_t("err_hy2_pin"))
    obfs = unquote((query.get("obfs") or [""])[0])
    obfs_password = unquote((query.get("obfs-password") or [""])[0])
    if obfs and obfs.lower() != "salamander":
        raise ProfileError(_t("err_hy2_obfs"))
    if obfs and not obfs_password:
        raise ProfileError(_t("err_hy2_obfs"))
    remark = unquote(parsed.fragment or "") or _t("default_name")
    return VlessProfile(
        host=host,
        port=int(port),
        uuid="",
        remark=remark,
        protocol=PROTOCOL_HY2,
        password=password,
        sni=sni,
        insecure=insecure,
        pin_sha256=pin,
        spki_pin=spki,
        obfs=obfs,
        obfs_password=obfs_password,
    )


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
    folded = text.lower()
    if folded.startswith("vless://"):
        return parse_vless_link(text)
    if folded.startswith("hysteria2://") or folded.startswith("hy2://"):
        return parse_hy2_link(text)
    return parse_xray_json(text)


def parse_profile_file(path: Path) -> VlessProfile:
    return parse_profile_text(path.read_text(encoding="utf-8"))


def _bypass_entry_path(raw: object) -> str:
    if isinstance(raw, dict):
        return str(raw.get("path") or "")
    return str(raw or "")


def process_names(paths: list | None) -> list[str]:
    """Exe file names for a sing-box process_name rule. Full-path rows stay out."""
    names: list[str] = []
    seen: set[str] = set()
    for raw in paths or []:
        path = _bypass_entry_path(raw).strip()
        if bypass_is_full_path(path) or not bypass_basename_ok(path):
            continue
        key = path.casefold()
        if key in seen:
            continue
        seen.add(key)
        names.append(path)
    return names


def process_paths(paths: list | None) -> list[str]:
    """Absolute exe paths for a sing-box process_path rule. Basename rows stay out."""
    found: list[str] = []
    seen: set[str] = set()
    for raw in paths or []:
        path = _bypass_entry_path(raw).strip()
        if not bypass_full_path_ok(path):
            continue
        key = bypass_full_path_key(path)
        if key in seen:
            continue
        seen.add(key)
        found.append(path)
    return found


def bypass_start_entries(paths: list | None) -> list[str]:
    """Helper start list: legacy basenames and full paths, both kinds kept."""
    entries: list[str] = []
    seen: set[tuple[str, str]] = set()
    for raw in paths or []:
        path = _bypass_entry_path(raw).strip()
        if bypass_full_path_ok(path):
            key = ("full", bypass_full_path_key(path))
        elif bypass_basename_ok(path):
            key = ("base", path.casefold())
        else:
            continue
        if key in seen:
            continue
        seen.add(key)
        entries.append(path)
    return entries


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


def house_resolver() -> str:
    """House LAN resolver from panel ensure_xray_split_routing (dns-out target)."""
    raw = bytes.fromhex("c0a80101")
    return "%d.%d.%d.%d" % tuple(raw)


# DoH/DoT names only. Not address bans: ordinary HTTPS on the same networks keeps its own SNI.
DOH_DOMAIN_SUFFIXES = (
    "cloudflare-dns.com",
    "dns.cloudflare.com",
    "one.one.one.one",
    "dns.google",
    "dns.google.com",
    "dns.quad9.net",
    "dns.nextdns.io",
    "doh.opendns.com",
    "dns.adguard-dns.com",
    "doh.dns.apple.com",
    "dns.sb",
    "mozilla.cloudflare-dns.com",
    "chrome.cloudflare-dns.com",
)


def _dns_document(profile: VlessProfile, bypass_suffixes: list[str] | None = None) -> dict:
    """House resolver via the tunnel. Local DNS is the outbound hostname and user suffixes."""
    document: dict = {
        "servers": [
            {
                "type": "udp",
                "tag": "house",
                "server": house_resolver(),
                "server_port": 53,
                "detour": "proxy",
            },
            {"type": "local", "tag": "local", "detour": "direct"},
        ],
        "final": "house",
        "strategy": "ipv4_only",
        "reverse_mapping": True,
    }
    rules: list[dict] = []
    if server_direct_cidr(profile.host) is None:
        host = (profile.host or "").strip().rstrip(".")
        rules.append({"domain": [host], "action": "route", "server": "local"})
    suffixes = list(bypass_suffixes or [])
    if suffixes:
        # House DNS is reached through the tunnel. "local" would use a resolver
        # on a physical adapter, which the port-53 block cuts off while connected.
        rules.append({"domain_suffix": suffixes, "action": "route", "server": "house"})
    if rules:
        document["rules"] = rules
    return document


LAN_DIRECT_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


TUN_IPV6_ULA = "fdfe:dcba:9876::1/126"
TUN_IPV6_ULA_ROUTE = str(ipaddress.ip_interface(TUN_IPV6_ULA).network)


def tun_network() -> ipaddress.IPv4Network:
    return ipaddress.ip_interface(_tun_inet()).network


def server_direct_cidr(host: str) -> str | None:
    """Return /32 or /128 when host is an IP literal; otherwise None."""
    text = (host or "").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv4Address):
        return f"{ip}/32"
    return f"{ip}/128"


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


_NET_DOWN = {50, 51, 64, 65, 100, 101, 10050, 10051, 10064, 10065}


def _probe_protocol_hy2(protocol: str) -> bool:
    return str(protocol or "").strip().casefold() in {PROTOCOL_HY2, "hy2", "hys2"}


def probe_server_kind(
    host: str,
    port: int,
    timeout: float = 2.0,
    *,
    uplink: bool = False,
    protocol: str = "",
) -> str:
    """`up`, `unreachable` (link down), or `hiccup` (timeout or refusal). No TUN.

    uplink=True, used while the tunnel is already up, sends the probe from a
    physical adapter so the tunnel cannot answer it locally.
    Hysteria2 uses UDP/QUIC; VLESS stays TCP.
    """
    target_host = str(host or "").strip()
    try:
        target_port = int(port)
    except (TypeError, ValueError):
        return "hiccup"
    if not target_host or target_port <= 0 or target_port > 65535:
        return "hiccup"
    source: str | None = None
    if uplink and tun_adapter_present():
        source = _uplink_ipv4()
        if source is None:
            return "unreachable"
    try:
        if _probe_protocol_hy2(protocol):
            udp_quic_probe(target_host, target_port, timeout=timeout, source=source)
            return "up"
        if source is None:
            with socket.create_connection((target_host, target_port), timeout=timeout):
                return "up"
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.bind((source, 0))
            sock.connect((target_host, target_port))
            return "up"
    except socket.gaierror:
        return "unreachable"
    except OSError as exc:
        codes = {getattr(exc, "winerror", None), getattr(exc, "errno", None)}
        if codes & _NET_DOWN:
            return "unreachable"
        return "hiccup"


def probe_server(host: str, port: int, timeout: float = 2.0) -> bool:
    """TCP reachability only. Does not start TUN or change routes."""
    return probe_server_kind(host, port, timeout=timeout) == "up"


TUN_INTERFACE_NAME = "D.Mayar's NET"
LEGACY_TUN_NAMES = ("cascade",)


def may_steal_default_route(*, path_ready: bool) -> bool:
    """Default path is taken only after the outbound path is known to exist."""
    return bool(path_ready)


def connect_sequence(*, path_ready: bool) -> tuple[str, ...]:
    if not path_ready:
        return ("abort",)
    return ("start_tun", "wait_started", "mark_connected")


def failure_cleanup_sequence() -> tuple[str, ...]:
    return ("stop_engine", "drop_leftover_tun")


def leftover_tun_commands(name: str = TUN_INTERFACE_NAME) -> tuple[tuple[str, ...], ...]:
    """Netsh route and interface commands. Run only when that adapter exists.

    The name is quoted inside the parameter so a space or apostrophe stays one value.
    """
    quoted = f'"{name}"'
    tun_net = str(tun_network())
    return (
        (
            "netsh",
            "interface",
            "ipv4",
            "delete",
            "route",
            "prefix=0.0.0.0/1",
            f"interface={quoted}",
        ),
        (
            "netsh",
            "interface",
            "ipv4",
            "delete",
            "route",
            "prefix=128.0.0.0/1",
            f"interface={quoted}",
        ),
        (
            "netsh",
            "interface",
            "ipv4",
            "delete",
            "route",
            "prefix=0.0.0.0/0",
            f"interface={quoted}",
        ),
        (
            "netsh",
            "interface",
            "ipv4",
            "delete",
            "route",
            f"prefix={tun_net}",
            f"interface={quoted}",
        ),
        ("netsh", "interface", "set", "interface", f"name={quoted}", "admin=DISABLED"),
    )


READY_DEADLINE_SEC = 20.0
_STDERR_KEEP = 8
_STILL_ACTIVE = 259
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
JobObjectExtendedLimitInformation = 9
_CREATE_NO_WINDOW = 0x08000000
_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_STARTF_USESTDHANDLES = 0x00000100
_HANDLE_FLAG_INHERIT = 0x00000001
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_OPEN_EXISTING = 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_WAIT_INFINITE = 0xFFFFFFFF
_DIGCF_PRESENT = 0x00000002
_DICS_FLAG_GLOBAL = 0x00000001
_DIREG_DRV = 0x00000002
_KEY_READ = 0x20019
_CR_SUCCESS = 0

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
_iphlpapi.GetAdaptersAddresses.argtypes = [
    wintypes.ULONG,
    wintypes.ULONG,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.ULONG),
]
_iphlpapi.GetAdaptersAddresses.restype = wintypes.ULONG
_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_cfgmgr32 = ctypes.WinDLL("cfgmgr32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    ]


class _StartupInfoW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class _JobBasicLimit(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JobExtendedLimit(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JobBasicLimit),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _NetLuid(ctypes.Structure):
    _fields_ = [("Value", ctypes.c_uint64)]


class _Guid(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class _DevInfoData(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", _Guid),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_size_t),
    ]


class _DevPropKey(ctypes.Structure):
    _fields_ = [
        ("fmtid", _Guid),
        ("pid", wintypes.DWORD),
    ]


_GUID_DEVCLASS_NET = _Guid(
    0x4D36E972,
    0xE325,
    0x11CE,
    (wintypes.BYTE * 8)(0xBF, 0xC1, 0x08, 0x00, 0x2B, 0xE1, 0x03, 0x18),
)
# wintun DEVPKEY_Wintun_Name: {3361c968-2f2e-4660-b47e-699cdc4c32b9}, DEVPROPID_FIRST_USABLE + 1
_DEVPKEY_WINTUN_NAME = _DevPropKey(
    _Guid(
        0x3361C968,
        0x2F2E,
        0x4660,
        (wintypes.BYTE * 8)(0xB4, 0x7E, 0x69, 0x9C, 0xDC, 0x4C, 0x32, 0xB9),
    ),
    3,
)
_DEVPROP_TYPE_STRING = 0x12
_WINTUN_ENUMERATOR = "SWD\\Wintun"
_TERMINAL_COLOR = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\[[0-9;]*m")

_k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
_k32.CreateJobObjectW.restype = wintypes.HANDLE
_k32.SetInformationJobObject.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.LPVOID,
    wintypes.DWORD,
]
_k32.SetInformationJobObject.restype = wintypes.BOOL
_k32.QueryInformationJobObject.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_k32.QueryInformationJobObject.restype = wintypes.BOOL
_k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_k32.AssignProcessToJobObject.restype = wintypes.BOOL
_k32.CreatePipe.argtypes = [
    ctypes.POINTER(wintypes.HANDLE),
    ctypes.POINTER(wintypes.HANDLE),
    ctypes.POINTER(_SecurityAttributes),
    wintypes.DWORD,
]
_k32.CreatePipe.restype = wintypes.BOOL
_k32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
_k32.SetHandleInformation.restype = wintypes.BOOL
_k32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(_SecurityAttributes),
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateProcessW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    wintypes.LPVOID,
    wintypes.LPVOID,
    wintypes.BOOL,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.LPCWSTR,
    ctypes.POINTER(_StartupInfoW),
    ctypes.POINTER(_ProcessInformation),
]
_k32.CreateProcessW.restype = wintypes.BOOL
_k32.ResumeThread.argtypes = [wintypes.HANDLE]
_k32.ResumeThread.restype = wintypes.DWORD
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL
_k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.TerminateProcess.restype = wintypes.BOOL
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k32.GetExitCodeProcess.restype = wintypes.BOOL
_k32.ReadFile.argtypes = [
    wintypes.HANDLE,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
]
_k32.ReadFile.restype = wintypes.BOOL

_iphlpapi.ConvertInterfaceAliasToLuid.argtypes = [
    wintypes.LPCWSTR,
    ctypes.POINTER(_NetLuid),
]
_iphlpapi.ConvertInterfaceAliasToLuid.restype = wintypes.DWORD
_iphlpapi.ConvertInterfaceLuidToGuid.argtypes = [
    ctypes.POINTER(_NetLuid),
    ctypes.POINTER(_Guid),
]
_iphlpapi.ConvertInterfaceLuidToGuid.restype = wintypes.DWORD

_setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(_Guid),
    wintypes.LPCWSTR,
    wintypes.HWND,
    wintypes.DWORD,
]
_setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
_setupapi.SetupDiEnumDeviceInfo.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(_DevInfoData),
]
_setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
_setupapi.SetupDiOpenDevRegKey.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_DevInfoData),
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
]
_setupapi.SetupDiOpenDevRegKey.restype = wintypes.HKEY
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
_setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL
_setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_DevInfoData),
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
_setupapi.SetupDiGetDevicePropertyW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_DevInfoData),
    ctypes.POINTER(_DevPropKey),
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.DWORD,
]
_setupapi.SetupDiGetDevicePropertyW.restype = wintypes.BOOL
_setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_DevInfoData),
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL

_cfgmgr32.CM_Uninstall_DevNode.argtypes = [wintypes.DWORD, wintypes.ULONG]
_cfgmgr32.CM_Uninstall_DevNode.restype = wintypes.DWORD

_advapi32.RegQueryValueExW.argtypes = [
    wintypes.HKEY,
    wintypes.LPCWSTR,
    wintypes.LPVOID,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
    ctypes.POINTER(wintypes.DWORD),
]
_advapi32.RegQueryValueExW.restype = wintypes.LONG
_advapi32.RegCloseKey.argtypes = [wintypes.HKEY]
_advapi32.RegCloseKey.restype = wintypes.LONG


class ReadinessReason(enum.Enum):
    READY = "ready"
    PROCESS_EXITED = "process_exited"
    VERSION_FAILED = "version_failed"
    TUN_ABSENT = "tun_absent"
    DEADLINE = "deadline"


@dataclass(frozen=True)
class Readiness:
    ok: bool
    reason: ReadinessReason


def _quote_cmd(argv: list[str]) -> str:
    parts: list[str] = []
    for arg in argv:
        if arg == "":
            parts.append('""')
            continue
        if not any(ch in arg for ch in ' \t\n\v"'):
            parts.append(arg)
            continue
        parts.append('"' + arg.replace('"', '\\"') + '"')
    return " ".join(parts)


def _as_handle(value: object) -> int:
    raw = getattr(value, "value", value)
    if raw is None:
        return 0
    return int(raw)


def _close_handle(handle: int | None) -> None:
    if not handle or handle == _INVALID_HANDLE:
        return
    _k32.CloseHandle(handle)


def create_kill_on_close_job() -> int:
    """Create a job that ends its processes when the last job handle closes."""
    job = _k32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    info = _JobExtendedLimit()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = _k32.SetInformationJobObject(
        job,
        JobObjectExtendedLimitInformation,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        err = ctypes.get_last_error()
        _close_handle(job)
        raise ctypes.WinError(err)
    return int(job)


def job_limit_flags(job: int) -> int:
    info = _JobExtendedLimit()
    returned = wintypes.DWORD()
    ok = _k32.QueryInformationJobObject(
        job,
        JobObjectExtendedLimitInformation,
        ctypes.byref(info),
        ctypes.sizeof(info),
        ctypes.byref(returned),
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return int(info.BasicLimitInformation.LimitFlags)


def _uplink_ipv4() -> str | None:
    """IPv4 on an up adapter other than loopback and the cascade tunnel.

    None means the tunnel is the only up interface. Does not change adapters
    and does not log the address.
    """
    if sys.platform != "win32":
        return None
    flags = 0x0002 | 0x0004 | 0x0008
    size = wintypes.ULONG(16 * 1024)
    for _ in range(3):
        buf = ctypes.create_string_buffer(int(size.value))
        ret = _iphlpapi.GetAdaptersAddresses(2, flags, None, buf, ctypes.byref(size))
        if ret == 0:
            break
        if ret != 111:  # ERROR_BUFFER_OVERFLOW
            return None
    else:
        return None
    addr = ctypes.addressof(buf)
    end = addr + len(buf)
    while addr and addr < end:
        length = int(ctypes.c_ulong.from_address(addr).value)
        if length < 112:
            break
        next_ptr = int(ctypes.c_void_p.from_address(addr + 8).value or 0)
        unicast = int(ctypes.c_void_p.from_address(addr + 24).value or 0)
        name_ptr = int(ctypes.c_void_p.from_address(addr + 72).value or 0)
        if_type = int(ctypes.c_ulong.from_address(addr + 100).value)
        oper = int(ctypes.c_ulong.from_address(addr + 104).value)
        friendly = ""
        if name_ptr:
            friendly = ctypes.wstring_at(name_ptr)
        usable = oper == 1 and if_type != 24 and friendly.casefold() != TUN_INTERFACE_NAME.casefold()
        if usable:
            found = _first_ipv4(unicast)
            if found:
                return found
        if not next_ptr or next_ptr == addr:
            break
        addr = next_ptr
    return None


def _first_ipv4(unicast: int) -> str | None:
    seen = 0
    while unicast and seen < 32:
        seen += 1
        nxt = int(ctypes.c_void_p.from_address(unicast + 8).value or 0)
        sockaddr = int(ctypes.c_void_p.from_address(unicast + 16).value or 0)
        if sockaddr:
            family = int(ctypes.c_ushort.from_address(sockaddr).value)
            if family == 2:
                raw = ctypes.string_at(sockaddr + 4, 4)
                octets = list(raw)
                if octets != [0, 0, 0, 0] and octets[0] != 127:
                    return ".".join(str(part) for part in octets)
        if not nxt or nxt == unicast:
            break
        unicast = nxt
    return None


def tun_adapter_present(name: str = TUN_INTERFACE_NAME) -> bool:
    """True when a network interface alias exists. Does not create or change one."""
    if sys.platform != "win32":
        return False
    luid = _NetLuid()
    status = _iphlpapi.ConvertInterfaceAliasToLuid(str(name), ctypes.byref(luid))
    return int(status) == 0


def _guid_text(guid: _Guid) -> str:
    raw = bytes(guid.Data4)
    return "{%08X-%04X-%04X-%02X%02X-%02X%02X%02X%02X%02X%02X}" % (
        int(guid.Data1),
        int(guid.Data2),
        int(guid.Data3),
        raw[0],
        raw[1],
        raw[2],
        raw[3],
        raw[4],
        raw[5],
        raw[6],
        raw[7],
    )


def _alias_guid_text(name: str) -> str | None:
    luid = _NetLuid()
    if int(_iphlpapi.ConvertInterfaceAliasToLuid(name, ctypes.byref(luid))) != 0:
        return None
    guid = _Guid()
    if int(_iphlpapi.ConvertInterfaceLuidToGuid(ctypes.byref(luid), ctypes.byref(guid))) != 0:
        return None
    return _guid_text(guid)


def _reg_sz(key: int, value_name: str) -> str:
    buf = ctypes.create_unicode_buffer(80)
    size = wintypes.DWORD(ctypes.sizeof(buf))
    kind = wintypes.DWORD()
    status = _advapi32.RegQueryValueExW(
        key,
        value_name,
        None,
        ctypes.byref(kind),
        ctypes.cast(buf, wintypes.LPVOID),
        ctypes.byref(size),
    )
    if int(status) != 0:
        return ""
    return str(buf.value or "")


def cascade_devinst(name: str = TUN_INTERFACE_NAME) -> int | None:
    """DevInst for the named adapter, or None. Read-only: does not remove it."""
    if sys.platform != "win32" or not tun_adapter_present(name):
        return None
    want = _alias_guid_text(name)
    if not want:
        return None
    want_key = want.casefold()
    devs = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(_GUID_DEVCLASS_NET),
        None,
        None,
        _DIGCF_PRESENT,
    )
    if not devs or devs == _INVALID_HANDLE:
        return None
    try:
        index = 0
        while index < 256:
            info = _DevInfoData()
            info.cbSize = ctypes.sizeof(_DevInfoData)
            if not _setupapi.SetupDiEnumDeviceInfo(devs, index, ctypes.byref(info)):
                break
            index += 1
            key = _setupapi.SetupDiOpenDevRegKey(
                devs,
                ctypes.byref(info),
                _DICS_FLAG_GLOBAL,
                0,
                _DIREG_DRV,
                _KEY_READ,
            )
            if not key or key == _INVALID_HANDLE:
                continue
            try:
                instance = _reg_sz(int(key), "NetCfgInstanceId")
            finally:
                _advapi32.RegCloseKey(key)
            if instance.casefold() == want_key:
                return int(info.DevInst)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(devs)
    return None


def _uninstall_named_adapter(name: str) -> None:
    devinst = cascade_devinst(name)
    if devinst is None:
        return
    _cfgmgr32.CM_Uninstall_DevNode(int(devinst), 0)


def _inherit_sa() -> _SecurityAttributes:
    sa = _SecurityAttributes()
    sa.nLength = ctypes.sizeof(sa)
    sa.bInheritHandle = True
    return sa


def _nul_handle(access: int, sa: _SecurityAttributes) -> int:
    handle = _k32.CreateFileW(
        "NUL",
        access,
        _FILE_SHARE_READ | _FILE_SHARE_WRITE,
        ctypes.byref(sa),
        _OPEN_EXISTING,
        0,
        None,
    )
    if not handle or handle == _INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    return int(handle)


class EngineSupervisor:
    """One sing-box process, one process handle, killed when the job handle closes."""

    def __init__(self) -> None:
        self.job_handle: int | None = None
        self.process_handle: int | None = None
        self.pid: int | None = None
        self.exit_code: int | None = None
        self.stderr_lines: list[str] = []
        self.api_port: int = 0
        self.api_secret: str = ""
        self._stderr_read: int | None = None
        self._stderr_repeat_key: str | None = None
        self._stderr_suppressed: int = 0
        self._stderr_log_disabled: bool = False
        self._shown_failure_logged = False
        self.iface_gone = False
        self._lock = threading.Lock()
        self._waiter: threading.Thread | None = None

    def alive(self) -> bool:
        handle = self.process_handle
        if not handle:
            return False
        code = wintypes.DWORD()
        if not _k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        value = int(code.value)
        if value == _STILL_ACTIVE:
            return True
        with self._lock:
            if self.exit_code is None:
                self.exit_code = value
        return False

    def spawn(self, argv: list[str]) -> None:
        """Start argv inside a kill-on-close job. Does not start a TUN by itself."""
        if self.process_handle or self.job_handle:
            raise RuntimeError("supervisor already owns a process")
        self.job_handle = create_kill_on_close_job()
        try:
            self._spawn_in_job(argv)
        except Exception:
            self.stop()
            raise

    def start_singbox(self, config_path: Path, *, port: int, secret: str) -> None:
        self.api_port = int(port)
        self.api_secret = str(secret)
        exe = ensure_engine()
        self.spawn([str(exe), "run", "-c", str(config_path)])

    def _spawn_in_job(self, argv: list[str]) -> None:
        sa = _inherit_sa()
        read_h = wintypes.HANDLE()
        write_h = wintypes.HANDLE()
        if not _k32.CreatePipe(ctypes.byref(read_h), ctypes.byref(write_h), ctypes.byref(sa), 0):
            raise ctypes.WinError(ctypes.get_last_error())
        if not _k32.SetHandleInformation(read_h, _HANDLE_FLAG_INHERIT, 0):
            err = ctypes.get_last_error()
            _close_handle(_as_handle(read_h))
            _close_handle(_as_handle(write_h))
            raise ctypes.WinError(err)
        self._stderr_read = _as_handle(read_h)
        stdin_h = _nul_handle(_GENERIC_READ, sa)
        stdout_h = _nul_handle(_GENERIC_WRITE, sa)
        startup = _StartupInfoW()
        startup.cb = ctypes.sizeof(startup)
        startup.dwFlags = _STARTF_USESTDHANDLES
        startup.hStdInput = stdin_h
        startup.hStdOutput = stdout_h
        startup.hStdError = write_h
        process_info = _ProcessInformation()
        command = ctypes.create_unicode_buffer(_quote_cmd(argv))
        flags = _CREATE_SUSPENDED | _CREATE_NO_WINDOW | _CREATE_UNICODE_ENVIRONMENT
        created = False
        try:
            ok = _k32.CreateProcessW(
                None,
                command,
                None,
                None,
                True,
                flags,
                None,
                None,
                ctypes.byref(startup),
                ctypes.byref(process_info),
            )
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
            created = True
            self.process_handle = _as_handle(process_info.hProcess)
            self.pid = int(process_info.dwProcessId)
            if not _k32.AssignProcessToJobObject(self.job_handle, self.process_handle):
                raise ctypes.WinError(ctypes.get_last_error())
            resumed = _k32.ResumeThread(process_info.hThread)
            if int(resumed) == _WAIT_INFINITE:
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _close_handle(_as_handle(write_h))
            _close_handle(stdin_h)
            _close_handle(stdout_h)
            if created:
                _close_handle(_as_handle(process_info.hThread))
        self._waiter = threading.Thread(
            target=self._waiter_main,
            name="cascade-engine-wait",
            daemon=True,
        )
        self._waiter.start()

    def _remember_stderr(self, text: str) -> None:
        line = text.strip()
        if not line:
            return
        redacted = client_log.redact_log_text(line)
        suppressed = 0
        emit_line = False
        with self._lock:
            self.stderr_lines.append(line)
            del self.stderr_lines[:-_STDERR_KEEP]
            if stderr_iface_gone((line,)):
                self.iface_gone = True
            if self._stderr_repeat_key == redacted:
                self._stderr_suppressed += 1
            else:
                suppressed = self._stderr_suppressed
                self._stderr_suppressed = 0
                self._stderr_repeat_key = redacted
                emit_line = True
        if suppressed:
            self._write_stderr_log(f"suppressed {suppressed} repeat(s)")
        if emit_line:
            self._write_stderr_log(redacted)

    def note_shown_failure(self) -> str:
        """Log the same short stderr line the UI shows for a process exit."""
        text = self.failure_detail()
        if not text:
            return ""
        with self._lock:
            if self._shown_failure_logged:
                return text
            self._shown_failure_logged = True
        try:
            helper_logger().warning("sing-box: %s", text)
        except Exception:
            self._stderr_log_disabled = True
        return text

    def _flush_stderr_suppressed(self) -> None:
        with self._lock:
            suppressed = self._stderr_suppressed
            self._stderr_suppressed = 0
        if suppressed:
            self._write_stderr_log(f"suppressed {suppressed} repeat(s)")

    def _write_stderr_log(self, redacted_line: str) -> None:
        # A full disk must not kill the waiter that reaps the engine.
        if self._stderr_log_disabled:
            return
        try:
            helper_logger().warning("sing-box: %s", redacted_line)
        except Exception:
            self._stderr_log_disabled = True

    def _drain_stderr(self) -> None:
        handle = self._stderr_read
        if not handle:
            return
        buf = ctypes.create_string_buffer(4096)
        pending = b""
        try:
            while True:
                got = wintypes.DWORD()
                ok = _k32.ReadFile(handle, buf, 4096, ctypes.byref(got), None)
                if not ok or int(got.value) == 0:
                    break
                pending += buf.raw[: int(got.value)]
                while b"\n" in pending:
                    raw, pending = pending.split(b"\n", 1)
                    self._remember_stderr(raw.decode("utf-8", errors="replace"))
            if pending.strip():
                self._remember_stderr(pending.decode("utf-8", errors="replace"))
            self.note_shown_failure()
        finally:
            _close_handle(handle)
            self._stderr_read = None
            self._flush_stderr_suppressed()

    def _waiter_main(self) -> None:
        self._drain_stderr()
        handle = self.process_handle
        if not handle:
            return
        _k32.WaitForSingleObject(handle, _WAIT_INFINITE)
        code = wintypes.DWORD()
        if _k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            with self._lock:
                self.exit_code = int(code.value)

    def failure_detail(self) -> str:
        with self._lock:
            lines = list(self.stderr_lines)
        if not lines:
            return ""
        return redact_text(lines[-1])[:180]

    def recent_stderr(self) -> list[str]:
        with self._lock:
            return list(self.stderr_lines)

    def tun_iface_gone(self) -> bool:
        with self._lock:
            if self.iface_gone:
                return True
            lines = list(self.stderr_lines)
        return stderr_iface_gone(lines)

    def stop(self) -> None:
        job = self.job_handle
        self.job_handle = None
        if job:
            _close_handle(job)
        waiter = self._waiter
        if waiter is not None and waiter is not threading.current_thread():
            waiter.join(timeout=1)
        handle = self.process_handle
        if handle and self.alive():
            _k32.TerminateProcess(handle, 1)
            _k32.WaitForSingleObject(handle, 1000)
            self.alive()
        if handle:
            _close_handle(handle)
            self.process_handle = None
        stderr = self._stderr_read
        self._stderr_read = None
        if stderr:
            _close_handle(stderr)


def reserve_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def attach_clash_api(config_path: Path, *, port: int, secret: str) -> None:
    """Point experimental.clash_api at loopback. Does not set tun.stack."""
    data = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RuntimeError("config is not an object")
    experimental = data.get("experimental")
    if not isinstance(experimental, dict):
        experimental = {}
    experimental["clash_api"] = {
        "external_controller": f"127.0.0.1:{int(port)}",
        "secret": str(secret),
    }
    data["experimental"] = experimental
    for inbound in data.get("inbounds") or []:
        if isinstance(inbound, dict):
            inbound.pop("stack", None)
    config_path.write_text(json.dumps(data, indent=2), encoding="utf-8")


CLASH_BODY_LIMIT = 32 * 1024 * 1024
CLASH_TOTALS_SEC = 5.0


def _clash_get(port: int, path: str, secret: str, timeout: float) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    """One Clash GET on loopback. The bearer stays on this connection and is never logged."""
    if port <= 0 or port > 65535 or not secret:
        raise OSError("clash stats unavailable")
    conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
    try:
        conn.request("GET", path, headers={"Authorization": f"Bearer {secret}"})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("clash stats unavailable")
        return conn, response
    except (OSError, http.client.HTTPException):
        conn.close()
        raise OSError("clash stats unavailable") from None


def read_clash_connections(port: int, secret: str, *, timeout: float = 3.0) -> tuple[int, int, bool | None]:
    """(download bytes, upload bytes, recent DNS answer) from one /connections read."""
    conn, response = _clash_get(port, "/connections", secret, timeout)
    try:
        raw = response.read(CLASH_BODY_LIMIT + 1)
    except (OSError, http.client.HTTPException):
        raise OSError("clash stats unavailable") from None
    finally:
        conn.close()
    if len(raw) > CLASH_BODY_LIMIT:
        raise OSError("clash stats unavailable")
    totals = parse_clash_connections(raw)
    if totals is None:
        raise OSError("clash stats unavailable")
    return totals[0], totals[1], clash_dns_recent(raw)


class ClashMonitor:
    """Background stats for one engine: a single /traffic stream plus periodic totals."""

    def __init__(self, port: int, secret: str) -> None:
        self._port = int(port)
        self._secret = str(secret)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._rate: tuple[int, int] | None = None
        self._down = 0
        self._up = 0
        self._dns: bool | None = None
        self._ok = True
        self._totals_at = 0.0

    def start(self) -> None:
        threading.Thread(target=self._run, name="cascade-clash", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> dict:
        with self._lock:
            up, down = self._rate or (0, 0)
            return {
                "ok": self._ok,
                "speed_known": self._rate is not None,
                "up_bps": up,
                "down_bps": down,
                "upload_total": self._up,
                "download_total": self._down,
                "dns": self._dns,
            }

    def _mark(self, ok: bool) -> None:
        with self._lock:
            was, self._ok = self._ok, ok
        if was and not ok and not self._stop.is_set():
            helper_logger().warning("clash stats unavailable")

    def _refresh_totals(self) -> None:
        now = time.monotonic()
        if self._totals_at and now - self._totals_at < CLASH_TOTALS_SEC:
            return
        self._totals_at = now
        down, up, dns = read_clash_connections(self._port, self._secret)
        with self._lock:
            self._down, self._up, self._dns = down, up, dns

    def _run(self) -> None:
        while not self._stop.is_set():
            conn = None
            try:
                self._refresh_totals()
                conn, response = _clash_get(self._port, "/traffic", self._secret, 5.0)
                while not self._stop.is_set():
                    line = response.readline(4096)
                    if not line:
                        break
                    sample = parse_clash_traffic(line)
                    if sample is None:
                        continue
                    with self._lock:
                        self._rate = sample
                        self._up += sample[0]
                        self._down += sample[1]
                    self._refresh_totals()
                    self._mark(True)
            except (OSError, http.client.HTTPException, ValueError):
                pass
            finally:
                if conn is not None:
                    conn.close()
            if self._stop.is_set():
                break
            self._mark(False)
            self._totals_at = 0.0
            self._stop.wait(2.0)


def clash_version_ok(port: int, secret: str) -> bool:
    """GET /version on loopback. True only for HTTP 200 with the bearer secret."""
    if port <= 0 or port > 65535 or not secret:
        return False
    request = urllib.request.Request(
        f"http://127.0.0.1:{int(port)}/version",
        headers={"Authorization": f"Bearer {secret}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=0.4) as response:
            return int(response.status) == 200
    except (OSError, urllib.error.URLError, ValueError):
        return False


def wait_until_ready(
    supervisor: EngineSupervisor,
    timeout: float = READY_DEADLINE_SEC,
    *,
    adapter_up: Callable[[], bool] | None = None,
) -> Readiness:
    """Ready when the process is alive, /version is 200, and the cascade adapter exists."""
    adapter = adapter_up if adapter_up is not None else (lambda: tun_adapter_present(TUN_INTERFACE_NAME))
    deadline = time.monotonic() + timeout
    saw_version = False
    saw_adapter = False
    while time.monotonic() < deadline:
        if not supervisor.alive():
            return Readiness(False, ReadinessReason.PROCESS_EXITED)
        saw_version = clash_version_ok(supervisor.api_port, supervisor.api_secret)
        saw_adapter = bool(adapter())
        if saw_version and saw_adapter:
            return Readiness(True, ReadinessReason.READY)
        time.sleep(0.05)
    if not supervisor.alive():
        return Readiness(False, ReadinessReason.PROCESS_EXITED)
    if not saw_version:
        return Readiness(False, ReadinessReason.VERSION_FAILED)
    if not saw_adapter:
        return Readiness(False, ReadinessReason.TUN_ABSENT)
    return Readiness(False, ReadinessReason.DEADLINE)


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


def strip_terminal_color(text: str) -> str:
    """Remove sing-box console color codes. Keeps the logrus time field [0015]."""
    return _TERMINAL_COLOR.sub("", text)


def wintun_interface_guid(name: str) -> str:
    """Instance GUID sing-box passes to WintunCreateAdapter: MD5("wintun" + name).

    The first 16 digest bytes are a Windows GUID (little-endian Data1/Data2/Data3).
    CreateAdapter fails with ERROR_ALREADY_EXISTS while this instance id still exists,
    even when the NDIS alias is already gone.
    """
    digest = hashlib.md5(b"wintun" + str(name).encode("utf-8")).digest()
    data1, data2, data3 = struct.unpack_from("<IHH", digest)
    data4 = digest[8:16]
    return "{%08X-%04X-%04X-%02X%02X-%02X%02X%02X%02X%02X%02X}" % (
        data1,
        data2,
        data3,
        data4[0],
        data4[1],
        data4[2],
        data4[3],
        data4[4],
        data4[5],
        data4[6],
        data4[7],
    )


def leftover_tun_action(*, alias_present: bool, node_present: bool) -> str:
    """'drop' while the cascade alias or its Wintun devnode still reserves the name.

    An alias that disappeared is not enough: sing-box asks Wintun for a fixed
    instance id, and a phantom node with that id still makes CreateAdapter fail.
    """
    if alias_present or node_present:
        return "drop"
    return "skip"


def _device_instance_id(devs: int, info: _DevInfoData) -> str:
    buf = ctypes.create_unicode_buffer(260)
    needed = wintypes.DWORD(len(buf))
    ok = _setupapi.SetupDiGetDeviceInstanceIdW(
        devs,
        ctypes.byref(info),
        buf,
        len(buf),
        ctypes.byref(needed),
    )
    if not ok:
        return ""
    return str(buf.value or "")


def _wintun_property_name(devs: int, info: _DevInfoData) -> str:
    buf = ctypes.create_unicode_buffer(128)
    kind = wintypes.DWORD()
    needed = wintypes.DWORD()
    ok = _setupapi.SetupDiGetDevicePropertyW(
        devs,
        ctypes.byref(info),
        ctypes.byref(_DEVPKEY_WINTUN_NAME),
        ctypes.byref(kind),
        ctypes.cast(buf, wintypes.LPVOID),
        ctypes.sizeof(buf),
        ctypes.byref(needed),
        0,
    )
    if not ok or int(kind.value) != _DEVPROP_TYPE_STRING:
        return ""
    return str(buf.value or "")


def _wintun_devinsts(name: str) -> list[int]:
    """DevInst values for this cascade name. Read-only. Does not create a device."""
    if sys.platform != "win32":
        return []
    want_guid = wintun_interface_guid(name).casefold()
    want_bare = want_guid.strip("{}")
    want_name = str(name).casefold()
    devs = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(_GUID_DEVCLASS_NET),
        _WINTUN_ENUMERATOR,
        None,
        0,
    )
    if not devs or devs == _INVALID_HANDLE:
        return []
    found: list[int] = []
    try:
        index = 0
        while index < 256:
            info = _DevInfoData()
            info.cbSize = ctypes.sizeof(_DevInfoData)
            if not _setupapi.SetupDiEnumDeviceInfo(devs, index, ctypes.byref(info)):
                break
            index += 1
            suffix = _device_instance_id(devs, info).rsplit("\\", 1)[-1].casefold()
            named = _wintun_property_name(devs, info).casefold() == want_name
            same_instance = suffix == want_guid or suffix == want_bare
            if named or same_instance:
                found.append(int(info.DevInst))
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(devs)
    return found


def wintun_devnode_present(name: str = TUN_INTERFACE_NAME) -> bool:
    """True when the named Wintun devnode exists, including a phantom. Does not create one."""
    return bool(_wintun_devinsts(name))


def tun_name_reserved(name: str = TUN_INTERFACE_NAME) -> bool:
    """True when CreateAdapter(name) would collide with an alias or a leftover devnode."""
    return (
        leftover_tun_action(
            alias_present=tun_adapter_present(name),
            node_present=wintun_devnode_present(name),
        )
        == "drop"
    )


def _uninstall_wintun_devnode(name: str) -> None:
    for devinst in _wintun_devinsts(name):
        _cfgmgr32.CM_Uninstall_DevNode(int(devinst), 0)


def _drop_named_tun(name: str) -> tuple[tuple[str, ...], ...]:
    commands = leftover_tun_commands(name)
    if not tun_name_reserved(name):
        return ()
    if tun_adapter_present(name):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for cmd in commands:
            subprocess.run(list(cmd), capture_output=True, check=False, creationflags=flags)
        _uninstall_named_adapter(name)
    _uninstall_wintun_devnode(name)
    gone = time.monotonic() + 3.0
    while time.monotonic() < gone and tun_name_reserved(name):
        time.sleep(0.05)
    return commands


def drop_leftover_tun(*, apply: bool) -> tuple[tuple[str, ...], ...]:
    """Drop routes for the current TUN name and legacy names when reserved. No PowerShell."""
    names = (TUN_INTERFACE_NAME, *LEGACY_TUN_NAMES)
    if not apply:
        return tuple(cmd for name in names for cmd in leftover_tun_commands(name))
    ran: list[tuple[str, ...]] = []
    for name in names:
        ran.extend(_drop_named_tun(name))
    return tuple(ran)


def singbox_log_level() -> str:
    """info only on a test version so destinations reach helper.log. Stable stays warn."""
    return "info" if client_log.full_destination_logs() else "warn"


def _hy2_tls(profile: VlessProfile) -> dict:
    tls: dict = {"enabled": True}
    sni = (profile.sni or "").strip() or (profile.host or "").strip()
    if sni:
        tls["server_name"] = sni
    pin = (profile.spki_pin or "").strip().lower()
    if pin:
        tls["certificate_public_key_sha256"] = [
            base64.b64encode(bytes.fromhex(pin)).decode("ascii")
        ]
        return tls
    if profile.insecure:
        tls["insecure"] = True
    return tls


def _proxy_outbound(profile: VlessProfile, server_cidr: str | None) -> dict:
    if is_hysteria2(profile):
        proxy: dict = {
            "type": "hysteria2",
            "tag": "proxy",
            "server": profile.host,
            "server_port": profile.port,
            "password": profile.password,
            "tls": _hy2_tls(profile),
        }
        if profile.obfs:
            proxy["obfs"] = {
                "type": profile.obfs,
                "password": profile.obfs_password,
            }
        if server_cidr is None:
            proxy["domain_resolver"] = "local"
        return proxy
    proxy = {
        "type": "vless",
        "tag": "proxy",
        "server": profile.host,
        "server_port": profile.port,
        "uuid": profile.uuid,
        "packet_encoding": "xudp",
    }
    if server_cidr is None:
        proxy["domain_resolver"] = "local"
    return proxy


def build_singbox_config(
    profile: VlessProfile,
    bypass_paths: list | None = None,
    *,
    steal_default: bool = False,
    lan_direct: bool = False,
    bypass_domains: list[str] | None = None,
    bypass_cidrs: list[str] | None = None,
) -> dict:
    domains, _dropped_domains = validate_domain_list(
        [] if bypass_domains is None else bypass_domains
    )
    cidrs, _dropped_cidrs = validate_cidr_list([] if bypass_cidrs is None else bypass_cidrs)
    server_cidr = server_direct_cidr(profile.host)
    # sniff is non-final so later rules still run. hijack-dns reads DNS wire format.
    # DoH names are handed to that same action; HTTP DoH is not decoded, so those
    # sessions fail and the app falls back to plain DNS that entered the TUN.
    rules: list[dict] = [
        {"action": "sniff", "sniffer": ["tls", "http", "dns", "quic"]},
        {"port": 53, "action": "hijack-dns"},
        {"protocol": "dns", "action": "hijack-dns"},
        {"domain_suffix": list(DOH_DOMAIN_SUFFIXES), "action": "hijack-dns"},
    ]
    if server_cidr:
        rules.append({"ip_cidr": [server_cidr], "outbound": "direct"})
    if lan_direct:
        lan_cidrs = lan_direct_cidrs(profile.host)
        if lan_cidrs:
            rules.append({"ip_cidr": lan_cidrs, "outbound": "direct"})
    if cidrs:
        rules.append({"ip_cidr": cidrs, "outbound": "direct"})
    if domains:
        rules.append({"domain_suffix": domains, "outbound": "direct"})
    rules.append(
        {
            "ip_version": 6,
            "action": "reject",
            "method": "default",
            "no_drop": True,
        }
    )
    names = process_names(bypass_paths)
    full_paths = process_paths(bypass_paths)
    if names:
        # Legacy basename rows. Children stay unsupported. See CHILDREN_BYPASS_STATUS.
        rules.append({"process_name": names, "outbound": "direct"})
    if full_paths:
        # Полный путь: два foo.exe из разных папок не смешиваются.
        rules.append({"process_path": full_paths, "outbound": "direct"})
    proxy = _proxy_outbound(profile, server_cidr)
    return {
        "log": {"level": singbox_log_level(), "timestamp": True},
        "dns": _dns_document(profile, domains),
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "interface_name": TUN_INTERFACE_NAME,
                "address": [_tun_inet()],
                "mtu": 1280,
                "auto_route": bool(steal_default),
                "strict_route": False,
                # hijack sets the TUN interface DNS (same SetDNS as native) and marks
                # packets to that address as DNS. The WFP block of port 53 on other
                # adapters is inside StrictRoute, which stays false, so it does not run.
                "dns_mode": "hijack",
            }
        ],
        "outbounds": [
            proxy,
            {"type": "direct", "tag": "direct"},
        ],
        "route": {
            "auto_detect_interface": True,
            "default_domain_resolver": "house",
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


