"""Signed payload manifest. Binds a GitHub tag to the zip hash, size, and channel."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from payload_security import PayloadError, sibling_sig_path, verify_detached_signature
from version import is_test_version, strip_release_tag

MANIFEST_NAME = "manifest.json"
MANIFEST_SIG_NAME = "manifest.json.sig"
CHANNEL_STABLE = "stable"
CHANNEL_TEST = "test"
ALLOWED_CHANNELS = frozenset({CHANNEL_STABLE, CHANNEL_TEST})


def file_sha256(path: Path) -> tuple[int, str]:
    """Hash a file in chunks. Does not return the file bytes."""
    hasher = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
            size += len(chunk)
    return size, hasher.hexdigest()


def channel_for_version(version: str) -> str:
    if is_test_version(version):
        return CHANNEL_TEST
    return CHANNEL_STABLE


def manifest_document(version: str, channel: str, zip_path: Path) -> dict[str, object]:
    size, digest = file_sha256(zip_path)
    return {
        "channel": channel,
        "size": size,
        "version": strip_release_tag(version),
        "zip_sha256": digest,
    }


def manifest_bytes(document: dict[str, object]) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"


def write_manifest(version: str, channel: str, zip_path: Path, dest: Path) -> Path:
    dest.write_bytes(manifest_bytes(manifest_document(version, channel, zip_path)))
    return dest


def load_signed_manifest(manifest_path: Path, sig_path: Path | None = None) -> dict:
    path = Path(manifest_path)
    signature = Path(sig_path) if sig_path is not None else sibling_sig_path(path)
    if not path.is_file() or not signature.is_file():
        raise PayloadError("manifest required")
    blob = path.read_bytes()
    verify_detached_signature(blob, signature.read_bytes())
    try:
        document = json.loads(blob.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise PayloadError("manifest required") from exc
    if not isinstance(document, dict):
        raise PayloadError("manifest required")
    return document


def check_manifest(
    document: object,
    *,
    tag: str,
    allow_test: bool,
    zip_path: Path,
) -> dict:
    """Reject a manifest whose version, channel, hash, or size does not match."""
    if not isinstance(document, dict):
        raise PayloadError("manifest required")
    version = document.get("version")
    channel = document.get("channel")
    digest = document.get("zip_sha256")
    size = document.get("size")
    if not isinstance(version, str) or not version.strip():
        raise PayloadError("manifest required")
    if not isinstance(channel, str) or channel not in ALLOWED_CHANNELS:
        raise PayloadError("channel not allowed")
    if channel == CHANNEL_TEST and not allow_test:
        raise PayloadError("channel not allowed")
    if channel == CHANNEL_STABLE and is_test_version(version):
        raise PayloadError("channel not allowed")
    if channel == CHANNEL_TEST and not is_test_version(version):
        raise PayloadError("channel not allowed")
    if strip_release_tag(version) != strip_release_tag(tag):
        raise PayloadError("manifest version mismatch")
    if not isinstance(digest, str) or len(digest) != 64:
        raise PayloadError("hash mismatch")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise PayloadError("size mismatch")
    actual_size, actual_digest = file_sha256(zip_path)
    if actual_size != size:
        raise PayloadError("size mismatch")
    if actual_digest.lower() != digest.lower():
        raise PayloadError("hash mismatch")
    return document
