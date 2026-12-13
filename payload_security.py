"""Verify signed GitHub payloads. Public key only; no private key, no tokens."""

from __future__ import annotations

import hashlib
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

GITHUB_OWNER = "aakraykov-maker"
GITHUB_REPO = "cascade-client"
PINNED_REPO = f"{GITHUB_OWNER}/{GITHUB_REPO}"
ASSET_NAME = "Cascade-payload.zip"
SIG_NAME = "Cascade-payload.zip.sig"
# Detached Ed25519 verify key (32 bytes, hex). Matching private key is not in git.
UPDATE_PUBLIC_KEY_HEX = (
    "31f56fbd78896fed9b9defc9ce87a30fad3cccfbc9daf92d5750982c8654b93f"
)
ALLOWED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "codeload.github.com",
    }
)
REPO_PATH_HOSTS = frozenset({"api.github.com", "github.com", "codeload.github.com"})
USER_AGENT = "DarkM-cascade-client/0.0.3beta"
CTX = ssl.create_default_context()


class PayloadError(RuntimeError):
    """Refused payload, URL, or signature."""


def public_verify_key():
    from nacl.signing import VerifyKey

    return VerifyKey(bytes.fromhex(UPDATE_PUBLIC_KEY_HEX))


def zip_entry_unsafe(filename: str) -> bool:
    name = filename.replace("\\", "/")
    if not name or "\x00" in name:
        return True
    if name.startswith("/") or name.startswith("//"):
        return True
    if len(name) >= 2 and name[0].isalpha() and name[1] == ":":
        return True
    for part in name.split("/"):
        if part == "..":
            return True
    return False


def assert_safe_zip(zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            if zip_entry_unsafe(info.filename):
                raise PayloadError("unsafe zip entry")


def verify_detached_signature(payload: bytes, signature: bytes) -> None:
    from nacl.exceptions import BadSignatureError

    if len(signature) != 64:
        raise PayloadError("invalid signature")
    try:
        public_verify_key().verify(payload, signature)
    except BadSignatureError as exc:
        raise PayloadError("invalid signature") from exc


def verify_files(zip_path: Path, sig_path: Path) -> None:
    if not zip_path.is_file() or not sig_path.is_file():
        raise PayloadError("payload or signature missing")
    signature = sig_path.read_bytes()
    payload = zip_path.read_bytes()
    verify_detached_signature(payload, signature)
    assert_safe_zip(zip_path)


def _host(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower()


def _path(url: str) -> str:
    return urllib.parse.urlparse(url).path.replace("\\", "/")


def assert_https_url(url: str, *, require_pinned_repo: bool) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https":
        raise PayloadError("refusing non-HTTPS URL")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise PayloadError("refusing untrusted host")
    if require_pinned_repo or host in REPO_PATH_HOSTS:
        path = parsed.path.replace("\\", "/").lower()
        needle = f"/{GITHUB_OWNER.lower()}/{GITHUB_REPO.lower()}"
        api_needle = f"/repos/{GITHUB_OWNER.lower()}/{GITHUB_REPO.lower()}"
        if needle not in path and api_needle not in path:
            raise PayloadError("refusing URL outside pinned repo")


class _HostGuardRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        assert_https_url(newurl, require_pinned_repo=False)
        return urllib.request.HTTPRedirectHandler.redirect_request(
            self, req, fp, code, msg, headers, newurl
        )


def _opener() -> urllib.request.OpenerDirector:
    https = urllib.request.HTTPSHandler(context=CTX)
    return urllib.request.build_opener(https, _HostGuardRedirectHandler)


def _headers(accept: str) -> dict[str, str]:
    return {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }


def https_get(
    url: str,
    accept: str,
    *,
    require_pinned_repo: bool,
    progress=None,
) -> bytes:
    assert_https_url(url, require_pinned_repo=require_pinned_repo)
    request = urllib.request.Request(url, headers=_headers(accept))
    try:
        with _opener().open(request, timeout=120) as response:
            final = response.geturl()
            assert_https_url(final, require_pinned_repo=False)
            total = 0
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
            chunks: list[bytes] = []
            done = 0
            while True:
                piece = response.read(64 * 1024)
                if not piece:
                    break
                chunks.append(piece)
                done += len(piece)
                if progress is not None:
                    progress(done, total)
            return b"".join(chunks)
    except urllib.error.HTTPError as exc:
        raise PayloadError(f"download failed: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise PayloadError("download failed") from exc


def api_json(url: str) -> object:
    raw = https_get(
        url, "application/vnd.github+json", require_pinned_repo=True
    )
    return json.loads(raw.decode("utf-8"))


def download_url(url: str, progress=None) -> bytes:
    require_repo = _host(url) in REPO_PATH_HOSTS
    return https_get(
        url,
        "application/octet-stream",
        require_pinned_repo=require_repo,
        progress=progress,
    )


def write_hashed_chunks(read, dest: Path, progress=None, total: int = 0) -> tuple[int, str]:
    """Write read(n) chunks to dest. The return value is size and sha256, not the bytes."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    hasher = hashlib.sha256()
    done = 0
    try:
        with partial.open("wb") as out:
            while True:
                piece = read(64 * 1024)
                if not piece:
                    break
                out.write(piece)
                hasher.update(piece)
                done += len(piece)
                if progress is not None:
                    progress(done, total)
        partial.replace(dest)
    except Exception:
        try:
            if partial.is_file():
                partial.unlink()
        except OSError:
            pass
        raise
    return done, hasher.hexdigest()


def download_to_file(url: str, dest: Path, progress=None) -> tuple[int, str]:
    """Stream a payload to disk. Does not return the body."""
    require_repo = _host(url) in REPO_PATH_HOSTS
    assert_https_url(url, require_pinned_repo=require_repo)
    request = urllib.request.Request(url, headers=_headers("application/octet-stream"))
    try:
        with _opener().open(request, timeout=120) as response:
            final = response.geturl()
            assert_https_url(final, require_pinned_repo=False)
            total = 0
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
            return write_hashed_chunks(response.read, dest, progress=progress, total=total)
    except urllib.error.HTTPError as exc:
        raise PayloadError(f"download failed: HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise PayloadError("download failed") from exc


def find_named_asset(release: dict, name: str) -> dict | None:
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    for asset in assets:
        if isinstance(asset, dict) and str(asset.get("name") or "") == name:
            return asset
    return None


def asset_download_url(asset: dict) -> str:
    url = str(asset.get("browser_download_url") or "").strip()
    if not url:
        raise PayloadError("release asset has no download URL")
    return url


def sibling_sig_path(zip_path: Path) -> Path:
    return zip_path.with_name(zip_path.name + ".sig")
