"""Thin first-install stub: download the GitHub Release zip, unpack, shortcuts. Does not start the app."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import webbrowser
from pathlib import Path

if getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(sys.executable).resolve().parent))
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tkinter as tk
from tkinter import messagebox

from github_release import (
    AuthNeeded,
    PINNED_TAG,
    RELEASE_ASSET,
    TOKEN_URL,
    download_asset,
    ensure_token,
    find_asset,
    github_error_is_auth,
    release_by_tag,
)
from updater import copy_files, extract_zip, payload_root
from version import APP_VERSION

APP_NAME = "DarkM cascade-client"
EXE_NAME = "Cascade.exe"
_LANG = "ru"
_SETUP = {
    "ru": {
        "install_title": "Установка DarkM cascade-client",
        "install_body": "Скачать программу с GitHub и установить в папку пользователя.",
        "install_now": "Скачать и установить",
        "install_done": "Установка завершена. Программу можно открыть позже.",
        "install_fail": "Не удалось установить: {error}",
        "token_title": "Вход в GitHub",
        "token_body": (
            "Репозиторий закрытый. Откройте страницу, создайте token с правом repo, "
            "вставьте его сюда. Он сохранится только на этом компьютере."
        ),
        "token_open": "Открыть GitHub",
        "token_save": "Сохранить",
        "lang_ru": "Русский",
        "lang_en": "English",
    },
    "en": {
        "install_title": "Install DarkM cascade-client",
        "install_body": "Download the app from GitHub and install it for this user.",
        "install_now": "Download and install",
        "install_done": "Install finished. You can open the app later.",
        "install_fail": "Install failed: {error}",
        "token_title": "GitHub sign-in",
        "token_body": (
            "The repository is private. Open the page, create a token with repo access, "
            "and paste it here. It is stored only on this computer."
        ),
        "token_open": "Open GitHub",
        "token_save": "Save",
        "lang_ru": "Русский",
        "lang_en": "English",
    },
}


def get_lang() -> str:
    return _LANG


def set_lang(lang: str) -> None:
    global _LANG
    text = (lang or "").strip().lower()
    _LANG = "en" if text.startswith("en") else "ru"


def t(key: str, **kwargs: object) -> str:
    table = _SETUP.get(_LANG) or _SETUP["ru"]
    text = table.get(key) or _SETUP["ru"].get(key) or key
    if kwargs:
        return text.format(**kwargs)
    return text


def unpack_zip(zip_path: Path, dest: Path) -> Path:
    extract_zip(zip_path, dest)
    exe = dest / EXE_NAME
    if exe.is_file():
        return dest
    nested = list(dest.glob(f"*/{EXE_NAME}"))
    if nested:
        return nested[0].parent
    payload = payload_root(dest)
    if (payload / EXE_NAME).is_file():
        return payload
    raise RuntimeError("zip has no Cascade.exe")


def default_install_dir() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return root / "Programs" / "Cascade"


def make_shortcut(path: Path, target: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from win32com.client import Dispatch
    except ImportError:
        Dispatch = None
    if Dispatch is not None:
        shell = Dispatch("WScript.Shell")
        shortcut = shell.CreateShortCut(str(path))
        shortcut.Targetpath = str(target)
        shortcut.WorkingDirectory = str(target.parent)
        shortcut.IconLocation = str(target)
        shortcut.save()
        return
    import subprocess

    target_s = str(target).replace("'", "''")
    work = str(target.parent).replace("'", "''")
    link = str(path).replace("'", "''")
    script = (
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{link}'); "
        f"$s.TargetPath = '{target_s}'; "
        f"$s.WorkingDirectory = '{work}'; "
        f"$s.IconLocation = '{target_s}'; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        check=False,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def create_shortcuts(install_dir: Path) -> None:
    exe = install_dir / EXE_NAME
    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / f"{APP_NAME}.lnk"
    programs = (
        Path(os.environ.get("APPDATA", str(Path.home())))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / APP_NAME
        / f"{APP_NAME}.lnk"
    )
    make_shortcut(desktop, exe)
    make_shortcut(programs, exe)


def write_uninstall_stub(install_dir: Path) -> None:
    stub = install_dir / "Uninstall.cmd"
    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / f"{APP_NAME}.lnk"
    start_dir = (
        Path(os.environ.get("APPDATA", str(Path.home())))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / APP_NAME
    )
    lines = [
        "@echo off",
        "reg delete HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run /v CascadeClient /f >nul 2>&1",
        f'del /f /q "{desktop}" >nul 2>&1',
        f'rmdir /s /q "{start_dir}" >nul 2>&1',
        "cd /d %TEMP%",
        f'rmdir /s /q "{install_dir}" >nul 2>&1',
    ]
    stub.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")


def install_from_github(dest: Path, shortcuts: bool, progress=None) -> None:
    token = ensure_token(interactive=False)
    release = release_by_tag(token, PINNED_TAG)
    asset = find_asset(release, RELEASE_ASSET)
    if asset is None:
        raise RuntimeError(f"release {PINNED_TAG} has no {RELEASE_ASSET}")
    with tempfile.TemporaryDirectory(prefix="cascade-setup-") as tmp:
        zip_path = Path(tmp) / RELEASE_ASSET
        download_asset(asset, zip_path, token, progress=progress)
        extract = Path(tmp) / "payload"
        payload = unpack_zip(zip_path, extract)
        dest.mkdir(parents=True, exist_ok=True)
        copy_files(payload, dest)
    write_uninstall_stub(dest)
    if shortcuts:
        create_shortcuts(dest)


def ask_token_dialog(parent: tk.Misc | None) -> str:
    dialog = tk.Toplevel(parent) if parent is not None else tk.Tk()
    dialog.title(t("token_title"))
    result = {"value": ""}
    tk.Label(dialog, text=t("token_body"), wraplength=420, justify="left").pack(padx=16, pady=12)

    entry = tk.Entry(dialog, width=48, show="*")
    entry.pack(padx=16)

    def open_page() -> None:
        webbrowser.open(TOKEN_URL)

    def save() -> None:
        result["value"] = entry.get().strip()
        dialog.destroy()

    row = tk.Frame(dialog)
    row.pack(fill="x", padx=16, pady=12)
    tk.Button(row, text=t("token_open"), command=open_page).pack(side="left")
    tk.Button(row, text=t("token_save"), command=save).pack(side="right")
    dialog.grab_set()
    dialog.wait_window()
    return result["value"]


def run_gui() -> int:
    root = tk.Tk()
    root.title(f"{APP_NAME}  ver. {APP_VERSION}")
    root.resizable(False, False)
    lang = tk.StringVar(value=get_lang())

    def apply_lang() -> None:
        set_lang(lang.get())
        title_lbl.configure(text=t("install_title"))
        body_lbl.configure(text=t("install_body"))
        go_btn.configure(text=t("install_now"))
        ru_btn.configure(text=t("lang_ru"))
        en_btn.configure(text=t("lang_en"))

    title_lbl = tk.Label(root, font=("Segoe UI Semibold", 14))
    title_lbl.pack(padx=20, pady=(16, 4))
    body_lbl = tk.Label(root, wraplength=420, justify="left")
    body_lbl.pack(padx=20)
    lang_row = tk.Frame(root)
    lang_row.pack(pady=8)
    ru_btn = tk.Button(lang_row, command=lambda: (lang.set("ru"), apply_lang()))
    en_btn = tk.Button(lang_row, command=lambda: (lang.set("en"), apply_lang()))
    ru_btn.pack(side="left", padx=4)
    en_btn.pack(side="left", padx=4)
    status = tk.StringVar(value="")
    tk.Label(root, textvariable=status, wraplength=420, justify="left").pack(padx=20, pady=8)

    def go() -> None:
        dest = default_install_dir()
        try:
            try:
                ensure_token(interactive=False)
            except AuthNeeded:
                token = ask_token_dialog(root)
                if not token:
                    raise AuthNeeded()
                from github_release import save_token

                save_token(token)
            status.set("…")
            root.update_idletasks()
            install_from_github(dest, shortcuts=True)
            status.set(t("install_done"))
            messagebox.showinfo(APP_NAME, t("install_done"), parent=root)
        except AuthNeeded:
            status.set(TOKEN_URL)
            messagebox.showerror(APP_NAME, TOKEN_URL, parent=root)
        except Exception as exc:
            if github_error_is_auth(exc):
                status.set(TOKEN_URL)
                messagebox.showerror(APP_NAME, TOKEN_URL, parent=root)
                return
            status.set(t("install_fail", error=str(exc)[:240]))
            messagebox.showerror(APP_NAME, t("install_fail", error=str(exc)[:240]), parent=root)

    go_btn = tk.Button(root, command=go)
    go_btn.pack(pady=(0, 16))
    apply_lang()
    root.mainloop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dest", default="")
    parser.add_argument("--lang", default="ru")
    parser.add_argument("--noninteractive", action="store_true")
    parser.add_argument("--no-shortcuts", action="store_true")
    parser.add_argument("--gui", action="store_true")
    ns = parser.parse_args()
    set_lang(ns.lang)
    if ns.noninteractive or ns.dest:
        dest = Path(ns.dest) if ns.dest else default_install_dir()
        try:
            install_from_github(dest, shortcuts=not ns.no_shortcuts)
        except AuthNeeded:
            print(f"auth required: {TOKEN_URL}", file=sys.stderr)
            return 2
        except Exception as exc:
            if github_error_is_auth(exc):
                print(f"auth required: {TOKEN_URL}", file=sys.stderr)
                return 2
            print(f"install failed: {exc}", file=sys.stderr)
            return 1
        print(f"installed: {dest}")
        return 0
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
