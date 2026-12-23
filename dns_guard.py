"""Block outbound DNS on hardware adapters while the cascade tunnel is up.

Physical adapters are the ones Windows marks HardwareInterface. Virtual
adapters, including ifType 53 and filter drivers, are left alone. The cascade
TUN names are never blocked. Rules are added when the default route is stolen
and removed when the session stops. This module does not change sing-box routes.
"""

from __future__ import annotations

import base64
import ctypes
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass

from client_log import helper_logger
from engine import LEGACY_TUN_NAMES, TUN_INTERFACE_NAME

RULE_NAME = "DarkMCascade53"
_IF_TYPE_LOOPBACK = 24
_IF_TYPE_PROP_VIRTUAL = 53
_HARDWARE_BIT = 0x01
_FILTER_BIT = 0x02
_ROW_SIZE = 1352
_AF_UNSPEC = 0
_GAA_SKIP_ANYCAST = 0x0002
_GAA_SKIP_MULTICAST = 0x0004
_GAA_SKIP_DNS = 0x0008
_ERROR_BUFFER_OVERFLOW = 111
_OWN_TUN = frozenset(name.casefold() for name in (TUN_INTERFACE_NAME, *LEGACY_TUN_NAMES))

_iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
_iphlpapi.GetIfTable2.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
_iphlpapi.GetIfTable2.restype = wintypes.ULONG
_iphlpapi.FreeMibTable.argtypes = [ctypes.c_void_p]
_iphlpapi.FreeMibTable.restype = None
_iphlpapi.GetAdaptersAddresses.argtypes = [
    wintypes.ULONG,
    wintypes.ULONG,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.ULONG),
]
_iphlpapi.GetAdaptersAddresses.restype = wintypes.ULONG


class _IfPrefix(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", wintypes.DWORD),
        ("InterfaceGuid", ctypes.c_byte * 16),
        ("Alias", wintypes.WCHAR * 257),
        ("Description", wintypes.WCHAR * 257),
        ("PhysicalAddressLength", wintypes.ULONG),
        ("PhysicalAddress", ctypes.c_ubyte * 32),
        ("PermanentPhysicalAddress", ctypes.c_ubyte * 32),
        ("Mtu", wintypes.ULONG),
        ("Type", wintypes.ULONG),
        ("TunnelType", wintypes.ULONG),
        ("MediaType", wintypes.ULONG),
        ("PhysicalMediumType", wintypes.ULONG),
        ("AccessType", wintypes.ULONG),
        ("DirectionType", wintypes.ULONG),
        ("Flags", wintypes.BYTE),
    ]


@dataclass(frozen=True)
class IfRow:
    alias: str
    if_type: int
    hardware: bool
    filter_interface: bool


def select_port53_aliases(rows: list[IfRow], address_types: dict[str, int]) -> list[str]:
    """Hardware adapters only. Own TUN, loopback, ifType 53, and filters stay out.

    When both sources know an alias, the ifType values must match. A mismatch
    selects nothing for that alias.
    """
    chosen: list[str] = []
    seen: set[str] = set()
    for row in rows:
        alias = row.alias.strip()
        key = alias.casefold()
        if not alias or any(ord(ch) < 32 for ch in alias) or key in seen:
            continue
        if key in _OWN_TUN or row.filter_interface or not row.hardware:
            continue
        if row.if_type in {_IF_TYPE_LOOPBACK, _IF_TYPE_PROP_VIRTUAL}:
            continue
        other = address_types.get(key)
        if other is not None and other != row.if_type:
            continue
        seen.add(key)
        chosen.append(alias)
    return chosen


def firewall_script(aliases: list[str], *, add: bool) -> str:
    """PowerShell that removes our rules, and adds UDP/TCP 53 blocks when asked.

    Alias text is base64 data, not script source. One rule covers IPv4 and IPv6.
    A missing rule is success for clear: Remove-NetFirewallRule otherwise exits 1.
    Arm skips a MIB alias that Windows Firewall cannot bind, and fails only when
    no hardware rule was added.
    """
    remove = (
        f"$existing = @(Get-NetFirewallRule -DisplayName '{RULE_NAME}' "
        "-ErrorAction SilentlyContinue)\n"
        "if ($existing.Count -gt 0) {\n"
        f"  Remove-NetFirewallRule -DisplayName '{RULE_NAME}' -ErrorAction Stop\n"
        "}\n"
    )
    if not add:
        return (
            "$ErrorActionPreference = 'Stop'\n"
            f"{remove}"
            "exit 0\n"
        )
    blob = base64.b64encode("\n".join(aliases).encode("utf-8")).decode("ascii")
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"{remove}"
        "$raw = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String("
        f"'{blob}'))\n"
        "$names = @($raw -split \"`n\" | ForEach-Object { $_.Trim() } | "
        "Where-Object { $_ })\n"
        "$added = 0\n"
        "foreach ($name in $names) {\n"
        "  $adapter = @(Get-NetAdapter -Name $name -ErrorAction SilentlyContinue)\n"
        "  if ($adapter.Count -eq 0) { continue }\n"
        "  foreach ($proto in @('UDP','TCP')) {\n"
        "    New-NetFirewallRule -DisplayName "
        f"'{RULE_NAME}' -Direction Outbound -Action Block -Protocol $proto "
        "-RemotePort 53 -InterfaceAlias $name -Profile Any | Out-Null\n"
        "    $added++\n"
        "  }\n"
        "}\n"
        "if ($added -eq 0) { throw 'port 53 block added no rule' }\n"
        "exit 0\n"
    )


