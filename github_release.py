"""Download GitHub Release assets. Token stays in the local data dir, never in git."""

from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from store import data_dir
from version import is_newer

GITHUB_OWNER = "aakraykov-maker"
GITHUB_REPO = "cascade-client"
RELEASE_ASSET = "DarkM-cascade-client-win64.zip"
PINNED_TAG = "v0.0.2"
USER_AGENT = "DarkM-cascade-client/0.0.2"
API_BASE = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}"
TOKEN_URL = "https://github.com/settings/tokens/new?scopes=repo&description=DarkM-cascade-client"
CTX = ssl.create_default_context()


def token_path() -> Path:
    return data_dir() / "github_token"


def save_token(token: str) -> None:
    text = token.strip()
    if not text:
        return
    path = token_path()
    path.write_text(text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def token_from_gh() -> str:
    exe = shutil.which("gh")
    if not exe:
        return ""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            [exe, "auth", "token"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            creationflags=flags,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def load_token() -> str:
    path = token_path()
    if path.is_file():
        text = path.read_text(encoding="utf-8").strip()
        if text:
            return text
    for key in ("CASCADE_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        text = os.environ.get(key, "").strip()
        if text:
            return text
    gh_token = token_from_gh()
    if gh_token:
        save_token(gh_token)
        return gh_token
    return ""


def _headers(token: str, accept: str) -> dict[str, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def api_json(url: str, token: str) -> object:
    request = urllib.request.Request(
        url, headers=_headers(token, "application/vnd.github+json")
    )
    with urllib.request.urlopen(request, timeout=45, context=CTX) as response:
        return json.loads(response.read().decode("utf-8"))


def list_releases(token: str) -> list[dict]:
    data = api_json(f"{API_BASE}/releases?per_page=30", token)
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def release_version(item: dict) -> str:
    tag = str(item.get("tag_name") or "")
    return tag[1:] if tag[:1] in "vV" else tag


def find_asset(item: dict, name: str = RELEASE_ASSET) -> dict | None:
    assets = item.get("assets")
    if not isinstance(assets, list):
        return None
    for asset in assets:
        if isinstance(asset, dict) and str(asset.get("name") or "") == name:
            return asset
    return None


def release_by_tag(token: str, tag: str = PINNED_TAG) -> dict:
    data = api_json(f"{API_BASE}/releases/tags/{tag}", token)
    if not isinstance(data, dict):
        raise RuntimeError("GitHub release response was not an object")
    return data


def newest_release(token: str, current: str) -> dict | None:
    best: dict | None = None
    best_ver = current
    for item in list_releases(token):
        if item.get("draft") or item.get("prerelease"):
            continue
        ver = release_version(item)
        if not ver or find_asset(item) is None:
            continue
        if is_newer(ver, current) and (best is None or is_newer(ver, best_ver)):
            best = item
            best_ver = ver
    return best


def download_asset(asset: dict, dest: Path, token: str, progress: Callable[[int, int], None] | None = None) -> Path:
    asset_id = asset.get("id")
    if not asset_id:
        raise RuntimeError("release asset has no id")
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"{API_BASE}/releases/assets/{asset_id}"
    request = urllib.request.Request(url, headers=_headers(token, "application/octet-stream"))
    with urllib.request.urlopen(request, timeout=120, context=CTX) as response:
        total = int(response.headers.get("Content-Length") or 0)
        got = 0
        with dest.open("wb") as out:
            while True:
                chunk = response.read(1024 * 64)
                if not chunk:
                    break
                out.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
    return dest


class AuthNeeded(RuntimeError):
    def __init__(self) -> None:
        super().__init__(TOKEN_URL)
        self.url = TOKEN_URL


def ensure_token(interactive: bool = False, ask: Callable[[], str] | None = None) -> str:
    token = load_token()
    if token:
        return token
    if not interactive:
        raise AuthNeeded()
    if ask is None:
        raise AuthNeeded()
    token = ask().strip()
    if not token:
        raise AuthNeeded()
    save_token(token)
    return token


def github_error_is_auth(exc: BaseException) -> bool:
    if isinstance(exc, AuthNeeded):
        return True
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in {401, 403, 404}
    return False
