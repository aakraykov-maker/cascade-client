"""Signed update manifest. Version comparison stays in version.py."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from payload_security import PayloadError, verify_detached_signature
from version import is_newer, is_test_version, strip_release_tag

MANIFEST_NAME = "manifest.json"
MANIFEST_SIG_NAME = "manifest.json.sig"


def channel_for_version(version: str) -> str:
    return "test" if is_test_version(version) else "stable"


def zip_digest(zip_path: Path) -> tuple[str, int]:
    data = Path(zip_path).read_bytes()
    return hashlib.sha256(data).hexdigest(), len(data)


def build_manifest(version: str, zip_path: Path) -> dict:
    sha, size = zip_digest(zip_path)
    return {
        "version": strip_release_tag(version),
        "channel": channel_for_version(version),
        "zip_sha256": sha,
        "size": size,
    }


def manifest_bytes(payload: dict) -> bytes:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


def parse_manifest(raw: bytes) -> dict:
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise PayloadError("manifest is not an object")
    version = strip_release_tag(str(data.get("version") or ""))
    channel = str(data.get("channel") or "")
    sha = str(data.get("zip_sha256") or "").lower()
    try:
        size = int(data.get("size"))
    except (TypeError, ValueError) as exc:
        raise PayloadError("manifest size") from exc
    if not version or channel not in {"test", "stable"} or len(sha) != 64 or size < 0:
        raise PayloadError("manifest fields")
    return {
        "version": version,
        "channel": channel,
        "zip_sha256": sha,
        "size": size,
    }


def verify_manifest(raw: bytes, signature: bytes) -> dict:
    verify_detached_signature(raw, signature)
    return parse_manifest(raw)


def accept_manifest(
    manifest: dict,
    release_tag: str,
    *,
    allow_test: bool,
    zip_sha: str,
    zip_size: int,
    installed: str,
) -> None:
    if manifest["version"] != strip_release_tag(release_tag):
        raise PayloadError("manifest version mismatch")
    if manifest["channel"] == "test" and not allow_test:
        raise PayloadError("channel not allowed")
    if manifest["channel"] == "stable" and is_test_version(release_tag):
        raise PayloadError("channel swap")
    if manifest["zip_sha256"] != zip_sha.lower() or int(manifest["size"]) != int(zip_size):
        raise PayloadError("zip digest mismatch")
    if not is_newer(manifest["version"], installed):
        raise PayloadError("not newer")
