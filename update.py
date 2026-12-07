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
    download_url,
    download_url_to_file,
    find_named_asset,
    sibling_sig_path,
    verify_files,
)
from release_manifest import MANIFEST_NAME, MANIFEST_SIG_NAME, accept_manifest, verify_manifest
from updater import extract_zip, payload_root
from version import is_newer, is_test_version, read_program_version, strip_release_tag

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
    manifest_sig_url: str


@dataclass
class UpdateCheckStatus:
    offer: UpdateOffer | None
    failed: bool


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
    zip_asset = find_named_asset(payload, ASSET_NAME)
    sig_asset = find_named_asset(payload, SIG_NAME)
    man_asset = find_named_asset(payload, MANIFEST_NAME)
    man_sig_asset = find_named_asset(payload, MANIFEST_SIG_NAME)
    if zip_asset is None or sig_asset is None or man_asset is None or man_sig_asset is None:
        return None
    try:
        zip_url = asset_download_url(zip_asset)
        sig_url = asset_download_url(sig_asset)
        man_url = asset_download_url(man_asset)
        man_sig_url = asset_download_url(man_sig_asset)
    except PayloadError:
        return None
    return UpdateOffer(
        version=tag,
        asset_name=ASSET_NAME,
        download_url=zip_url,
        signature_url=sig_url,
        manifest_url=man_url,
        manifest_sig_url=man_sig_url,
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


def pick_offer(
    releases: list[object],
    local_version: str,
    *,
    allow_test: bool,
) -> UpdateOffer | None:
    best: UpdateOffer | None = None
    for raw in releases:
        if not isinstance(raw, dict):
            continue
        if not release_eligible(raw, allow_test=allow_test):
            continue
        offer = offer_from_release(raw, local_version)
        if offer is None:
            continue
        if best is None or is_newer(offer.version, best.version):
            best = offer
    return best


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
        return UpdateCheckStatus(None, failed=True)


def check_for_update(local_version: str, *, allow_test: bool = False) -> UpdateOffer | None:
    return check_for_update_status(local_version, allow_test=allow_test).offer


def _updater_script() -> Path:
    return Path(__file__).resolve().parent / "updater.py"


def apply_update(
    offer: UpdateOffer, install_dir: str | Path, on_stage=None, *, allow_test: bool = False
) -> None:
    def stage(name: str, done: int = 0, total: int = 0) -> None:
        if on_stage is not None:
            on_stage(name, done, total)

    dest = Path(install_dir)
    staging = Path(tempfile.mkdtemp(prefix="cascade-payload-"))
    zip_path = staging / ASSET_NAME
    sig_path = sibling_sig_path(zip_path)
    try:
        stage("download", 0, 0)
        sha, size = download_url_to_file(
            offer.download_url,
            zip_path,
            progress=lambda done, total: stage("download", done, total),
        )
        sig_path.write_bytes(download_url(offer.signature_url))
        man_path = staging / MANIFEST_NAME
        man_sig_path = staging / MANIFEST_SIG_NAME
        man_path.write_bytes(download_url(offer.manifest_url))
        man_sig_path.write_bytes(download_url(offer.manifest_sig_url))
        stage("verify", 0, 0)
        manifest = verify_manifest(man_path.read_bytes(), man_sig_path.read_bytes())
        accept_manifest(
            manifest,
            offer.version,
            allow_test=allow_test,
            zip_sha=sha,
            zip_size=size,
            installed=read_program_version(dest) or "0.0.0",
        )
        verify_files(zip_path, sig_path)
        unpacked = staging / "unpacked"
        extract_zip(zip_path, unpacked)
        helper = payload_root(unpacked) / "Cascade.exe"
    except Exception:
        gui_logger().exception("update staging failed")
        try:
            shutil.rmtree(staging)
        except OSError:
            gui_logger().exception("update staging rmtree")
        raise
    stage("install", 0, 0)
    if getattr(sys, "frozen", False) and helper.is_file():
        version = strip_release_tag(offer.version)
        cmd = [
            str(helper),
            "--apply-extracted",
            str(unpacked),
            str(dest),
            str(os.getpid()),
            version,
        ]
    elif getattr(sys, "frozen", False):
        cmd = [
            sys.executable,
            "--apply-payload",
            str(zip_path),
            str(dest),
            str(os.getpid()),
            strip_release_tag(offer.version),
        ]
    else:
        cmd = [
            sys.executable,
            str(_updater_script()),
            str(zip_path),
            str(dest),
            str(os.getpid()),
            strip_release_tag(offer.version),
        ]
    flags = CREATE_NO_WINDOW
    if sys.platform == "win32":
        flags |= int(getattr(subprocess, "DETACHED_PROCESS", 0))
        flags |= int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        flags |= CREATE_BREAKAWAY_FROM_JOB
    subprocess.Popen(
        cmd,
        close_fds=True,
        creationflags=flags,
    )
    stage("restart", 0, 0)


def _release_assets(tag: str) -> list[dict]:
    base = (
        "https://github.com/aakraykov-maker/cascade-client"
        f"/releases/download/{tag}/"
    )
    names = [ASSET_NAME, SIG_NAME, MANIFEST_NAME, MANIFEST_SIG_NAME]
    return [{"name": name, "browser_download_url": base + name} for name in names]


def _self_test_parse() -> None:
    newer = {
        "tag_name": "v9.9.9",
        "assets": _release_assets("v9.9.9"),
    }
    offer = offer_from_release(newer, "0.0.2")
    if offer is None or offer.version != "v9.9.9" or not offer.download_url.endswith(".zip"):
        raise SystemExit("fail: newer tag should yield an offer")
    if offer.asset_name != ASSET_NAME or not offer.signature_url.endswith(".sig"):
        raise SystemExit("fail: asset_name or signature_url")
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
