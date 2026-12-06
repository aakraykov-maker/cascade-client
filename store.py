"""Persisted profiles and autostart / autoconnect. No keys in logs."""

from __future__ import annotations

import json
import os
import sys
import uuid
import winreg
from pathlib import Path

from i18n import t

APP_NAME = "DarkM cascade-client"
RUN_VALUE = "CascadeClient"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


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
        "minimize_on_close": False,
    }


def load_settings() -> dict:
    path = settings_path()
    if not path.is_file():
        data = default_settings()
        save_settings(data)
        return data
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default_settings()
    if not isinstance(loaded, dict):
        return default_settings()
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
    data["minimize_on_close"] = bool(loaded.get("minimize_on_close", False))
    for key, value in loaded.items():
        if key not in data:
            data[key] = value
    return data


def _parse_language(raw: object) -> str:
    text = str(raw or "").strip().lower()
    if text == "en":
        return "en"
    return "ru"


def get_language() -> str:
    if not settings_path().is_file():
        return "ru"
    try:
        loaded = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "ru"
    if not isinstance(loaded, dict) or "language" not in loaded:
        return "ru"
    return _parse_language(loaded.get("language"))


def set_language(code: str) -> None:
    data = load_settings()
    data["language"] = _parse_language(code)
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
    path = settings_path()
    merged: dict = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                merged.update(existing)
        except (OSError, json.JSONDecodeError):
            pass
    merged.update(data)
    merged["language"] = _parse_language(merged.get("language"))
    if "bypass_exes" in merged:
        merged["bypass_exes"] = _clean_bypass(merged.get("bypass_exes"))
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    script = Path(__file__).resolve().parent / "app.py"
    return f'"{sys.executable}" "{script}"'


def apply_autostart(enabled: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass


def autostart_is_registered() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, RUN_VALUE)
            return bool(value)
    except OSError:
        return False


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
