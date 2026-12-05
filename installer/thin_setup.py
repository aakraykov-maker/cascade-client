"""Thin installer: download Cascade-payload.zip, unpack, Start Menu shortcut. Does not start the app."""

from __future__ import annotations

import json
import os
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

APP_NAME = "DarkM cascade-client"
EXE_NAME = "Cascade.exe"
ASSET_NAME = "Cascade-payload.zip"
API_LATEST = "https://api.github.com/repos/aakraykov-maker/cascade-client/releases/latest"
USER_AGENT = "DarkM-cascade-client-setup"
CTX = ssl.create_default_context()

# Public OAuth App client id only (no secret). Override with CASCADE_GITHUB_CLIENT_ID.
GITHUB_CLIENT_ID = os.environ.get("CASCADE_GITHUB_CLIENT_ID", "").strip()

MSG = {
    "ru": {
        "title": "Установка DarkM cascade-client",
        "body": "Устанавливает DarkM cascade-client.",
        "go": "Установить",
        "working": "Установка…",
        "done": "Готово.",
        "fail": "Не удалось установить: {error}",
        "device": "Откройте {url} и введите код {code}",
        "need_auth": "Нужен вход в GitHub. Нет client id для device flow.",
    },
    "en": {
        "title": "Install DarkM cascade-client",
        "body": "Installs DarkM cascade-client.",
        "go": "Install",
        "working": "Installing…",
        "done": "Done.",
        "fail": "Install failed: {error}",
        "device": "Open {url} and enter code {code}",
        "need_auth": "GitHub sign-in is required. No client id for device flow.",
    },
}


def lang() -> str:
    value = os.environ.get("CASCADE_SETUP_LANG", "ru").strip().lower()
    return "en" if value.startswith("en") else "ru"


def tr(key: str, **kwargs: str) -> str:
    table = MSG[lang()]
    fallback = MSG["en"]
    text = table.get(key) or fallback.get(key) or key
    return text.format(**kwargs) if kwargs else text


def token_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return root / "CascadeClient" / "github_token.txt"


def load_token() -> str:
    path = token_path()
    if path.is_file():
        text = path.read_text(encoding="utf-8").strip()
        if text:
            return text
    return ""


def save_token(token: str) -> None:
    text = token.strip()
    if not text:
        return
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def default_install_dir() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return root / "Programs" / "Cascade"


def install_dir() -> Path:
    override = os.environ.get("CASCADE_INSTALL_DIR", "").strip()
    if override:
        return Path(override)
    return default_install_dir()


def local_payload() -> Path | None:
    override = os.environ.get("CASCADE_PAYLOAD_FILE", "").strip()
    if override:
        return Path(override)
    return None


def shortcuts_enabled() -> bool:
    if os.environ.get("CASCADE_NO_SHORTCUTS", "").strip():
        return False
    if local_payload() is not None:
        return False
    if os.environ.get("CASCADE_INSTALL_DIR", "").strip():
        return False
    return True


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


def form_post(url: str, data: dict[str, str], extra_headers: dict[str, str] | None = None) -> dict:
    body = urllib.parse.urlencode(data).encode("utf-8")
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    if extra_headers:
        headers.update(extra_headers)
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=45, context=CTX) as response:
        parsed = json.loads(response.read().decode("utf-8"))
    if not isinstance(parsed, dict):
        raise RuntimeError("GitHub form response was not an object")
    return parsed


