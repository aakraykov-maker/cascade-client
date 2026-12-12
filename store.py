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


def _bypass_path_of(item: object) -> str:
    if isinstance(item, dict):
        return str(item.get("path") or "").strip()
    if isinstance(item, str):
        return item.strip()
    return ""


def _clean_bypass(raw: object) -> list[dict]:
    """Normalize bypass_exes. Legacy strings and dicts load; children is always false."""
    if not isinstance(raw, list):
        return []
    cleaned: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            path = _bypass_path_of(item)
        elif isinstance(item, str):
            path = item.strip()
        else:
            continue
        key = Path(path).name.casefold()
        if not key.endswith(".exe") or key in {".exe"} or key in seen:
            continue
        seen.add(key)
        cleaned.append({"path": path, "children": False})
    return cleaned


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
    script = Path(__file__).resolve().parent / "app.py"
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
    name = Path(chosen).name
    lang = get_language()
    if not name.lower().endswith(".exe") or name.lower() == ".exe":
        raise ValueError(t("need_exe", lang))
    items = _clean_bypass(data.get("bypass_exes"))
    if any(Path(item["path"]).name.lower() == name.lower() for item in items):
        raise ValueError(t("exe_exists", lang))
    items.append({"path": chosen, "children": False})
    data["bypass_exes"] = items
    save_settings(data)


def set_bypass_children(data: dict, path: str, children: bool) -> None:
    name = Path(str(path)).name.lower()
    items = _clean_bypass(data.get("bypass_exes"))
    for item in items:
        if Path(item["path"]).name.lower() == name:
            item["children"] = False
    data["bypass_exes"] = items
    save_settings(data)


def remove_bypass_exe(data: dict, path: str) -> None:
    name = Path(str(path)).name.lower()
    data["bypass_exes"] = [
        item
        for item in _clean_bypass(data.get("bypass_exes"))
        if Path(item["path"]).name.lower() != name
    ]
    save_settings(data)


def active_profile(data: dict) -> dict | None:
    aid = data.get("active_id")
    for item in data.get("profiles") or []:
        if item.get("id") == aid:
            return item
    if data.get("profiles"):
        return data["profiles"][0]
    return None


ADMIN_PROFILE_NAME = "admin"
TEST_UPDATE_PROFILE_NAMES = frozenset({ADMIN_PROFILE_NAME, "mylaptop"})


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
