"""Thin installer: download signed Cascade-payload.zip, unpack, Start Menu shortcut. Does not start the app."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helper_pipe import connect_pipe, owned_by_admin, pipe_exists, pipe_name
from uninstall_stub import write_uninstall_cmd
from version import (
    VERSION_FILENAME,
    compare,
    is_test_version,
    read_program_version,
    strip_release_tag,
    write_program_version,
)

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
        download_to_file,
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
        "already_newer": "Уже установлена более новая версия.",
        "check_failed": "Не удалось проверить последнюю версию.",
        "close_running": "Программа запущена. Закрыть её и продолжить установку?",
        "running_cli": "Программа запущена. Закройте её и повторите установку.",
        "launch_after": "Открыть клиент, когда установка будет завершена",
        "folder": "Папка установки",
        "browse": "Обзор…",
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
        "already_newer": "A newer version is already installed.",
        "check_failed": "Could not check the latest version.",
        "close_running": "The program is running. Close it and continue setup?",
        "running_cli": "The program is running. Close it and run setup again.",
        "launch_after": "Open the client when setup finishes",
        "folder": "Install folder",
        "browse": "Browse…",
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


class NewerInstalledError(RuntimeError):
    """Installed program is newer than the payload being installed."""


class VersionCheckError(RuntimeError):
    """Latest stable release could not be read. Not a newer-installed result."""


class InstallAborted(RuntimeError):
    """Setup stopped without changing the program directory."""


def setup_test_mode() -> bool:
    return os.environ.get("CASCADE_SETUP_TEST", "").strip().lower() in {"1", "true", "yes"}


def settings_dir() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or str(Path.home()))
    return root / "CascadeClient"


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _require_stable_release(release: dict | None) -> str:
    """Return the stable tag version. A missing or test release is a failed check."""
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        raise VersionCheckError(tr("check_failed"))
    tag = str(release.get("tag_name") or "").strip()
    version = strip_release_tag(tag)
    if not version or is_test_version(version):
        raise VersionCheckError(tr("check_failed"))
    return version


def incoming_setup_version(release: dict | None = None) -> str:
    """Version the setup will install.

    A GitHub release, when given, wins. The copy frozen into this exe is not a
    stand-in for the latest stable release. With no release, only an explicit
    CASCADE_SETUP_VERSION (local payload tests) is accepted.
    """
    if release is not None:
        return _require_stable_release(release)
    env = os.environ.get("CASCADE_SETUP_VERSION", "").strip()
    if env:
        return strip_release_tag(env)
    raise VersionCheckError(tr("check_failed"))


def decide_install_action(exe_exists: bool, installed_version: str | None, incoming: str) -> str:
    if not exe_exists:
        return "fresh"
    if installed_version is None:
        return "replace"
    order = compare(incoming, installed_version)
    if order > 0:
        return "replace"
    if order == 0:
        return "repair"
    return "abort_newer"


def refuse_settings_target(dest: Path) -> None:
    settings = settings_dir().resolve()
    target = dest.resolve()
    if target == settings or _is_inside(target, settings):
        raise RuntimeError("refusing to change the settings directory")


def has_program_version(dest: Path) -> bool:
    return (Path(dest) / VERSION_FILENAME).is_file()


def resolve_install_dest(chosen: Path) -> Path:
    """Keep a foreign folder. Install into chosen/Cascade when it has no version file."""
    chosen = Path(chosen)
    if not chosen.exists() or has_program_version(chosen):
        return chosen
    nested = chosen / "Cascade"
    if nested.exists() and not has_program_version(nested):
        raise RuntimeError("refusing to remove a folder without cascade.version")
    return nested


def remove_program_dir(dest: Path) -> None:
    refuse_settings_target(dest)
    target = dest.resolve()
    if target == target.anchor or len(target.parts) < 2:
        raise RuntimeError("refusing to remove a root path")
    if target.name.lower() == "cascadeclient":
        raise RuntimeError("refusing to remove the settings directory")
    if not dest.exists():
        return
    if not has_program_version(dest):
        raise RuntimeError("refusing to remove a folder without cascade.version")
    shutil.rmtree(dest)


def begin_install(work) -> threading.Thread:
    """Run download and install off the UI thread."""
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def list_image_pids(exe: Path) -> list[int]:
    if sys.platform != "win32":
        return []
    try:
        exe = exe.resolve()
    except OSError:
        return []
    if not exe.is_file():
        return []
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        return []
    pids: list[int] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            name = entry.szExeFile
            if name.lower() == exe.name.lower():
                handle = kernel32.OpenProcess(
                    PROCESS_QUERY_LIMITED_INFORMATION, False, entry.th32ProcessID
                )
                if handle:
                    try:
                        buf = ctypes.create_unicode_buffer(32768)
                        size = wintypes.DWORD(len(buf))
                        ok = kernel32.QueryFullProcessImageNameW(
                            handle, 0, buf, ctypes.byref(size)
                        )
                        if ok:
                            image = Path(buf.value).resolve()
                            if image == exe:
                                pids.append(int(entry.th32ProcessID))
                    finally:
                        kernel32.CloseHandle(handle)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


def list_cascade_exe_pids(install_dir: Path) -> list[int]:
    return list_image_pids(install_dir / EXE_NAME)


def list_engine_pids(install_dir: Path) -> list[int]:
    return list_image_pids(install_dir / "_internal" / "bin" / "sing-box.exe")


HELPER_HOST = "127.0.0.1"
HELPER_PORT = 41791
HELPER_AUTH = "DarkMCascadeEngine"
HELPER_TASK = "DarkMCascadeEngine"


def _pipe_helper_op(op: str, timeout: float) -> bool:
    """Send op to a named-pipe helper. False when no such helper is listening."""
    name = pipe_name()
    if not pipe_exists(name):
        return False
    try:
        pipe = connect_pipe(name, 1_000_000)
    except OSError:
        return False

    def exchange() -> None:
        try:
            pipe.send({"id": 1, "body": {"op": op, "auth": HELPER_AUTH}})
            pipe.recv()
        except (OSError, ValueError):
            pass

    if not owned_by_admin(pipe):
        pipe.close()
        return False
    worker = threading.Thread(target=exchange, daemon=True)
    worker.start()
    worker.join(timeout)
    if not worker.is_alive():
        pipe.close()
    return True


def _helper_op(op: str, timeout: float = 8.0) -> None:
    if sys.platform == "win32" and _pipe_helper_op(op, timeout):
        return
    payload = json.dumps({"op": op, "auth": HELPER_AUTH}, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        sock = socket.create_connection((HELPER_HOST, HELPER_PORT), timeout=3.0)
    except OSError:
        return
    try:
        sock.settimeout(timeout)
        sock.sendall(payload)
        sock.recv(4096)
    except OSError:
        return
    finally:
        sock.close()


def stop_installed_helper(dest: Path) -> None:
    """Drop the tunnel, then end leftover helper/engine so onedir files unlock."""
    if setup_test_mode():
        return
    _helper_op("stop")
    _helper_op("quit")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["schtasks", "/End", "/TN", HELPER_TASK],
        capture_output=True,
        check=False,
        creationflags=flags,
    )
    time.sleep(0.4)
    stop_cascade_pids(list_engine_pids(dest))


def stop_cascade_pids(pids: list[int]) -> None:
    if not pids or sys.platform != "win32":
        return
    import ctypes

    kernel32 = ctypes.windll.kernel32
    PROCESS_TERMINATE = 0x0001
    for pid in pids:
        handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
        if not handle:
            continue
        try:
            kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


def ensure_program_not_running(dest: Path, ask_close=None) -> None:
    if setup_test_mode():
        return
    stop_installed_helper(dest)
    pids = list_cascade_exe_pids(dest)
    if not pids:
        return
    if ask_close is not None:
        if not ask_close():
            raise InstallAborted(tr("running_cli"))
    stop_cascade_pids(pids)


def shortcuts_enabled() -> bool:
    if os.environ.get("CASCADE_NO_SHORTCUTS", "").strip():
        return False
    if local_payload() is not None:
        return False
    if os.environ.get("CASCADE_INSTALL_DIR", "").strip():
        return False
    return True


def fetch_latest_release() -> dict:
    try:
        data = api_json(API_LATEST)
    except Exception as exc:
        raise VersionCheckError(tr("check_failed")) from exc
    if not isinstance(data, dict):
        raise VersionCheckError(tr("check_failed"))
    _require_stable_release(data)
    return data


def download_payload_zip(dest_zip: Path, dest_sig: Path) -> None:
    release = fetch_latest_release()
    zip_asset = find_named_asset(release, ASSET_NAME)
    sig_asset = find_named_asset(release, SIG_NAME)
    if zip_asset is None or sig_asset is None:
        raise RuntimeError(f"latest release has no {ASSET_NAME} and {SIG_NAME}")
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    download_to_file(asset_download_url(zip_asset), dest_zip)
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


UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\CascadeClient"


def write_uninstall_stub(dest: Path) -> None:
    write_uninstall_cmd(dest)


def write_uninstall_registry(dest: Path, version: str) -> None:
    if setup_test_mode() or sys.platform != "win32":
        return
    import winreg

    dest = dest.resolve()
    stub = dest / "Uninstall.cmd"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, strip_release_tag(version))
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "DarkM")
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(dest))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, str(stub))
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)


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


def planned_install_action(dest: Path, incoming: str) -> str:
    refuse_settings_target(dest)
    exe_exists = (dest / EXE_NAME).is_file()
    installed = read_program_version(dest)
    action = decide_install_action(exe_exists, installed, incoming)
    if action == "abort_newer":
        raise NewerInstalledError(tr("already_newer"))
    return action


def replace_program_files(dest: Path, unpack, incoming: str, ask_close=None) -> Path:
    dest = resolve_install_dest(Path(dest))
    refuse_settings_target(dest)
    action = planned_install_action(dest, incoming)
    ensure_program_not_running(dest, ask_close=ask_close)
    if action in {"replace", "repair"}:
        remove_program_dir(dest)
    unpack(dest)
    write_program_version(dest, incoming)
    write_uninstall_stub(dest)
    write_uninstall_registry(dest, incoming)
    return dest


def start_installed_client(dest: Path | None = None) -> None:
    target = (dest or install_dir()) / EXE_NAME
    if not target.is_file():
        return
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    subprocess.Popen(
        [str(target)],
        cwd=str(target.parent),
        close_fds=True,
        creationflags=flags,
    )


def run_install(ask_close=None, *, github_only: bool = False, dest: Path | None = None) -> Path:
    dest = resolve_install_dest(Path(dest) if dest is not None else install_dir())
    refuse_settings_target(dest)
    payload = None if github_only else local_payload()
    release = None
    if payload is None:
        release = fetch_latest_release()
    incoming = incoming_setup_version(release)
    planned_install_action(dest, incoming)
    if payload is not None:
        if not payload.is_file():
            raise RuntimeError(f"missing payload: {payload}")
        sig_path = sibling_sig_path(payload)
        _verify_or_delete(payload, sig_path)

        def unpack(target: Path) -> None:
            unpack_zip(payload, target)

        dest = replace_program_files(dest, unpack, incoming, ask_close=ask_close)
    else:
        tmp = Path(tempfile.mkdtemp(prefix="cascade-setup-dl-"))
        zip_path = tmp / ASSET_NAME
        sig_path = tmp / SIG_NAME
        try:
            zip_asset = find_named_asset(release, ASSET_NAME)
            sig_asset = find_named_asset(release, SIG_NAME)
            if zip_asset is None or sig_asset is None:
                raise RuntimeError(f"latest release has no {ASSET_NAME} and {SIG_NAME}")
            zip_path.parent.mkdir(parents=True, exist_ok=True)
            download_to_file(asset_download_url(zip_asset), zip_path)
            sig_path.write_bytes(download_url(asset_download_url(sig_asset)))
            _verify_or_delete(zip_path, sig_path)

            def unpack(target: Path, z=zip_path) -> None:
                unpack_zip(z, target)

            dest = replace_program_files(dest, unpack, incoming, ask_close=ask_close)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        shutil.rmtree(tmp, ignore_errors=True)
    if shortcuts_enabled():
        create_user_shortcuts(dest)
    return dest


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
    dest_var = tk.StringVar(value=str(default_install_dir()))
    folder = tk.Frame(root)
    folder.pack(fill="x", padx=20, pady=(12, 0))
    tk.Label(folder, text=tr("folder"), anchor="w").pack(fill="x")
    dest_row = tk.Frame(folder)
    dest_row.pack(fill="x", pady=(4, 0))
    tk.Entry(dest_row, textvariable=dest_var, width=42).pack(side="left", fill="x", expand=True)

    def browse() -> None:
        from tkinter import filedialog

        chosen = filedialog.askdirectory(
            parent=root,
            initialdir=dest_var.get() or str(default_install_dir()),
            mustexist=False,
        )
        if chosen:
            dest_var.set(chosen)

    tk.Button(dest_row, text=tr("browse"), command=browse).pack(side="left", padx=(8, 0))
    status = tk.StringVar(value="")
    tk.Label(root, textvariable=status, wraplength=420, justify="left").pack(
        padx=20, pady=8
    )
    launch_after = tk.BooleanVar(value=True)
    tk.Checkbutton(
        root,
        text=tr("launch_after"),
        variable=launch_after,
        wraplength=400,
        justify="left",
        anchor="w",
    ).pack(fill="x", padx=20, pady=(0, 8))

    def go() -> None:
        if str(go_btn.cget("state")) == "disabled":
            return
        go_btn.configure(state="disabled")
        status.set(tr("working"))
        chosen = Path(dest_var.get().strip() or default_install_dir())

        def ask_close() -> bool:
            done = threading.Event()
            answer = {"ok": False}

            def ask() -> None:
                try:
                    answer["ok"] = bool(
                        messagebox.askyesno(APP_NAME, tr("close_running"), parent=root)
                    )
                except tk.TclError:
                    answer["ok"] = False
                finally:
                    done.set()

            root.after(0, ask)
            done.wait()
            return bool(answer["ok"])

        def show_error(text: str) -> None:
            status.set(text)
            go_btn.configure(state="normal")
            messagebox.showerror(APP_NAME, text, parent=root)

        def work() -> None:
            try:
                installed = run_install(
                    ask_close=ask_close,
                    github_only=True,
                    dest=chosen,
                )
            except NewerInstalledError as exc:
                text = str(exc)[:240] or tr("already_newer")
                root.after(0, lambda message=text: show_error(message))
                return
            except VersionCheckError as exc:
                text = str(exc)[:240] or tr("check_failed")
                root.after(0, lambda message=text: show_error(message))
                return
            except InstallAborted as exc:
                text = str(exc)[:240] or tr("running_cli")
                root.after(0, lambda message=text: show_error(message))
                return
            except PayloadError as exc:
                text = str(exc)[:240] or tr("bad_sig")
                root.after(0, lambda message=text: show_error(message))
                return
            except Exception as exc:
                text = tr("fail", error=str(exc)[:240])
                root.after(0, lambda message=text: show_error(message))
                return

            def finish(path: Path = installed) -> None:
                open_client = bool(launch_after.get())
                root.destroy()
                if open_client:
                    start_installed_client(path)

            root.after(0, finish)

        begin_install(work)

    go_btn = tk.Button(root, text=tr("go"), command=go)
    go_btn.pack(pady=(0, 16))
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
            installed = run_install()
        except NewerInstalledError as exc:
            print(str(exc) or tr("already_newer"), file=sys.stderr)
            return 1
        except VersionCheckError as exc:
            print(str(exc) or tr("check_failed"), file=sys.stderr)
            return 1
        except InstallAborted as exc:
            print(str(exc) or tr("running_cli"), file=sys.stderr)
            return 1
        except PayloadError as exc:
            print(str(exc) or tr("bad_sig"), file=sys.stderr)
            return 1
        except Exception as exc:
            print(tr("fail", error=str(exc)), file=sys.stderr)
            return 1
        print(tr("done"))
        print(str(installed))
        return 0
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
