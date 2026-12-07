"""Shared helper/service IPC constants and start-message validation.

Legacy AUTH_TOKEN is public and accepted only for op=quit and op=stop.
"""

from __future__ import annotations

import ctypes
import ipaddress
import os
import re
import secrets
import subprocess
import sys
import uuid
from ctypes import wintypes
from pathlib import Path

PIPE_NAME = r"\\.\pipe\DarkMCascadeEngine"
HELPER_HOST = "127.0.0.1"
HELPER_PORT = 41791
LEGACY_AUTH_TOKEN = "DarkMCascadeEngine"
HELPER_PROTO = 2
TASK_NAME = "DarkMCascadeEngine"
SERVICE_NAME = "DarkMCascadeEngine"
SERVICE_DISPLAY = "DarkM Cascade Engine"
APP_DATA_NAME = "DarkMCascade"
PROGRAMFILES_DIR = "DarkM Cascade"
GUI_EXE_NAME = "Cascade.exe"
SECRET_NAME = "helper.secret"
RUN_DIR_NAME = "run"
RUN_CONFIG_NAME = "sing-box.json"
SID_FILE_NAME = "install.sid"
MAX_BYPASS_NAMES = 200
BYPASS_NAME_RE = re.compile(r"^[A-Za-z0-9._ -]{1,64}\.exe$")
_RFC1123_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
START_ALLOWED_KEYS = frozenset({"op", "auth", "host", "port", "uuid", "bypass", "lan_direct"})
START_FORBIDDEN_KEYS = frozenset({"config", "path", "file"})
SID_SYSTEM = "S-1-5-18"
SID_ADMINS = "S-1-5-32-544"
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
MAX_MESSAGE_BYTES = 1_000_000

AUTH_TOKEN = LEGACY_AUTH_TOKEN


def helper_data_dir() -> Path:
    root = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
    return Path(root) / APP_DATA_NAME


def helper_secret_path() -> Path:
    return helper_data_dir() / SECRET_NAME


def helper_run_dir() -> Path:
    return helper_data_dir() / RUN_DIR_NAME


def helper_run_config_path() -> Path:
    return helper_run_dir() / RUN_CONFIG_NAME


def install_sid_path() -> Path:
    return helper_data_dir() / SID_FILE_NAME


def service_install_dir() -> Path:
    root = os.environ.get("PROGRAMFILES") or r"C:\Program Files"
    return Path(root) / PROGRAMFILES_DIR


def helper_install_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def is_valid_host(host: str) -> bool:
    if not isinstance(host, str):
        return False
    text = host.strip()
    if not text or len(text) > 253:
        return False
    if text.startswith("[") and text.endswith("]") and len(text) >= 4:
        text = text[1:-1]
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        pass
    name = text[:-1] if text.endswith(".") else text
    if not name or len(name) > 253:
        return False
    return all(_RFC1123_LABEL.fullmatch(label) for label in name.split("."))


def is_canonical_uuid(value: str) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return str(parsed) == value


def is_valid_bypass_name(name: str) -> bool:
    return isinstance(name, str) and bool(BYPASS_NAME_RE.fullmatch(name))


def parse_start_fields(message: dict) -> tuple[dict | None, str | None]:
    keys = set(message)
    if keys & START_FORBIDDEN_KEYS:
        return None, "refused"
    extra = keys - START_ALLOWED_KEYS
    if extra:
        return None, "unknown field"
    host = message.get("host")
    if not is_valid_host(host if isinstance(host, str) else ""):
        return None, "bad host"
    port = message.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        return None, "bad port"
    uid = message.get("uuid")
    if not is_canonical_uuid(uid if isinstance(uid, str) else ""):
        return None, "bad uuid"
    if "bypass" not in message:
        names: list[str] = []
    else:
        raw = message.get("bypass")
        if not isinstance(raw, list) or len(raw) > MAX_BYPASS_NAMES:
            return None, "bad bypass"
        names = []
        for item in raw:
            if not is_valid_bypass_name(item):
                return None, "bad bypass"
            names.append(item)
    if "lan_direct" not in message:
        lan_direct = False
    else:
        lan_direct = message.get("lan_direct")
        if not isinstance(lan_direct, bool):
            return None, "bad lan_direct"
    host_text = host.strip() if isinstance(host, str) else host
    return {
        "host": host_text,
        "port": port,
        "uuid": uid,
        "bypass": names,
        "lan_direct": lan_direct,
    }, None


