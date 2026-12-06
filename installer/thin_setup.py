"""Thin installer: download signed Cascade-payload.zip, unpack, Start Menu shortcut. Does not start the app."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_IMPORT_ERROR: BaseException | None = None
try:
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
        zip_entry_unsafe,
    )
except Exception as exc:  # noqa: BLE001 — must surface a window, not a console flash
    _IMPORT_ERROR = exc
    ASSET_NAME = "Cascade-payload.zip"
    GITHUB_OWNER = "aakraykov-maker"
    GITHUB_REPO = "cascade-client"
    SIG_NAME = "Cascade-payload.zip.sig"

    class PayloadError(RuntimeError):
        """Placeholder if payload_security failed to import."""

APP_NAME = "DarkM cascade-client"
EXE_NAME = "Cascade.exe"
API_LATEST = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"

MSG = {
    "ru": {
        "title": "Установка DarkM cascade-client",
        "body": "Устанавливает DarkM cascade-client.",
        "go": "Установить",
        "working": "Установка…",
        "done": "Готово.",
        "fail": "Не удалось установить: {error}",
        "bad_sig": "Подпись файла не подтвердилась. Установка остановлена.",
        "import_fail": "Не удалось запустить установщик: {error}",
    },
    "en": {
        "title": "Install DarkM cascade-client",
        "body": "Installs DarkM cascade-client.",
        "go": "Install",
        "working": "Installing…",
        "done": "Done.",
        "fail": "Install failed: {error}",
        "bad_sig": "The file signature could not be verified. Setup stopped.",
        "import_fail": "Setup could not start: {error}",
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


def fetch_latest_release() -> dict:
    data = api_json(API_LATEST)
    if not isinstance(data, dict):
        raise RuntimeError("GitHub latest release was not an object")
    return data


def download_payload_zip(dest_zip: Path, dest_sig: Path) -> None:
    release = fetch_latest_release()
    zip_asset = find_named_asset(release, ASSET_NAME)
    sig_asset = find_named_asset(release, SIG_NAME)
    if zip_asset is None or sig_asset is None:
        raise RuntimeError(f"latest release has no {ASSET_NAME} and {SIG_NAME}")
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    dest_zip.write_bytes(download_url(asset_download_url(zip_asset)))
    dest_sig.write_bytes(download_url(asset_download_url(sig_asset)))


def _safe_members(archive: zipfile.ZipFile, dest: Path) -> list[zipfile.ZipInfo]:
    dest_root = dest.resolve()
    members: list[zipfile.ZipInfo] = []
    for info in archive.infolist():
        if zip_entry_unsafe(info.filename):
            raise RuntimeError("unsafe zip entry")
        name = info.filename.replace("\\", "/")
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


def desktop_shortcut_path() -> Path:
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    return home / "Desktop" / f"{APP_NAME}.lnk"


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


def create_desktop_shortcut(dest: Path) -> None:
    make_shortcut(desktop_shortcut_path(), dest / EXE_NAME)


def create_user_shortcuts(dest: Path) -> None:
    create_start_menu_shortcut(dest)
    create_desktop_shortcut(dest)


def _verify_or_delete(zip_path: Path, sig_path: Path) -> None:
    try:
        verify_files(zip_path, sig_path)
    except PayloadError:
        for path in (zip_path, sig_path):
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                pass
        raise PayloadError(tr("bad_sig")) from None


def run_install() -> None:
    dest = install_dir()
    payload = local_payload()
    if payload is not None:
        if not payload.is_file():
            raise RuntimeError(f"missing payload: {payload}")
        sig_path = sibling_sig_path(payload)
        _verify_or_delete(payload, sig_path)
        unpack_zip(payload, dest)
    else:
        tmp = Path(tempfile.mkdtemp(prefix="cascade-setup-dl-"))
        zip_path = tmp / ASSET_NAME
        sig_path = tmp / SIG_NAME
        try:
            download_payload_zip(zip_path, sig_path)
            _verify_or_delete(zip_path, sig_path)
            unpack_zip(zip_path, dest)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        shutil.rmtree(tmp, ignore_errors=True)
    if shortcuts_enabled():
        create_user_shortcuts(dest)


def _show_fatal(message: str) -> None:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(APP_NAME, message)
    root.destroy()


def run_gui() -> int:
    import tkinter as tk
    from tkinter import messagebox

    if _IMPORT_ERROR is not None:
        _show_fatal(tr("import_fail", error=str(_IMPORT_ERROR)[:240]))
        return 1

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
        except PayloadError as exc:
            text = str(exc)[:240] or tr("bad_sig")
            status.set(text)
            messagebox.showerror(APP_NAME, text, parent=root)
        except Exception as exc:
            status.set(tr("fail", error=str(exc)[:240]))
            messagebox.showerror(APP_NAME, tr("fail", error=str(exc)[:240]), parent=root)

    tk.Button(root, text=tr("go"), command=go).pack(pady=(0, 16))
    root.mainloop()
    return 0


def main() -> int:
    if _IMPORT_ERROR is not None and not (
        local_payload() is not None or os.environ.get("CASCADE_INSTALL_DIR", "").strip()
    ):
        return run_gui()
    if _IMPORT_ERROR is not None:
        print(tr("import_fail", error=str(_IMPORT_ERROR)), file=sys.stderr)
        return 1
    if local_payload() is not None or os.environ.get("CASCADE_INSTALL_DIR", "").strip():
        try:
            run_install()
        except PayloadError as exc:
            print(str(exc) or tr("bad_sig"), file=sys.stderr)
            return 1
        except Exception as exc:
            print(tr("fail", error=str(exc)), file=sys.stderr)
            return 1
        print(tr("done"))
        print(str(install_dir()))
        return 0
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
