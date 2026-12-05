"""GitHub latest-release check and spawn of updater.py. Never touches settings."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from version import is_newer

REPO = "aakraykov-maker/cascade-client"
ASSET_NAME = "Cascade-payload.zip"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
USER_AGENT = "cascade-client-update"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class UpdateOffer:
    version: str
    asset_name: str
    download_url: str


def _settings_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(root) / "CascadeClient"


def _token() -> str:
    path = _settings_dir() / "github_token.txt"
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _api_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
    }
    token = _token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _download_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/octet-stream",
        "User-Agent": USER_AGENT,
    }
    token = _token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def offer_from_release(payload: object, local_version: str) -> UpdateOffer | None:
    if not isinstance(payload, dict):
        return None
    tag = str(payload.get("tag_name") or "").strip()
    if not tag:
        return None
    try:
        if not is_newer(tag, local_version):
            return None
    except (TypeError, ValueError):
        return None
    assets = payload.get("assets")
    if not isinstance(assets, list):
        return None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        if str(asset.get("name") or "") != ASSET_NAME:
            continue
        url = str(asset.get("browser_download_url") or asset.get("url") or "").strip()
        if not url:
            return None
        return UpdateOffer(version=tag, asset_name=ASSET_NAME, download_url=url)
    return None


def check_for_update(local_version: str) -> UpdateOffer | None:
    try:
        request = urllib.request.Request(LATEST_URL, headers=_api_headers())
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
        payload = json.loads(raw)
        return offer_from_release(payload, local_version)
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError, TypeError):
        return None


def _updater_script() -> Path:
    return Path(__file__).resolve().parent / "updater.py"


def _python_executable() -> str:
    if not getattr(sys, "frozen", False):
        return sys.executable
    found = shutil.which("python") or shutil.which("pythonw")
    if found:
        return found
    raise RuntimeError("cannot spawn updater.py without python; will not start Cascade.exe")


def apply_update(offer: UpdateOffer, install_dir: str | Path) -> None:
    dest = Path(install_dir)
    staging = Path(tempfile.mkdtemp(prefix="cascade-payload-"))
    zip_path = staging / ASSET_NAME
    request = urllib.request.Request(offer.download_url, headers=_download_headers())
    with urllib.request.urlopen(request, timeout=120) as response:
        zip_path.write_bytes(response.read())
    cmd = [
        _python_executable(),
        str(_updater_script()),
        str(zip_path),
        str(dest),
        str(os.getpid()),
    ]
    subprocess.Popen(
        cmd,
        close_fds=True,
        creationflags=CREATE_NO_WINDOW,
    )


def _self_test_parse() -> None:
    newer = {
        "tag_name": "v9.9.9",
        "assets": [
            {
                "name": ASSET_NAME,
                "browser_download_url": "https://example.invalid/Cascade-payload.zip",
            }
        ],
    }
    offer = offer_from_release(newer, "0.0.2")
    if offer is None or offer.version != "v9.9.9" or offer.download_url.endswith(".zip") is False:
        raise SystemExit("fail: newer tag should yield an offer")
    if offer.asset_name != ASSET_NAME:
        raise SystemExit("fail: asset_name")
    older = dict(newer)
    older["tag_name"] = "0.0.1"
    if offer_from_release(older, "0.0.2") is not None:
        raise SystemExit("fail: older tag must be None")
    same = dict(newer)
    same["tag_name"] = "v0.0.2"
    if offer_from_release(same, "0.0.2") is not None:
        raise SystemExit("fail: current tag must be None")
    missing = {"tag_name": "v9.9.9", "assets": []}
    if offer_from_release(missing, "0.0.2") is not None:
        raise SystemExit("fail: missing asset must be None")
    if offer_from_release({"tag_name": "v9.9.9"}, "0.0.2") is not None:
        raise SystemExit("fail: no assets list must be None")
    print("update parse tests ok")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--self-test"]:
        _self_test_parse()
        raise SystemExit(0)
    if args[:1] == ["--check"]:
        local = args[1] if len(args) > 1 else "0.0.2"
        offer = check_for_update(local)
        print("none" if offer is None else f"{offer.version} {offer.asset_name}")
        raise SystemExit(0)
    print("usage: update.py --self-test | --check [local_version]", file=sys.stderr)
    raise SystemExit(2)