def read_helper_secret() -> str:
    try:
        return helper_secret_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def helper_auth_token() -> str:
    secret = read_helper_secret()
    return secret if secret else LEGACY_AUTH_TOKEN


def proto_is_current(reply: dict | None) -> bool:
    if not isinstance(reply, dict) or not reply.get("ok"):
        return False
    try:
        return int(reply.get("proto") or 0) >= HELPER_PROTO
    except (TypeError, ValueError):
        return False


def _process_user_sid(token_handle: int | None = None) -> str:
    kernel32 = ctypes.windll.kernel32
    advapi32 = ctypes.windll.advapi32
    owned = False
    token = wintypes.HANDLE()
    if token_handle is None:
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)
        ):
            raise OSError("OpenProcessToken failed")
        owned = True
        handle = token.value
    else:
        handle = token_handle
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(handle, _TOKEN_USER, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)

        class SID_AND_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

        class TOKEN_USER(ctypes.Structure):
            _fields_ = [("User", SID_AND_ATTRIBUTES)]

        if not advapi32.GetTokenInformation(
            handle, _TOKEN_USER, buf, size, ctypes.byref(size)
        ):
            raise OSError("GetTokenInformation failed")
        user = ctypes.cast(buf, ctypes.POINTER(TOKEN_USER)).contents
        sid_str = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(user.User.Sid, ctypes.byref(sid_str)):
            raise OSError("ConvertSidToStringSidW failed")
        try:
            return str(sid_str.value or "")
        finally:
            kernel32.LocalFree(sid_str)
    finally:
        if owned:
            kernel32.CloseHandle(token)


def installing_user_sid() -> str:
    path = install_sid_path()
    try:
        stored = path.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    except OSError:
        pass
    return _process_user_sid()


def save_installing_user_sid(sid: str) -> None:
    path = install_sid_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sid + "\n", encoding="utf-8")
    apply_admin_acl(path, user_read_sid=sid)


def _icacls(path: Path, extra: list[str]) -> None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        ["icacls", str(path), *extra],
        capture_output=True,
        check=False,
        creationflags=flags,
    )
    if completed.returncode != 0:
        raise RuntimeError("acl failed")


def apply_admin_acl(path: Path, *, user_read_sid: str = "") -> None:
    _icacls(path, ["/inheritance:r"])
    _icacls(path, ["/grant:r", f"*{SID_SYSTEM}:(F)"])
    _icacls(path, ["/grant:r", f"*{SID_ADMINS}:(F)"])
    if user_read_sid:
        _icacls(path, ["/grant:r", f"*{user_read_sid}:(R)"])


def ensure_run_dir() -> Path:
    dest = helper_run_dir()
    dest.mkdir(parents=True, exist_ok=True)
    apply_admin_acl(dest)
    return dest


def ensure_helper_secret() -> str:
    path = helper_secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    sid = installing_user_sid()
    apply_admin_acl(path.parent)
    existing = read_helper_secret()
    if existing:
        apply_admin_acl(path, user_read_sid=sid)
        return existing
    value = secrets.token_urlsafe(32)
    path.write_text(value + "\n", encoding="utf-8")
    apply_admin_acl(path, user_read_sid=sid)
    return value


def process_image_path(pid: int) -> Path | None:
    if pid <= 0:
        return None
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        if not ok:
            return None
        return Path(buf.value)
    finally:
        kernel32.CloseHandle(handle)


def installed_gui_exe() -> Path:
    return helper_install_dir() / GUI_EXE_NAME


def image_is_cascade(path: Path | None) -> bool:
    if path is None:
        return False
    if not path.is_absolute():
        return False
    try:
        return path.resolve() == installed_gui_exe().resolve()
    except OSError:
        return False
