"""Persisted profiles and autostart / autoconnect. No keys in logs."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import uuid
import winreg
from pathlib import Path
from urllib.parse import unquote, urlparse

from bypass_rules import normalize_cidr, normalize_domain, validate_cidr_list, validate_domain_list
from client_log import gui_logger
from i18n import t

_language_cache: str | None = None
LOAD_WARNING = ""

APP_NAME = "DarkM cascade-client"
RUN_VALUE = "CascadeClient"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
_APPROVED_ENABLED = bytes([0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])


def data_dir() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CascadeClient"
    root.mkdir(parents=True, exist_ok=True)
    return root


def settings_path() -> Path:
    return data_dir() / "settings.json"


def runtime_config_path() -> Path:
    return data_dir() / "run.json"


def default_settings() -> dict:
    return {
        "autostart": True,
        "autoconnect": True,
        "active_id": "",
        "profiles": [],
        "bypass_exes": [],
        "bypass_domains": [],
        "bypass_cidrs": [],
        "language": "ru",
        "lan_direct": False,
    }


def _parse_settings_file(path: Path) -> dict | None:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(loaded, dict):
        return None
    return loaded


def load_settings() -> dict:
    global LOAD_WARNING, _language_cache
    LOAD_WARNING = ""
    path = settings_path()
    if not path.is_file():
        data = default_settings()
        save_settings(data)
        return data
    loaded = _parse_settings_file(path)
    if loaded is None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        corrupt = path.with_name(f"settings.corrupt-{stamp}.json")
        try:
            path.replace(corrupt)
        except OSError:
            gui_logger().exception("settings corrupt rename")
        bak = path.with_name("settings.json.bak")
        loaded = _parse_settings_file(bak)
        LOAD_WARNING = t("settings_corrupt", "ru")
        if loaded is None:
            data = default_settings()
            _language_cache = data["language"]
            return data
        recovered = _settings_from_loaded(loaded)
        save_settings(recovered)
        return recovered
    return _settings_from_loaded(loaded)


def _settings_from_loaded(loaded: dict) -> dict:
    global _language_cache
    data = default_settings()
    data["autostart"] = bool(loaded.get("autostart", True))
    data["autoconnect"] = bool(loaded.get("autoconnect", True))
    data["active_id"] = str(loaded.get("active_id") or "")
    profiles = loaded.get("profiles")
    if isinstance(profiles, list):
        data["profiles"] = [p for p in profiles if isinstance(p, dict) and p.get("id") and p.get("body")]
    data["bypass_exes"] = _clean_bypass(loaded.get("bypass_exes"))
    data["bypass_domains"] = _clean_domain_list(loaded.get("bypass_domains"))
    data["bypass_cidrs"] = _clean_cidr_list(loaded.get("bypass_cidrs"))
    data["language"] = _parse_language(loaded.get("language"))
    data["lan_direct"] = bool(loaded.get("lan_direct", False))
    for key, value in loaded.items():
        if key not in data:
            data[key] = value
    data.pop("minimize_on_close", None)
    _language_cache = data["language"]
    return data


def _parse_language(raw: object) -> str:
    text = str(raw or "").strip().lower()
    if text == "en":
        return "en"
    return "ru"


def get_language() -> str:
    global _language_cache
    if _language_cache is not None:
        return _language_cache
    if not settings_path().is_file():
        _language_cache = "ru"
        return "ru"
    loaded = _parse_settings_file(settings_path())
    if loaded is None or "language" not in loaded:
        _language_cache = "ru"
        return "ru"
    _language_cache = _parse_language(loaded.get("language"))
    return _language_cache


def set_language(code: str) -> None:
    global _language_cache
    data = load_settings()
    data["language"] = _parse_language(code)
    _language_cache = data["language"]
    save_settings(data)


_BYPASS_PATH_MAX = 32767
_BYPASS_NAME_BAD = '\\/:*?"<>|'


def _bypass_path_of(item: object) -> str:
    if isinstance(item, dict):
        return str(item.get("path") or "").strip()
    if isinstance(item, str):
        return item.strip()
    return ""


def bypass_is_full_path(path: str) -> bool:
    """True when the stored value is more than an exe basename."""
    text = str(path or "").strip()
    if not text:
        return False
    return Path(text).name != text


def bypass_full_path_key(path: str) -> str:
    """Windows identity for a full-path row: case and separators do not matter."""
    return os.path.normcase(os.path.normpath(str(path or "").strip()))


def _bypass_has_bad_chars(text: str) -> bool:
    return "\x00" in text or any(ord(ch) < 32 for ch in text)


def _bypass_exe_name_ok(name: str) -> bool:
    folded = name.casefold()
    if not folded.endswith(".exe") or folded == ".exe":
        return False
    if any(ch in name for ch in _BYPASS_NAME_BAD):
        return False
    return True


def bypass_full_path_ok(path: str) -> bool:
    """Absolute .exe path. Drive and UNC characters stay allowed."""
    text = str(path or "").strip()
    if not text or len(text) > _BYPASS_PATH_MAX or _bypass_has_bad_chars(text):
        return False
    if not bypass_is_full_path(text) or not _bypass_exe_name_ok(Path(text).name):
        return False
    normalized = text.replace("/", "\\")
    if normalized.startswith("\\\\"):
        return True
    return (
        len(normalized) >= 3
        and normalized[0].isalpha()
        and normalized[1] == ":"
        and normalized[2] == "\\"
    )


def bypass_basename_ok(path: str) -> bool:
    text = str(path or "").strip()
    if not text or len(text) > 200 or _bypass_has_bad_chars(text):
        return False
    if bypass_is_full_path(text):
        return False
    return _bypass_exe_name_ok(text)


def _bypass_row_key(path: str) -> tuple[str, str] | None:
    if bypass_is_full_path(path):
        if not bypass_full_path_ok(path):
            return None
        return ("full", bypass_full_path_key(path))
    if not bypass_basename_ok(path):
        return None
    return ("base", Path(path).name.casefold())


def _clean_bypass(raw: object) -> list[dict]:
    """Normalize bypass_exes. Legacy strings and dicts load; children is always false."""
    if not isinstance(raw, list):
        return []
    cleaned: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if isinstance(item, dict):
            path = _bypass_path_of(item)
        elif isinstance(item, str):
            path = item.strip()
        else:
            continue
        key = _bypass_row_key(path)
        if key is None or key in seen:
            continue
        seen.add(key)
        cleaned.append({"path": path, "children": False})
    return cleaned


def _string_list(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str)]


def _clean_domain_list(raw: object) -> list[str]:
    accepted, _rejected = validate_domain_list(_string_list(raw))
    return accepted


def _clean_cidr_list(raw: object) -> list[str]:
    accepted, _rejected = validate_cidr_list(_string_list(raw))
    return accepted


def save_settings(data: dict) -> None:
    global _language_cache
    path = settings_path()
    merged: dict = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                merged.update(existing)
        except (OSError, json.JSONDecodeError):
            gui_logger().exception("settings merge read")
    merged.update(data)
    merged["language"] = _parse_language(merged.get("language"))
    merged.pop("minimize_on_close", None)
    if "bypass_exes" in merged:
        merged["bypass_exes"] = _clean_bypass(merged.get("bypass_exes"))
    if "bypass_domains" in merged:
        merged["bypass_domains"] = _clean_domain_list(merged.get("bypass_domains"))
    if "bypass_cidrs" in merged:
        merged["bypass_cidrs"] = _clean_cidr_list(merged.get("bypass_cidrs"))
    text = json.dumps(merged, ensure_ascii=False, indent=2)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    bak = path.with_name("settings.json.bak")
    if path.is_file() and _parse_settings_file(path) is not None:
        try:
            shutil.copy2(path, bak)
        except OSError:
            gui_logger().exception("settings backup copy")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    _language_cache = _parse_language(merged.get("language"))


def launch_executable() -> str:
    if getattr(sys, "frozen", False):
        return sys.executable
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if pythonw.is_file():
        return str(pythonw)
    return sys.executable


def launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    script = Path(__file__).resolve().parent / "cascade_entry.py"
    return f'"{launch_executable()}" "{script}"'


def _set_startup_approved(enabled: bool) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, APPROVED_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_BINARY, _APPROVED_ENABLED)
            return
        try:
            winreg.DeleteValue(key, RUN_VALUE)
        except FileNotFoundError:
            pass


def apply_autostart(enabled: bool) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass
    _set_startup_approved(enabled)


def autostart_run_command() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, RUN_VALUE)
            return str(value or "")
    except OSError:
        return ""


def set_autostart_run_command(command: str) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, command)


def autostart_is_registered() -> bool:
    return bool(autostart_run_command())


def autostart_approved_first_byte() -> int | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, RUN_VALUE)
    except OSError:
        return None
    if kind != winreg.REG_BINARY or not value:
        return None
    return int(value[0])


def autostart_is_approved() -> bool:
    return autostart_approved_first_byte() == 0x02


def add_profile(data: dict, name: str, body: str) -> str:
    pid = str(uuid.uuid4())
    data["profiles"].append({"id": pid, "name": name, "body": body})
    data["active_id"] = pid
    save_settings(data)
    return pid


def remove_profile(data: dict, pid: str) -> None:
    data["profiles"] = [p for p in data["profiles"] if p.get("id") != pid]
    if data.get("active_id") == pid:
        data["active_id"] = data["profiles"][0]["id"] if data["profiles"] else ""
    save_settings(data)


def add_bypass_exe(data: dict, path: str) -> None:
    chosen = str(Path(path))
    lang = get_language()
    key = _bypass_row_key(chosen)
    if key is None:
        raise ValueError(t("need_exe", lang))
    items = _clean_bypass(data.get("bypass_exes"))
    if any(_bypass_row_key(item["path"]) == key for item in items):
        raise ValueError(t("exe_exists", lang))
    items.append({"path": chosen, "children": False})
    data["bypass_exes"] = items
    save_settings(data)


def set_bypass_children(data: dict, path: str, children: bool) -> None:
    key = _bypass_row_key(str(path).strip())
    items = _clean_bypass(data.get("bypass_exes"))
    for item in items:
        if key is not None and _bypass_row_key(item["path"]) == key:
            item["children"] = False
    data["bypass_exes"] = items
    save_settings(data)


def remove_bypass_exe(data: dict, path: str) -> None:
    key = _bypass_row_key(str(path).strip())
    data["bypass_exes"] = [
        item
        for item in _clean_bypass(data.get("bypass_exes"))
        if key is None or _bypass_row_key(item["path"]) != key
    ]
    save_settings(data)


def add_bypass_domain(settings: dict, raw: str) -> str | None:
    items = _clean_domain_list(settings.get("bypass_domains"))
    value, reason = normalize_domain(raw)
    if value is None:
        return reason if reason is not None else "bad_label"
    if value in items:
        return None
    accepted, rejected = validate_domain_list(items + [value])
    if rejected:
        return rejected[0][1]
    settings["bypass_domains"] = accepted
    save_settings(settings)
    return None


def remove_bypass_domain(settings: dict, raw: str) -> None:
    items = _clean_domain_list(settings.get("bypass_domains"))
    value, _reason = normalize_domain(raw)
    if value is not None:
        items = [item for item in items if item != value]
    settings["bypass_domains"] = items
    save_settings(settings)


def add_bypass_cidr(settings: dict, raw: str) -> str | None:
    items = _clean_cidr_list(settings.get("bypass_cidrs"))
    value, reason = normalize_cidr(raw)
    if value is None:
        return reason if reason is not None else "bad_cidr"
    if value in items:
        return None
    accepted, rejected = validate_cidr_list(items + [value])
    if rejected:
        return rejected[0][1]
    settings["bypass_cidrs"] = accepted
    save_settings(settings)
    return None


def remove_bypass_cidr(settings: dict, raw: str) -> None:
    items = _clean_cidr_list(settings.get("bypass_cidrs"))
    value, _reason = normalize_cidr(raw)
    if value is not None:
        items = [item for item in items if item != value]
    settings["bypass_cidrs"] = items
    save_settings(settings)


def active_profile(data: dict) -> dict | None:
    aid = data.get("active_id")
    for item in data.get("profiles") or []:
        if item.get("id") == aid:
            return item
    if data.get("profiles"):
        return data["profiles"][0]
    return None


ADMIN_PROFILE_NAME = "admin"
TEST_UPDATE_PROFILE_NAMES = frozenset({ADMIN_PROFILE_NAME, "mylaptop", "LapTopRazLom"})


def _exact_config_label(profile: dict | None, allowed: frozenset[str]) -> bool:
    """True when stored name or vless remark equals one allowed label (casefold, not a substring)."""
    if not isinstance(profile, dict):
        return False
    wanted = {item.casefold() for item in allowed}
    name = str(profile.get("name") or "").strip().casefold()
    if name in wanted:
        return True
    body = str(profile.get("body") or "").strip()
    if not body:
        return False
    remark = unquote(urlparse(body).fragment or "").strip().casefold()
    return remark in wanted


def is_admin_vpn_config(profile: dict | None) -> bool:
    """True when this VPN config is the owner profile named admin (remark / stored name)."""
    return _exact_config_label(profile, frozenset({ADMIN_PROFILE_NAME}))


def allows_test_update(profile: dict | None) -> bool:
    """True when a *test GitHub release may be offered for this VPN config."""
    return _exact_config_label(profile, TEST_UPDATE_PROFILE_NAMES)
