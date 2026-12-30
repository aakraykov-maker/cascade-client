"""GitHub latest-release check and spawn of updater.py. Never touches settings."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
from dataclasses import dataclass
from pathlib import Path

from client_log import gui_logger
from github_release import list_releases
from payload_security import (
    ASSET_NAME,
    GITHUB_OWNER,
    GITHUB_REPO,
    PayloadError,
    SIG_NAME,
    asset_download_url,
    download_to_file,
    download_url,
    find_named_asset,
    sibling_sig_path,
    verify_files,
)
from release_manifest import (
    MANIFEST_NAME,
    MANIFEST_SIG_NAME,
    check_manifest,
    load_signed_manifest,
)
from updater import extract_zip, payload_root
from version import compare, is_newer, is_test_version

REPO = f"{GITHUB_OWNER}/{GITHUB_REPO}"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


@dataclass
class UpdateOffer:
    version: str
    asset_name: str
    download_url: str
    signature_url: str
    manifest_url: str
    manifest_signature_url: str


@dataclass
class UpdateCheckStatus:
    offer: UpdateOffer | None
    failed: bool


def offer_from_release(
    payload: object,
    local_version: str,
    *,
    require_newer: bool = True,
) -> UpdateOffer | None:
    if not isinstance(payload, dict):
        return None
    tag = str(payload.get("tag_name") or "").strip()
    if not tag:
        return None
    try:
        order = compare(tag, local_version)
    except (TypeError, ValueError):
        return None
    if require_newer:
        if order <= 0:
            return None
    elif order == 0:
        return None
    zip_asset = find_named_asset(payload, ASSET_NAME)
    sig_asset = find_named_asset(payload, SIG_NAME)
    manifest_asset = find_named_asset(payload, MANIFEST_NAME)
    manifest_sig_asset = find_named_asset(payload, MANIFEST_SIG_NAME)
    if (
        zip_asset is None
        or sig_asset is None
        or manifest_asset is None
        or manifest_sig_asset is None
    ):
        return None
    try:
        zip_url = asset_download_url(zip_asset)
        sig_url = asset_download_url(sig_asset)
        manifest_url = asset_download_url(manifest_asset)
        manifest_sig_url = asset_download_url(manifest_sig_asset)
    except PayloadError:
        return None
    return UpdateOffer(
        version=tag,
        asset_name=ASSET_NAME,
        download_url=zip_url,
        signature_url=sig_url,
        manifest_url=manifest_url,
        manifest_signature_url=manifest_sig_url,
    )


def github_latest_payload(releases: list[object]) -> dict | None:
    """Same selection old clients get from /releases/latest: newest non-draft, non-prerelease."""
    best: dict | None = None
    best_created = ""
    for item in releases:
        if not isinstance(item, dict):
            continue
        if item.get("draft") or item.get("prerelease"):
            continue
        created = str(item.get("published_at") or item.get("created_at") or "")
        if best is None or created > best_created:
            best = item
            best_created = created
    return best


def release_eligible(item: dict, *, allow_test: bool) -> bool:
    if item.get("draft"):
        return False
    tag = str(item.get("tag_name") or "")
    if is_test_version(tag):
        return bool(allow_test)
    if item.get("prerelease"):
        return False
    return True


def newest_test_payload(releases: list[object]) -> dict | None:
    """Newest eligible test prerelease by version, not GitHub Latest."""
    best: dict | None = None
    best_tag = ""
    for item in releases:
        if not isinstance(item, dict):
            continue
        if not release_eligible(item, allow_test=True):
            continue
        tag = str(item.get("tag_name") or "").strip()
        if not is_test_version(tag):
            continue
        if best is None or is_newer(tag, best_tag):
            best = item
            best_tag = tag
    return best


def allowed_release(releases: list[object], *, allow_test: bool) -> dict | None:
    """Version this config may install: Latest, or a newer test when allow_test."""
    latest = github_latest_payload(releases)
    if not allow_test:
        return latest
    test = newest_test_payload(releases)
    if test is None:
        return latest
    if latest is None:
        return test
    latest_tag = str(latest.get("tag_name") or "")
    test_tag = str(test.get("tag_name") or "")
    if is_newer(latest_tag, test_tag):
        return latest
    return test


def pick_offer(
    releases: list[object],
    local_version: str,
    *,
    allow_test: bool,
) -> UpdateOffer | None:
    chosen = allowed_release(releases, allow_test=allow_test)
    if chosen is None:
        return None
    return offer_from_release(chosen, local_version, require_newer=False)


def check_for_update_status(
    local_version: str,
    *,
    allow_test: bool = False,
) -> UpdateCheckStatus:
    try:
        releases = list_releases()
        return UpdateCheckStatus(
            pick_offer(releases, local_version, allow_test=allow_test),
            failed=False,
        )
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError, TypeError, PayloadError):
        gui_logger().exception("update check failed")
        return UpdateCheckStatus(None, failed=True)


def check_for_update(local_version: str, *, allow_test: bool = False) -> UpdateOffer | None:
    return check_for_update_status(local_version, allow_test=allow_test).offer


def _updater_script() -> Path:
    return Path(__file__).resolve().parent / "updater.py"


def _apply_command(
    offer: UpdateOffer,
    dest: Path,
    unpacked: Path,
    zip_path: Path,
    manifest_path: Path,
    staging: Path,
    helper: Path,
    *,
    allow_test: bool,
) -> list[str]:
    flags = ["--manifest", str(manifest_path), "--staging", str(staging)]
    if allow_test:
        flags.append("--allow-test")
    if getattr(sys, "frozen", False) and helper.is_file():
        return [
            str(helper),
            "--apply-extracted",
            str(unpacked),
            str(dest),
            str(os.getpid()),
            *flags,
        ]
    if getattr(sys, "frozen", False):
        return [
            sys.executable,
            "--apply-payload",
            str(zip_path),
            str(dest),
            str(os.getpid()),
            str(sibling_sig_path(zip_path)),
            *flags,
        ]
    return [
        sys.executable,
        str(_updater_script()),
        "--apply-extracted",
        str(unpacked),
        str(dest),
        str(os.getpid()),
        *flags,
    ]


def apply_update(
    offer: UpdateOffer,
    install_dir: str | Path,
    on_stage=None,
    *,
    allow_test: bool = False,
) -> None:
    def stage(name: str, done: int = 0, total: int = 0) -> None:
        if on_stage is not None:
            on_stage(name, done, total)

    dest = Path(install_dir)
    staging = Path(tempfile.mkdtemp(prefix="cascade-payload-"))
    zip_path = staging / ASSET_NAME
    sig_path = sibling_sig_path(zip_path)
    manifest_path = staging / MANIFEST_NAME
    manifest_sig_path = sibling_sig_path(manifest_path)
    try:
        stage("download", 0, 0)
        download_to_file(
            offer.download_url,
            zip_path,
            progress=lambda done, total: stage("download", done, total),
        )
        sig_path.write_bytes(download_url(offer.signature_url))
        manifest_path.write_bytes(download_url(offer.manifest_url))
        manifest_sig_path.write_bytes(download_url(offer.manifest_signature_url))
        stage("verify", 0, 0)
        document = load_signed_manifest(manifest_path, manifest_sig_path)
        check_manifest(
            document,
            tag=offer.version,
            allow_test=allow_test,
            zip_path=zip_path,
        )
        verify_files(zip_path, sig_path)
        unpacked = staging / "unpacked"
        extract_zip(zip_path, unpacked)
        helper = payload_root(unpacked) / "Cascade.exe"
        cmd = _apply_command(
            offer,
            dest,
            unpacked,
            zip_path,
            manifest_path,
            staging,
            helper,
            allow_test=allow_test,
        )
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    stage("install", 0, 0)
    flags = CREATE_NO_WINDOW
    if sys.platform == "win32":
        flags |= int(getattr(subprocess, "DETACHED_PROCESS", 0))
        flags |= int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        flags |= CREATE_BREAKAWAY_FROM_JOB
    try:
        subprocess.Popen(
            cmd,
            close_fds=True,
            creationflags=flags,
        )
    except OSError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    stage("restart", 0, 0)


def _self_test_parse() -> None:
    newer = {
        "tag_name": "v9.9.9",
        "assets": [
            {
                "name": ASSET_NAME,
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    "/releases/download/v9.9.9/Cascade-payload.zip"
                ),
            },
            {
                "name": SIG_NAME,
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    "/releases/download/v9.9.9/Cascade-payload.zip.sig"
                ),
            },
            {
                "name": MANIFEST_NAME,
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    "/releases/download/v9.9.9/manifest.json"
                ),
            },
            {
                "name": MANIFEST_SIG_NAME,
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    "/releases/download/v9.9.9/manifest.json.sig"
                ),
            },
        ],
    }
    offer = offer_from_release(newer, "0.0.2")
    if offer is None or offer.version != "v9.9.9" or not offer.download_url.endswith(".zip"):
        raise SystemExit("fail: newer tag should yield an offer")
    if offer.asset_name != ASSET_NAME or not offer.signature_url.endswith(".sig"):
        raise SystemExit("fail: asset_name or signature_url")
    if not offer.manifest_url.endswith("manifest.json"):
        raise SystemExit("fail: manifest_url")
    if not offer.manifest_signature_url.endswith("manifest.json.sig"):
        raise SystemExit("fail: manifest_signature_url")
    unsigned = {
        "tag_name": "v9.9.9",
        "assets": [
            {
                "name": ASSET_NAME,
                "browser_download_url": newer["assets"][0]["browser_download_url"],
            }
        ],
    }
    if offer_from_release(unsigned, "0.0.2") is not None:
        raise SystemExit("fail: unsigned release must be None")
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
        status = check_for_update_status(local)
        if status.failed:
            print("failed")
            raise SystemExit(1)
        print("none" if status.offer is None else f"{status.offer.version} {status.offer.asset_name}")
        raise SystemExit(0)
    print("usage: update.py --self-test | --check [local_version]", file=sys.stderr)
    raise SystemExit(2)
