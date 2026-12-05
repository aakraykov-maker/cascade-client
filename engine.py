"""sing-box sidecar for this cascade: plain VLESS TCP, TUN, destination sniffing.

Binary: official sing-box v1.14.7 windows-amd64 from
https://github.com/SagerNet/sing-box/releases/download/v1.14.7/sing-box-1.14.7-windows-amd64.zip
SHA-256 61b1041bf371c8c275fca15987419110a1a4f4fae3221d89b40c6b4b84cb9924
Bundled next to the app when the installer is built; otherwise downloaded on first run.
Do not commit sing-box.exe.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

RELEASE_TAG = "v1.14.7"
RELEASE_ZIP = "sing-box-1.14.7-windows-amd64.zip"
RELEASE_URL = (
    "https://github.com/SagerNet/sing-box/releases/download/"
    f"{RELEASE_TAG}/{RELEASE_ZIP}"
)
RELEASE_SHA256 = "61b1041bf371c8c275fca15987419110a1a4f4fae3221d89b40c6b4b84cb9924"
USER_AGENT = "cascade-client/1.0"
FORBIDDEN_HOSTS = frozenset({"192.168.1.45", "odarkmo"})


class ProfileError(ValueError):
    pass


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


def _public_host(host: str) -> str:
    name = (host or "").strip().lower().rstrip(".")
    if name in FORBIDDEN_HOSTS or name.startswith("192.168.1.45"):
        raise ProfileError(
            "нужен публичный адрес каскада, не домашний 192.168.1.45"
        )
    return host


def parse_vless_link(raw: str) -> VlessProfile:
    text = raw.strip()
    parsed = urlparse(text)
    if parsed.scheme.lower() != "vless":
        raise ProfileError("нужна ссылка vless://")
    uid = unquote(parsed.username or "")
    host = _public_host(parsed.hostname or "")
    port = parsed.port or 0
    if not uid or not host or not port:
        raise ProfileError("в ссылке нет сервера, порта или id")
    if not _looks_like_uuid(uid):
        raise ProfileError("id в ссылке не похож на UUID")
    query = parse_qs(parsed.query)
    security = (query.get("security") or ["none"])[0].lower()
    network = (query.get("type") or ["tcp"])[0].lower()
    if security not in ("none", "0", ""):
        raise ProfileError("этот клиент принимает только VLESS без TLS")
    if network != "tcp":
        raise ProfileError("этот клиент принимает только VLESS TCP")
    remark = unquote(parsed.fragment or "") or "Каскад"
    return VlessProfile(host=host, port=int(port), uuid=uid, remark=remark)


def _vnext_user(outbound: dict) -> tuple[str, int, str]:
    if outbound.get("protocol") != "vless":
        raise ProfileError("в JSON нет исходящего VLESS")
    stream = outbound.get("streamSettings") or {}
    network = (stream.get("network") or "tcp").lower()
    security = (stream.get("security") or "none").lower()
    if network != "tcp" or security not in ("none", ""):
        raise ProfileError("этот клиент принимает только VLESS TCP без TLS")
    settings = outbound.get("settings") or {}
    vnext = (settings.get("vnext") or [None])[0]
    if not isinstance(vnext, dict):
        raise ProfileError("JSON VLESS без vnext")
    users = vnext.get("users") or [None]
    user = users[0] if users else None
    if not isinstance(user, dict):
        raise ProfileError("JSON VLESS без пользователя")
    host = _public_host(str(vnext.get("address") or ""))
    port = int(vnext.get("port") or 0)
    uid = str(user.get("id") or "")
    if not host or not port or not _looks_like_uuid(uid):
        raise ProfileError("JSON VLESS неполный")
    return host, port, uid


def parse_xray_json(raw: str) -> VlessProfile:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProfileError("файл не JSON") from exc
    if not isinstance(data, dict):
        raise ProfileError("JSON неожиданной формы")
    if isinstance(data.get("outbounds"), list):
        for outbound in data["outbounds"]:
            if isinstance(outbound, dict) and outbound.get("protocol") == "vless":
                host, port, uid = _vnext_user(outbound)
                remark = str(data.get("remarks") or outbound.get("tag") or "Каскад")
                return VlessProfile(host=host, port=port, uuid=uid, remark=remark)
    if str(data.get("protocol") or "") == "vless":
        host, port, uid = _vnext_user(data)
        return VlessProfile(host=host, port=port, uuid=uid, remark="Каскад")
    raise ProfileError("в JSON нет VLESS")


def parse_profile_text(raw: str) -> VlessProfile:
    text = raw.strip()
    if not text:
        raise ProfileError("пустой профиль")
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


def build_singbox_config(profile: VlessProfile, bypass_paths: list[str] | None = None) -> dict:
    server_cidr = f"{profile.host}/32"
    rules: list[dict] = [
        {
            "action": "sniff",
            "timeout": "300ms",
            "sniffer": ["tls", "http", "quic"],
        },
        {"ip_cidr": [server_cidr], "outbound": "direct"},
        {"ip_is_private": True, "outbound": "direct"},
    ]
    names = process_names(bypass_paths)
    if names:
        # These exe names leave through the physical NIC. Everything else stays on proxy.
        rules.append({"process_name": names, "outbound": "direct"})
    return {
        "log": {"level": "warn", "timestamp": True},
        "dns": {"servers": [{"type": "local", "tag": "local"}]},
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "interface_name": "cascade",
                "address": ["172.19.0.1/30"],
                "mtu": 1280,
                "auto_route": True,
                "strict_route": True,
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
            raise RuntimeError("в архиве sing-box нет sing-box.exe")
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
            raise RuntimeError("контрольная сумма архива sing-box не совпала")
        _extract_engine(zip_path)
    if not engine_exe().is_file():
        raise RuntimeError("не удалось получить sing-box.exe")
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
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = build_singbox_config(profile, bypass_paths)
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
