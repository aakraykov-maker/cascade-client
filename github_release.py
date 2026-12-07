"""Public GitHub Release JSON for aakraykov-maker/cascade-client. No tokens."""

from __future__ import annotations

from payload_security import (
    ASSET_NAME,
    GITHUB_OWNER,
    GITHUB_REPO,
    api_json,
    find_named_asset,
)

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
