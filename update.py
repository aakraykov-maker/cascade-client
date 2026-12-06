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
    sibling_sig_path,
    verify_files,
)
from version import is_newer

REPO = f"{GITHUB_OWNER}/{GITHUB_REPO}"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class UpdateOffer:
    version: str
    asset_name: str
    download_url: str
    signature_url: str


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
    if zip_asset is None or sig_asset is None:
        return None
    try:
        zip_url = asset_download_url(zip_asset)
        sig_url = asset_download_url(sig_asset)
    except PayloadError:
        return None
    return UpdateOffer(
        version=tag,
        asset_name=ASSET_NAME,
        download_url=zip_url,
        signature_url=sig_url,
    )


def check_for_update_status(local_version: str) -> UpdateCheckStatus:
    try:
        payload = api_json(LATEST_URL)
        return UpdateCheckStatus(offer_from_release(payload, local_version), failed=False)
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError, TypeError, PayloadError):
        return UpdateCheckStatus(None, failed=True)


def check_for_update(local_version: str) -> UpdateOffer | None:
    return check_for_update_status(local_version).offer


def _updater_script() -> Path:
    return Path(__file__).resolve().parent / "updater.py"


def apply_update(offer: UpdateOffer, install_dir: str | Path) -> None:
    dest = Path(install_dir)
    staging = Path(tempfile.mkdtemp(prefix="cascade-payload-"))
    zip_path = staging / ASSET_NAME
    sig_path = sibling_sig_path(zip_path)
    try:
        zip_path.write_bytes(download_url(offer.download_url))
        sig_path.write_bytes(download_url(offer.signature_url))
        verify_files(zip_path, sig_path)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if getattr(sys, "frozen", False):
        cmd = [
            sys.executable,
            "--apply-payload",
            str(zip_path),
            str(dest),
            str(os.getpid()),
        ]
    else:
        cmd = [
            sys.executable,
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
        ],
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
