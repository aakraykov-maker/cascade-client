"""Public GitHub Release JSON for aakraykov-maker/cascade-client. No tokens."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from payload_security import (
    ASSET_NAME,
    GITHUB_OWNER,
    GITHUB_REPO,
    PayloadError,
    SIG_NAME,
    api_json,
    asset_download_url,
    download_url,
    find_named_asset,
)
from version import is_newer, is_test_version

PINNED_TAG = "v0.0.2"
RELEASE_ASSET = ASSET_NAME
API_BASE = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}"


def list_releases() -> list[dict]:
    data = api_json(f"{API_BASE}/releases?per_page=30")
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def release_version(item: dict) -> str:
    tag = str(item.get("tag_name") or "")
    return tag[1:] if tag[:1] in "vV" else tag


def find_asset(item: dict, name: str = RELEASE_ASSET) -> dict | None:
    return find_named_asset(item, name)


def release_by_tag(tag: str = PINNED_TAG) -> dict:
    data = api_json(f"{API_BASE}/releases/tags/{tag}")
    if not isinstance(data, dict):
        raise RuntimeError("GitHub release response was not an object")
    return data


def newest_release(current: str) -> dict | None:
    best: dict | None = None
    best_ver = current
    for item in list_releases():
        if item.get("draft") or item.get("prerelease"):
            continue
        ver = release_version(item)
        if is_test_version(ver):
            continue
        if not ver or find_asset(item) is None or find_asset(item, SIG_NAME) is None:
            continue
        if is_newer(ver, current) and (best is None or is_newer(ver, best_ver)):
            best = item
            best_ver = ver
    return best


def download_asset(
    asset: dict,
    dest: Path,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    url = asset_download_url(asset)
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = download_url(url)
    dest.write_bytes(data)
    if progress:
        progress(len(data), len(data))
    return dest


def github_error_is_auth(exc: BaseException) -> bool:
    return False