def read_if_rows() -> list[IfRow] | None:
    if sys.platform != "win32":
        return None
    table = ctypes.c_void_p()
    status = _iphlpapi.GetIfTable2(ctypes.byref(table))
    if status != 0 or not table.value:
        return None
    try:
        raw = int(table.value)
        count = int(ctypes.c_ulong.from_address(raw).value)
        if count < 0 or count > 512:
            return None
        rows: list[IfRow] = []
        base = raw + 8
        for index in range(count):
            row = _IfPrefix.from_address(base + index * _ROW_SIZE)
            alias = str(row.Alias).split("\x00", 1)[0]
            flags = int(row.Flags)
            rows.append(
                IfRow(
                    alias=alias,
                    if_type=int(row.Type),
                    hardware=bool(flags & _HARDWARE_BIT),
                    filter_interface=bool(flags & _FILTER_BIT),
                )
            )
        return rows
    finally:
        _iphlpapi.FreeMibTable(table)


def read_address_types() -> dict[str, int] | None:
    """Friendly name to ifType from GetAdaptersAddresses. None when the call fails."""
    if sys.platform != "win32":
        return None
    flags = _GAA_SKIP_ANYCAST | _GAA_SKIP_MULTICAST | _GAA_SKIP_DNS
    size = wintypes.ULONG(16 * 1024)
    buf = ctypes.create_string_buffer(int(size.value))
    for _ in range(3):
        ret = _iphlpapi.GetAdaptersAddresses(
            _AF_UNSPEC, flags, None, buf, ctypes.byref(size)
        )
        if ret == 0:
            break
        if ret != _ERROR_BUFFER_OVERFLOW:
            return None
        buf = ctypes.create_string_buffer(int(size.value))
    else:
        return None
    found: dict[str, int] = {}
    addr = ctypes.addressof(buf)
    end = addr + len(buf)
    while addr and addr < end:
        length = int(ctypes.c_ulong.from_address(addr).value)
        if length < 112:
            break
        next_ptr = int(ctypes.c_void_p.from_address(addr + 8).value or 0)
        if length >= 104:
            name_ptr = int(ctypes.c_void_p.from_address(addr + 72).value or 0)
            if_type = int(ctypes.c_ulong.from_address(addr + 100).value)
            alias = ctypes.wstring_at(name_ptr) if name_ptr else ""
            key = alias.strip().casefold()
            if key:
                found[key] = if_type
        if not next_ptr or next_ptr == addr:
            break
        addr = next_ptr
    return found


def _ps_exit_text(stdout: str, stderr: str) -> str:
    parts: list[str] = []
    out = (stdout or "").strip()
    err = (stderr or "").strip()
    if out:
        parts.append("stdout=" + out)
    if err:
        parts.append("stderr=" + err)
    return " ".join(parts)


def _decode_ps(raw: bytes | str | None) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw)


def _run_powershell(script: str) -> tuple[int, str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script,
        ],
        capture_output=True,
        check=False,
        creationflags=flags,
        timeout=30,
    )
    detail = _ps_exit_text(_decode_ps(completed.stdout), _decode_ps(completed.stderr))
    return int(completed.returncode), detail


def arm_port53_block() -> list[str]:
    """Add the block. Returns the aliases used. Empty when nothing is blocked."""
    try:
        rows = read_if_rows()
        types = read_address_types()
        if rows is None or types is None:
            helper_logger().warning("port 53 block skipped")
            return []
        aliases = select_port53_aliases(rows, types)
        if not aliases:
            helper_logger().warning("port 53 block skipped")
            return []
        code, detail = _run_powershell(firewall_script(aliases, add=True))
        if code != 0:
            if detail:
                helper_logger().warning("port 53 block failed code=%s %s", code, detail)
            else:
                helper_logger().warning("port 53 block failed code=%s", code)
            return []
        helper_logger().info("port 53 block armed")
        return aliases
    except Exception:
        helper_logger().exception("port 53 block failed")
        return []


def _port53_rule_query_script() -> str:
    return (
        "$rules = @(Get-NetFirewallRule -DisplayName "
        f"'{RULE_NAME}' -ErrorAction SilentlyContinue)\n"
        "if ($rules.Count -gt 0) { exit 0 } else { exit 1 }\n"
    )


def _port53_rules_present() -> bool | None:
    """True when our rule exists. None when the query itself failed."""
    try:
        code, _detail = _run_powershell(_port53_rule_query_script())
    except Exception:
        return None
    if code == 0:
        return True
    if code == 1:
        return False
    return None


def _clear_absent_is_success(code: int, detail: str) -> bool:
    if code == 0:
        return True
    folded = (detail or "").casefold()
    if "not found" in folded or "cmdletizationquery_notfound" in folded:
        return True
    present = _port53_rules_present()
    return present is False


def clear_port53_block() -> None:
    """Remove the block. Safe when the rules are already gone."""
    try:
        code, detail = _run_powershell(firewall_script([], add=False))
        if _clear_absent_is_success(code, detail):
            return
        if detail:
            helper_logger().warning("port 53 block clear failed code=%s %s", code, detail)
        else:
            helper_logger().warning("port 53 block clear failed code=%s", code)
    except Exception:
        helper_logger().exception("port 53 block clear failed")


def flush_resolver_cache() -> None:
    """Drop the Windows DNS resolver cache. Failure is logged and ignored."""
    if sys.platform != "win32":
        return
    try:
        dnsapi = ctypes.WinDLL("dnsapi", use_last_error=True)
        flush = dnsapi.DnsFlushResolverCache
        flush.argtypes = []
        flush.restype = wintypes.BOOL
        if flush():
            helper_logger().info("dns cache flushed")
            return
        helper_logger().warning("dns cache flush failed code=%s", ctypes.get_last_error())
    except Exception:
        helper_logger().exception("dns cache flush failed")