def github_error_is_auth(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in {401, 403, 404}
    return False


class DeviceAuthPending(RuntimeError):
    def __init__(self, url: str, code: str) -> None:
        super().__init__(tr("device", url=url, code=code))
        self.url = url
        self.code = code


def start_device_flow() -> tuple[str, str, str, int, int]:
    client_id = GITHUB_CLIENT_ID
    if not client_id:
        raise RuntimeError(tr("need_auth"))
    data = form_post(
        "https://github.com/login/device/code",
        {"client_id": client_id, "scope": "repo"},
    )
    err = str(data.get("error") or "")
    if err:
        raise RuntimeError(err)
    url = str(data.get("verification_uri") or "https://github.com/login/device")
    code = str(data.get("user_code") or "")
    device = str(data.get("device_code") or "")
    interval = int(data.get("interval") or 5)
    expires = int(data.get("expires_in") or 900)
    if not code or not device:
        raise RuntimeError(tr("need_auth"))
    print(tr("device", url=url, code=code), flush=True)
    return url, code, device, interval, expires


def poll_device_token(device_code: str, interval: int, expires: int) -> str:
    deadline = time.time() + expires
    wait = max(interval, 5)
    while time.time() < deadline:
        time.sleep(wait)
        data = form_post(
            "https://github.com/login/oauth/access_token",
            {
                "client_id": GITHUB_CLIENT_ID,
                "device_code": device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
        )
        token = str(data.get("access_token") or "").strip()
        if token:
            save_token(token)
            return token
        err = str(data.get("error") or "")
        if err in {"authorization_pending", "slow_down"}:
            if err == "slow_down":
                wait += 5
            continue
        if err == "expired_token":
            break
        raise RuntimeError(err or tr("need_auth"))
    raise RuntimeError(tr("need_auth"))


def obtain_token(allow_device: bool) -> str:
    token = load_token()
    if token:
        return token
    if not allow_device:
        return ""
    url, code, device, interval, expires = start_device_flow()
    try:
        return poll_device_token(device, interval, expires)
    except Exception:
        raise DeviceAuthPending(url, code)


def find_asset(release: dict, name: str) -> dict | None:
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    for asset in assets:
        if isinstance(asset, dict) and str(asset.get("name") or "") == name:
            return asset
    return None


def download_asset(asset: dict, dest: Path, token: str) -> None:
    asset_id = asset.get("id")
    url = str(asset.get("url") or "")
    if asset_id:
        url = (
            "https://api.github.com/repos/aakraykov-maker/cascade-client"
            f"/releases/assets/{asset_id}"
        )
    if not url:
        raise RuntimeError(f"no url for {ASSET_NAME}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        url, headers=_headers(token, "application/octet-stream")
    )
    with urllib.request.urlopen(request, timeout=120, context=CTX) as response:
        with dest.open("wb") as out:
            while True:
                chunk = response.read(1024 * 64)
                if not chunk:
                    break
                out.write(chunk)


def fetch_latest_release(token: str) -> dict:
    data = api_json(API_LATEST, token)
    if not isinstance(data, dict):
        raise RuntimeError("GitHub latest release was not an object")
    return data


def download_payload_zip(dest_zip: Path) -> None:
    token = load_token()
    try:
        release = fetch_latest_release(token)
    except urllib.error.HTTPError as exc:
        if not github_error_is_auth(exc):
            raise
        if not token:
            token = obtain_token(allow_device=True)
            release = fetch_latest_release(token)
        else:
            raise
    asset = find_asset(release, ASSET_NAME)
    if asset is None:
        raise RuntimeError(f"latest release has no {ASSET_NAME}")
    try:
        download_asset(asset, dest_zip, token)
    except urllib.error.HTTPError as exc:
        if not github_error_is_auth(exc):
            raise
        if not token:
            token = obtain_token(allow_device=True)
            download_asset(asset, dest_zip, token)
        else:
            raise


def _safe_members(archive: zipfile.ZipFile, dest: Path) -> list[zipfile.ZipInfo]:
    dest_root = dest.resolve()
    members: list[zipfile.ZipInfo] = []
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in Path(name).parts:
            raise RuntimeError("unsafe zip entry")
        target = (dest / name).resolve()
        if dest_root != target and dest_root not in target.parents:
            raise RuntimeError("unsafe zip entry")
        members.append(info)
    return members


def unwrap_root(extract_dir: Path) -> Path:
    items = [p for p in extract_dir.iterdir() if p.name not in {".", ".."}]
    if len(items) == 1 and items[0].is_dir():
        return items[0]
    return extract_dir


def copy_tree(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        target_dir = dest / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            from_path = Path(root) / name
            to_path = target_dir / name
            to_path.write_bytes(from_path.read_bytes())


def unpack_zip(zip_path: Path, dest: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="cascade-setup-") as tmp:
        extract = Path(tmp) / "payload"
        extract.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(extract, members=_safe_members(archive, extract))
        payload = unwrap_root(extract)
        copy_tree(payload, dest)


def start_menu_shortcut_path() -> Path:
    appdata = Path(os.environ.get("APPDATA", str(Path.home())))
    return (
        appdata
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / APP_NAME
        / f"{APP_NAME}.lnk"
    )


def make_shortcut(path: Path, target: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    target_s = str(target).replace("'", "''")
    work = str(target.parent).replace("'", "''")
    link = str(path).replace("'", "''")
    icon = str(target).replace("'", "''")
    script = (
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{link}'); "
        f"$s.TargetPath = '{target_s}'; "
        f"$s.WorkingDirectory = '{work}'; "
        f"$s.IconLocation = '{icon}'; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        check=False,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def create_start_menu_shortcut(dest: Path) -> None:
    make_shortcut(start_menu_shortcut_path(), dest / EXE_NAME)


def run_install() -> None:
    dest = install_dir()
    payload = local_payload()
    if payload is not None:
        if not payload.is_file():
            raise RuntimeError(f"missing payload: {payload}")
        unpack_zip(payload, dest)
    else:
        with tempfile.TemporaryDirectory(prefix="cascade-setup-dl-") as tmp:
            zip_path = Path(tmp) / ASSET_NAME
            download_payload_zip(zip_path)
            unpack_zip(zip_path, dest)
    if shortcuts_enabled():
        create_start_menu_shortcut(dest)


def run_gui() -> int:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.title(tr("title"))
    root.resizable(False, False)
    tk.Label(root, text=tr("title"), font=("Segoe UI Semibold", 14)).pack(
        padx=20, pady=(16, 4)
    )
    tk.Label(root, text=tr("body"), wraplength=420, justify="left").pack(padx=20)
    status = tk.StringVar(value="")
    tk.Label(root, textvariable=status, wraplength=420, justify="left").pack(
        padx=20, pady=8
    )

    def go() -> None:
        status.set(tr("working"))
        root.update_idletasks()
        try:
            run_install()
            status.set(tr("done"))
            messagebox.showinfo(APP_NAME, tr("done"), parent=root)
        except DeviceAuthPending as exc:
            status.set(str(exc))
            messagebox.showinfo(APP_NAME, str(exc), parent=root)
        except Exception as exc:
            status.set(tr("fail", error=str(exc)[:240]))
            messagebox.showerror(APP_NAME, tr("fail", error=str(exc)[:240]), parent=root)

    tk.Button(root, text=tr("go"), command=go).pack(pady=(0, 16))
    root.mainloop()
    return 0


def main() -> int:
    if local_payload() is not None or os.environ.get("CASCADE_INSTALL_DIR", "").strip():
        try:
            run_install()
        except DeviceAuthPending as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except Exception as exc:
            print(tr("fail", error=str(exc)), file=sys.stderr)
            return 1
        print(tr("done"))
        print(str(install_dir()))
        return 0
    if sys.stdout.isatty() and not os.environ.get("CASCADE_SETUP_GUI"):
        try:
            run_install()
        except DeviceAuthPending as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except Exception as exc:
            print(tr("fail", error=str(exc)), file=sys.stderr)
            return 1
        print(tr("done"))
        print(str(install_dir()))
        return 0
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
