"""Block leftover DNS and internet IPv6 on hardware adapters while the tunnel is up.

Physical adapters are the ones Windows marks HardwareInterface. Virtual
adapters, including ifType 53 and filter drivers, are left alone. The cascade
TUN names are never blocked. Rules are added when the default route is stolen
and removed when the session stops. This module does not change sing-box routes.

Internet IPv6 uses a separate WFP display name, DarkMCascadeIPv6. It blocks
remote 2000::/3 on hardware adapters only. Link-local fe80::/10 and LAN/ULA
stay reachable. TUN stays IPv4.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

from client_log import helper_logger
from engine import LEGACY_TUN_NAMES, TUN_INTERFACE_NAME

RULE_NAME = "DarkMCascade53"
# Отдельное имя: снятие IPv6 не трогает DarkMCascade53.
IPV6_RULE_NAME = "DarkMCascadeIPv6"
_INTERNET_IPV6 = bytes((0x20,)) + bytes(15)
_INTERNET_IPV6_PREFIX = 3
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

_RPC_C_AUTHN_WINNT = 10
_FWP_EMPTY = 0
_FWP_UINT8 = 1
_FWP_UINT16 = 2
_FWP_UINT64 = 4
_FWP_V6_ADDR_MASK = 0x101
_FWP_MATCH_EQUAL = 0
_FWP_MATCH_PREFIX = 11
_FWP_ACTION_BLOCK = 0x00001001
_IPPROTO_TCP = 6
_IPPROTO_UDP = 17
_PORT_53 = 53
_CLSCTX_INPROC_SERVER = 1
_COINIT_APARTMENTTHREADED = 2
_S_OK = 0
_S_FALSE = 1
_RPC_E_CHANGED_MODE = 0x80010106
_HRESULT_NOT_FOUND = 0x80070002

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


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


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
    luid: int = 0


@dataclass(frozen=True)
class Port53FilterSpec:
    layer: str
    protocol: int
    remote_port: int
    luid: int
    display_name: str


@dataclass(frozen=True)
class Ipv6FilterSpec:
    layer: str
    remote_network: str
    prefix_length: int
    luid: int
    display_name: str


def _guid(data1: int, data2: int, data3: int, data4: tuple[int, ...]) -> GUID:
    value = GUID()
    value.Data1 = data1
    value.Data2 = data2
    value.Data3 = data3
    for index, item in enumerate(data4):
        value.Data4[index] = item
    return value


_LAYER_ALE_AUTH_CONNECT_V4 = _guid(
    0xC38D57D1, 0x05A7, 0x4C33, (0x90, 0x4F, 0x7F, 0xBC, 0xEE, 0xE6, 0x0E, 0x82)
)
_LAYER_ALE_AUTH_CONNECT_V6 = _guid(
    0x4A72393B, 0x319F, 0x44BC, (0x84, 0xC3, 0xBA, 0x54, 0xDC, 0xB3, 0xB6, 0xB4)
)
_CONDITION_IP_PROTOCOL = _guid(
    0x3971EF2B, 0x623E, 0x4F9A, (0x8C, 0xB1, 0x6E, 0x79, 0xB8, 0x06, 0xB9, 0xA7)
)
_CONDITION_IP_REMOTE_PORT = _guid(
    0xC35A604D, 0xD22B, 0x4E1A, (0x91, 0xB4, 0x68, 0xF6, 0x74, 0xEE, 0x67, 0x4B)
)
_CONDITION_IP_LOCAL_INTERFACE = _guid(
    0x4CD62A49, 0x59C3, 0x4969, (0xB7, 0xF3, 0xBD, 0xA5, 0xD3, 0x28, 0x90, 0xA4)
)
_CONDITION_IP_REMOTE_ADDRESS = _guid(
    0xB235AE9A, 0x1D64, 0x49B8, (0xA4, 0x4C, 0x5F, 0xF3, 0xD9, 0x09, 0x50, 0x45)
)
_SUBLAYER_UNIVERSAL = _guid(
    0xEEBECC03, 0xCED4, 0x4380, (0x81, 0x9A, 0x27, 0x34, 0x39, 0x7B, 0x2B, 0x74)
)
_CLSID_NET_FW_POLICY2 = _guid(
    0xE2B3C97F, 0x6AE1, 0x41AC, (0x81, 0x7A, 0xF6, 0xF9, 0x21, 0x66, 0xD7, 0xDD)
)
_IID_NET_FW_POLICY2 = _guid(
    0x98325047, 0xC671, 0x4174, (0x8D, 0x81, 0xDE, 0xFC, 0xD3, 0xF0, 0x31, 0x86)
)
_LAYER_BY_NAME = {
    "v4": _LAYER_ALE_AUTH_CONNECT_V4,
    "v6": _LAYER_ALE_AUTH_CONNECT_V6,
}


class FWPM_DISPLAY_DATA0(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("description", wintypes.LPWSTR)]


class FWP_BYTE_BLOB(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


class FWP_V6_ADDR_AND_MASK(ctypes.Structure):
    _fields_ = [("addr", ctypes.c_uint8 * 16), ("prefixLength", ctypes.c_uint8)]


class FWP_VALUE0(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [
            ("uint8", ctypes.c_uint8),
            ("uint16", ctypes.c_uint16),
            ("uint32", ctypes.c_uint32),
            ("uint64", ctypes.c_void_p),
            ("pointer", ctypes.c_void_p),
        ]

    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_int), ("u", _U)]


class FWPM_FILTER_CONDITION0(ctypes.Structure):
    _fields_ = [
        ("fieldKey", GUID),
        ("matchType", ctypes.c_int),
        ("conditionValue", FWP_VALUE0),
    ]


class FWPM_ACTION0(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("filterType", GUID)]


class FWPM_SESSION0(ctypes.Structure):
    _fields_ = [
        ("sessionKey", GUID),
        ("displayData", FWPM_DISPLAY_DATA0),
        ("flags", ctypes.c_uint32),
        ("txnWaitTimeoutInMSec", ctypes.c_uint32),
        ("processId", wintypes.DWORD),
        ("sid", ctypes.c_void_p),
        ("username", wintypes.LPWSTR),
        ("kernelMode", wintypes.BOOL),
    ]


class FWPM_FILTER0(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("rawContext", ctypes.c_uint64), ("providerContextKey", GUID)]

    _anonymous_ = ("u",)
    _fields_ = [
        ("filterKey", GUID),
        ("displayData", FWPM_DISPLAY_DATA0),
        ("flags", ctypes.c_uint32),
        ("providerKey", ctypes.c_void_p),
        ("providerData", FWP_BYTE_BLOB),
        ("layerKey", GUID),
        ("subLayerKey", GUID),
        ("weight", FWP_VALUE0),
        ("numFilterConditions", ctypes.c_uint32),
        ("filterCondition", ctypes.POINTER(FWPM_FILTER_CONDITION0)),
        ("action", FWPM_ACTION0),
        ("u", _U),
        ("reserved", ctypes.c_void_p),
        ("filterId", ctypes.c_uint64),
        ("effectiveWeight", FWP_VALUE0),
    ]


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


def port53_filter_specs(luid: int) -> list[Port53FilterSpec]:
    """UDP and TCP stay separate. IPv4 and IPv6 each get their own layer."""
    specs: list[Port53FilterSpec] = []
    for layer in ("v4", "v6"):
        for protocol in (_IPPROTO_UDP, _IPPROTO_TCP):
            specs.append(
                Port53FilterSpec(
                    layer=layer,
                    protocol=protocol,
                    remote_port=_PORT_53,
                    luid=int(luid),
                    display_name=RULE_NAME,
                )
            )
    return specs


def ipv6_filter_specs(luid: int) -> list[Ipv6FilterSpec]:
    """One IPv6-layer filter: remote 2000::/3 on this hardware LUID."""
    return [
        Ipv6FilterSpec(
            layer="v6",
            remote_network="2000::/3",
            prefix_length=_INTERNET_IPV6_PREFIX,
            luid=int(luid),
            display_name=IPV6_RULE_NAME,
        )
    ]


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
                    luid=int(row.InterfaceLuid),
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


def _luid_by_alias(rows: list[IfRow]) -> dict[str, int]:
    found: dict[str, int] = {}
    for row in rows:
        key = row.alias.strip().casefold()
        if key and key not in found:
            found[key] = int(row.luid)
    return found


def _fwpuclnt() -> ctypes.WinDLL:
    dll = ctypes.WinDLL("fwpuclnt", use_last_error=True)
    dll.FwpmEngineOpen0.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(FWPM_SESSION0),
        ctypes.POINTER(wintypes.HANDLE),
    ]
    dll.FwpmEngineOpen0.restype = wintypes.DWORD
    dll.FwpmEngineClose0.argtypes = [wintypes.HANDLE]
    dll.FwpmEngineClose0.restype = wintypes.DWORD
    dll.FwpmFilterAdd0.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(FWPM_FILTER0),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint64),
    ]
    dll.FwpmFilterAdd0.restype = wintypes.DWORD
    dll.FwpmFilterDeleteById0.argtypes = [wintypes.HANDLE, ctypes.c_uint64]
    dll.FwpmFilterDeleteById0.restype = wintypes.DWORD
    dll.FwpmFilterCreateEnumHandle0.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    dll.FwpmFilterCreateEnumHandle0.restype = wintypes.DWORD
    dll.FwpmFilterEnum0.argtypes = [
        wintypes.HANDLE,
        wintypes.HANDLE,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(FWPM_FILTER0))),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    dll.FwpmFilterEnum0.restype = wintypes.DWORD
    dll.FwpmFilterDestroyEnumHandle0.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    dll.FwpmFilterDestroyEnumHandle0.restype = wintypes.DWORD
    dll.FwpmFreeMemory0.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    dll.FwpmFreeMemory0.restype = None
    return dll


def _open_wfp_engine(
    session_name: str = RULE_NAME,
) -> tuple[ctypes.WinDLL, wintypes.HANDLE] | tuple[None, int]:
    dll = _fwpuclnt()
    session = FWPM_SESSION0()
    # Сессия без DYNAMIC: фильтры живут до явного снятия, как прежние правила.
    session.flags = 0
    session.displayData.name = session_name
    handle = wintypes.HANDLE()
    status = int(
        dll.FwpmEngineOpen0(
            None, _RPC_C_AUTHN_WINNT, None, ctypes.byref(session), ctypes.byref(handle)
        )
    )
    if status != 0 or not handle.value:
        return None, status or 1
    return dll, handle


def _close_wfp_engine(dll: ctypes.WinDLL, handle: wintypes.HANDLE) -> None:
    dll.FwpmEngineClose0(handle)


def _named_filter_ids(
    dll: ctypes.WinDLL, engine: wintypes.HANDLE, rule_name: str = RULE_NAME
) -> list[int] | None:
    enum_handle = wintypes.HANDLE()
    status = int(dll.FwpmFilterCreateEnumHandle0(engine, None, ctypes.byref(enum_handle)))
    if status != 0:
        return None
    found: list[int] = []
    try:
        while True:
            entries = ctypes.POINTER(ctypes.POINTER(FWPM_FILTER0))()
            count = ctypes.c_uint32()
            status = int(
                dll.FwpmFilterEnum0(
                    engine, enum_handle, 64, ctypes.byref(entries), ctypes.byref(count)
                )
            )
            if status != 0:
                return None
            if count.value == 0:
                break
            try:
                for index in range(int(count.value)):
                    filt = entries[index].contents
                    name = filt.displayData.name or ""
                    if name == rule_name:
                        found.append(int(filt.filterId))
            finally:
                pointer = ctypes.cast(entries, ctypes.c_void_p)
                dll.FwpmFreeMemory0(ctypes.byref(pointer))
            if count.value < 64:
                break
        return found
    finally:
        dll.FwpmFilterDestroyEnumHandle0(engine, enum_handle)


def _delete_wfp_named_filters(rule_name: str = RULE_NAME) -> tuple[int, str]:
    opened = _open_wfp_engine(rule_name)
    if opened[0] is None:
        return int(opened[1]), "wfp engine open failed"
    dll, engine = opened
    try:
        ids = _named_filter_ids(dll, engine, rule_name)
        if ids is None:
            return 1, "wfp filter enum failed"
        for filter_id in ids:
            status = int(dll.FwpmFilterDeleteById0(engine, ctypes.c_uint64(filter_id)))
            if status != 0:
                return status, "wfp filter delete failed"
        return 0, ""
    finally:
        _close_wfp_engine(dll, engine)


def _wfp_filters_present(rule_name: str = RULE_NAME) -> bool | None:
    opened = _open_wfp_engine(rule_name)
    if opened[0] is None:
        return None
    dll, engine = opened
    try:
        ids = _named_filter_ids(dll, engine, rule_name)
        if ids is None:
            return None
        return bool(ids)
    finally:
        _close_wfp_engine(dll, engine)


def _com_vtbl(obj: ctypes.c_void_p) -> ctypes.Array:
    raw = ctypes.cast(int(obj.value or 0), ctypes.POINTER(ctypes.c_void_p))
    return ctypes.cast(raw[0], ctypes.POINTER(ctypes.c_void_p))


def _com_release(obj: ctypes.c_void_p) -> None:
    if not obj.value:
        return
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(_com_vtbl(obj)[2])
    release(obj)


def _legacy_firewall_rule_present() -> bool | None:
    ole32 = ctypes.OleDLL("ole32")
    oleaut32 = ctypes.WinDLL("oleaut32")
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.HRESULT
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.HRESULT
    oleaut32.SysAllocString.argtypes = [wintypes.LPCWSTR]
    oleaut32.SysAllocString.restype = ctypes.c_void_p
    oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
    oleaut32.SysFreeString.restype = None
    init = int(ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED) & 0xFFFFFFFF)
    if init not in {_S_OK, _S_FALSE, _RPC_E_CHANGED_MODE}:
        return None
    policy = ctypes.c_void_p()
    rules = ctypes.c_void_p()
    try:
        hr = int(
            ole32.CoCreateInstance(
                ctypes.byref(_CLSID_NET_FW_POLICY2),
                None,
                _CLSCTX_INPROC_SERVER,
                ctypes.byref(_IID_NET_FW_POLICY2),
                ctypes.byref(policy),
            )
            & 0xFFFFFFFF
        )
        if hr != 0 or not policy.value:
            return None
        get_rules = ctypes.WINFUNCTYPE(
            ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        )(_com_vtbl(policy)[18])
        if int(get_rules(policy, ctypes.byref(rules)) & 0xFFFFFFFF) != 0 or not rules.value:
            return None
        item = ctypes.WINFUNCTYPE(
            ctypes.HRESULT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(_com_vtbl(rules)[10])
        name = oleaut32.SysAllocString(RULE_NAME)
        rule = ctypes.c_void_p()
        try:
            hr = int(item(rules, name, ctypes.byref(rule)) & 0xFFFFFFFF)
        except OSError as exc:
            hr = int(getattr(exc, "winerror", 0) or 0) & 0xFFFFFFFF
        finally:
            oleaut32.SysFreeString(name)
        if rule.value:
            _com_release(rule)
            return True
        if hr in {_HRESULT_NOT_FOUND, 0x80070002}:
            return False
        return False if hr != 0 else None
    except Exception:
        return None
    finally:
        _com_release(rules)
        _com_release(policy)
        if init in {_S_OK, _S_FALSE}:
            ole32.CoUninitialize()


def _remove_legacy_firewall_rules() -> tuple[int, str]:
    """Drop Stage 3 Windows Firewall rules of the same name. Missing is success."""
    ole32 = ctypes.OleDLL("ole32")
    oleaut32 = ctypes.WinDLL("oleaut32")
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.HRESULT
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.HRESULT
    oleaut32.SysAllocString.argtypes = [wintypes.LPCWSTR]
    oleaut32.SysAllocString.restype = ctypes.c_void_p
    oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
    oleaut32.SysFreeString.restype = None
    init = int(ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED) & 0xFFFFFFFF)
    if init not in {_S_OK, _S_FALSE, _RPC_E_CHANGED_MODE}:
        return init or 1, "com init failed"
    policy = ctypes.c_void_p()
    rules = ctypes.c_void_p()
    try:
        hr = int(
            ole32.CoCreateInstance(
                ctypes.byref(_CLSID_NET_FW_POLICY2),
                None,
                _CLSCTX_INPROC_SERVER,
                ctypes.byref(_IID_NET_FW_POLICY2),
                ctypes.byref(policy),
            )
            & 0xFFFFFFFF
        )
        if hr != 0 or not policy.value:
            return hr or 1, "firewall policy missing"
        get_rules = ctypes.WINFUNCTYPE(
            ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        )(_com_vtbl(policy)[18])
        hr = int(get_rules(policy, ctypes.byref(rules)) & 0xFFFFFFFF)
        if hr != 0 or not rules.value:
            return hr or 1, "firewall rules missing"
        item = ctypes.WINFUNCTYPE(
            ctypes.HRESULT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(_com_vtbl(rules)[10])
        remove = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p)(
            _com_vtbl(rules)[9]
        )
        for _ in range(64):
            name = oleaut32.SysAllocString(RULE_NAME)
            rule = ctypes.c_void_p()
            try:
                try:
                    found = int(item(rules, name, ctypes.byref(rule)) & 0xFFFFFFFF)
                except OSError:
                    found = _HRESULT_NOT_FOUND
                if rule.value:
                    _com_release(rule)
                    rule = ctypes.c_void_p()
                if found != 0:
                    return 0, ""
                try:
                    removed = int(remove(rules, name) & 0xFFFFFFFF)
                except OSError as exc:
                    removed = int(getattr(exc, "winerror", 1) or 1) & 0xFFFFFFFF
                if removed != 0:
                    return removed, "legacy firewall rule remove failed"
            finally:
                oleaut32.SysFreeString(name)
        present = _legacy_firewall_rule_present()
        if present is False:
            return 0, ""
        return 1, "legacy firewall rule still present"
    except Exception as exc:
        return 1, str(exc)[:200]
    finally:
        _com_release(rules)
        _com_release(policy)
        if init in {_S_OK, _S_FALSE}:
            ole32.CoUninitialize()


def _fill_condition_uint8(condition: FWPM_FILTER_CONDITION0, field: GUID, value: int) -> None:
    condition.fieldKey = field
    condition.matchType = _FWP_MATCH_EQUAL
    condition.conditionValue.type = _FWP_UINT8
    condition.conditionValue.uint8 = value


def _fill_condition_uint16(condition: FWPM_FILTER_CONDITION0, field: GUID, value: int) -> None:
    condition.fieldKey = field
    condition.matchType = _FWP_MATCH_EQUAL
    condition.conditionValue.type = _FWP_UINT16
    condition.conditionValue.uint16 = value


def _fill_condition_luid(
    condition: FWPM_FILTER_CONDITION0, field: GUID, luid: ctypes.c_uint64
) -> None:
    condition.fieldKey = field
    condition.matchType = _FWP_MATCH_EQUAL
    condition.conditionValue.type = _FWP_UINT64
    condition.conditionValue.uint64 = ctypes.addressof(luid)


def _fill_condition_v6_prefix(
    condition: FWPM_FILTER_CONDITION0, field: GUID, mask: FWP_V6_ADDR_AND_MASK
) -> None:
    condition.fieldKey = field
    condition.matchType = _FWP_MATCH_PREFIX
    condition.conditionValue.type = _FWP_V6_ADDR_MASK
    condition.conditionValue.pointer = ctypes.addressof(mask)


def _add_one_filter(
    dll: ctypes.WinDLL, engine: wintypes.HANDLE, spec: Port53FilterSpec
) -> tuple[int, int]:
    conditions = (FWPM_FILTER_CONDITION0 * 3)()
    luid = ctypes.c_uint64(int(spec.luid))
    _fill_condition_uint8(conditions[0], _CONDITION_IP_PROTOCOL, int(spec.protocol))
    _fill_condition_uint16(conditions[1], _CONDITION_IP_REMOTE_PORT, int(spec.remote_port))
    _fill_condition_luid(conditions[2], _CONDITION_IP_LOCAL_INTERFACE, luid)
    filt = FWPM_FILTER0()
    filt.displayData.name = spec.display_name
    filt.layerKey = _LAYER_BY_NAME[spec.layer]
    filt.subLayerKey = _SUBLAYER_UNIVERSAL
    filt.weight.type = _FWP_EMPTY
    filt.numFilterConditions = 3
    filt.filterCondition = ctypes.cast(conditions, ctypes.POINTER(FWPM_FILTER_CONDITION0))
    filt.action.type = _FWP_ACTION_BLOCK
    filter_id = ctypes.c_uint64(0)
    status = int(
        dll.FwpmFilterAdd0(engine, ctypes.byref(filt), None, ctypes.byref(filter_id))
    )
    return status, int(filter_id.value)


def _add_filters_for_luid(
    dll: ctypes.WinDLL, engine: wintypes.HANDLE, luid: int
) -> tuple[bool, int, str]:
    added: list[int] = []
    for spec in port53_filter_specs(luid):
        status, filter_id = _add_one_filter(dll, engine, spec)
        if status != 0:
            for item in added:
                dll.FwpmFilterDeleteById0(engine, ctypes.c_uint64(item))
            return False, status, "wfp filter add failed"
        added.append(filter_id)
    return True, 0, ""


def _arm_port53_filters(aliases: list[str], rows: list[IfRow]) -> tuple[int, str, list[str]]:
    """Add persistent WFP blocks. Skip an alias whose LUID cannot take a filter."""
    luids = _luid_by_alias(rows)
    opened = _open_wfp_engine()
    if opened[0] is None:
        return int(opened[1]), "wfp engine open failed", []
    dll, engine = opened
    armed: list[str] = []
    last_status = 0
    last_detail = ""
    try:
        for alias in aliases:
            luid = int(luids.get(alias.casefold()) or 0)
            if luid == 0:
                continue
            ok, status, detail = _add_filters_for_luid(dll, engine, luid)
            if not ok:
                last_status = status
                last_detail = detail
                continue
            armed.append(alias)
        if not armed:
            return last_status or 1, last_detail or "port 53 block added no filter", []
        return 0, "", armed
    finally:
        _close_wfp_engine(dll, engine)


def _clear_port53_filters() -> tuple[int, str]:
    wfp_code, wfp_detail = _delete_wfp_named_filters()
    legacy_code, legacy_detail = _remove_legacy_firewall_rules()
    if wfp_code != 0:
        return wfp_code, wfp_detail
    if legacy_code != 0:
        return legacy_code, legacy_detail
    return 0, ""


def _port53_block_present() -> bool | None:
    wfp = _wfp_filters_present()
    legacy = _legacy_firewall_rule_present()
    if wfp is True or legacy is True:
        return True
    if wfp is False and legacy is False:
        return False
    return None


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
        clear_code, clear_detail = _clear_port53_filters()
        if clear_code != 0:
            if clear_detail:
                helper_logger().warning(
                    "port 53 block failed code=%s %s", clear_code, clear_detail
                )
            else:
                helper_logger().warning("port 53 block failed code=%s", clear_code)
            return []
        code, detail, armed = _arm_port53_filters(aliases, rows)
        if code != 0 or not armed:
            if detail:
                helper_logger().warning("port 53 block failed code=%s %s", code, detail)
            else:
                helper_logger().warning("port 53 block failed code=%s", code)
            return []
        helper_logger().info("port 53 block armed")
        return armed
    except Exception:
        helper_logger().exception("port 53 block failed")
        return []


def _clear_absent_is_success(code: int, detail: str) -> bool:
    if code == 0:
        return True
    folded = (detail or "").casefold()
    if "not found" in folded:
        return True
    present = _port53_block_present()
    return present is False


def clear_port53_block() -> None:
    """Remove the block. Safe when the rules are already gone."""
    try:
        code, detail = _clear_port53_filters()
        if _clear_absent_is_success(code, detail):
            return
        if detail:
            helper_logger().warning("port 53 block clear failed code=%s %s", code, detail)
        else:
            helper_logger().warning("port 53 block clear failed code=%s", code)
    except Exception:
        helper_logger().exception("port 53 block clear failed")


def _add_one_ipv6_filter(
    dll: ctypes.WinDLL, engine: wintypes.HANDLE, spec: Ipv6FilterSpec
) -> tuple[int, int]:
    conditions = (FWPM_FILTER_CONDITION0 * 2)()
    mask = FWP_V6_ADDR_AND_MASK()
    for index, item in enumerate(_INTERNET_IPV6):
        mask.addr[index] = item
    mask.prefixLength = int(spec.prefix_length)
    luid = ctypes.c_uint64(int(spec.luid))
    _fill_condition_v6_prefix(conditions[0], _CONDITION_IP_REMOTE_ADDRESS, mask)
    _fill_condition_luid(conditions[1], _CONDITION_IP_LOCAL_INTERFACE, luid)
    filt = FWPM_FILTER0()
    filt.displayData.name = spec.display_name
    filt.layerKey = _LAYER_BY_NAME[spec.layer]
    filt.subLayerKey = _SUBLAYER_UNIVERSAL
    filt.weight.type = _FWP_EMPTY
    filt.numFilterConditions = 2
    filt.filterCondition = ctypes.cast(conditions, ctypes.POINTER(FWPM_FILTER_CONDITION0))
    filt.action.type = _FWP_ACTION_BLOCK
    filter_id = ctypes.c_uint64(0)
    status = int(
        dll.FwpmFilterAdd0(engine, ctypes.byref(filt), None, ctypes.byref(filter_id))
    )
    return status, int(filter_id.value)


def _add_ipv6_filters_for_luid(
    dll: ctypes.WinDLL, engine: wintypes.HANDLE, luid: int
) -> tuple[bool, int, str]:
    added: list[int] = []
    for spec in ipv6_filter_specs(luid):
        status, filter_id = _add_one_ipv6_filter(dll, engine, spec)
        if status != 0:
            for item in added:
                dll.FwpmFilterDeleteById0(engine, ctypes.c_uint64(item))
            return False, status, "wfp filter add failed"
        added.append(filter_id)
    return True, 0, ""


def _arm_ipv6_filters(aliases: list[str], rows: list[IfRow]) -> tuple[int, str, list[str]]:
    """Add persistent WFP IPv6 blocks. Skip an alias whose LUID cannot take a filter."""
    luids = _luid_by_alias(rows)
    opened = _open_wfp_engine(IPV6_RULE_NAME)
    if opened[0] is None:
        return int(opened[1]), "wfp engine open failed", []
    dll, engine = opened
    armed: list[str] = []
    last_status = 0
    last_detail = ""
    try:
        for alias in aliases:
            luid = int(luids.get(alias.casefold()) or 0)
            if luid == 0:
                continue
            ok, status, detail = _add_ipv6_filters_for_luid(dll, engine, luid)
            if not ok:
                last_status = status
                last_detail = detail
                continue
            armed.append(alias)
        if not armed:
            return last_status or 1, last_detail or "ipv6 block added no filter", []
        return 0, "", armed
    finally:
        _close_wfp_engine(dll, engine)


def _clear_ipv6_filters() -> tuple[int, str]:
    return _delete_wfp_named_filters(IPV6_RULE_NAME)


def _ipv6_block_present() -> bool | None:
    return _wfp_filters_present(IPV6_RULE_NAME)


def arm_ipv6_block() -> list[str]:
    """Add the internet IPv6 block. Empty when nothing is blocked."""
    try:
        rows = read_if_rows()
        types = read_address_types()
        if rows is None or types is None:
            helper_logger().warning("ipv6 block skipped")
            return []
        aliases = select_port53_aliases(rows, types)
        if not aliases:
            helper_logger().warning("ipv6 block skipped")
            return []
        clear_code, clear_detail = _clear_ipv6_filters()
        if clear_code != 0:
            if clear_detail:
                helper_logger().warning(
                    "ipv6 block failed code=%s %s", clear_code, clear_detail
                )
            else:
                helper_logger().warning("ipv6 block failed code=%s", clear_code)
            return []
        code, detail, armed = _arm_ipv6_filters(aliases, rows)
        if code != 0 or not armed:
            if detail:
                helper_logger().warning("ipv6 block failed code=%s %s", code, detail)
            else:
                helper_logger().warning("ipv6 block failed code=%s", code)
            return []
        helper_logger().info("ipv6 block armed")
        return armed
    except Exception:
        helper_logger().exception("ipv6 block failed")
        return []


def _clear_ipv6_absent_is_success(code: int, detail: str) -> bool:
    if code == 0:
        return True
    folded = (detail or "").casefold()
    if "not found" in folded:
        return True
    present = _ipv6_block_present()
    return present is False


def clear_ipv6_block() -> None:
    """Remove the internet IPv6 block. Safe when the filters are already gone."""
    try:
        code, detail = _clear_ipv6_filters()
        if _clear_ipv6_absent_is_success(code, detail):
            return
        if detail:
            helper_logger().warning("ipv6 block clear failed code=%s %s", code, detail)
        else:
            helper_logger().warning("ipv6 block clear failed code=%s", code)
    except Exception:
        helper_logger().exception("ipv6 block clear failed")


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
