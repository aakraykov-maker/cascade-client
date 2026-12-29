"""Apply a payload zip to the install dir after the parent process exits.

Does not touch %LOCALAPPDATA%\\CascadeClient and does not register autostart.
After a successful copy, starts install_dir\\Cascade.exe if that file exists.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
import ctypes
from ctypes import wintypes

from client_log import gui_logger
from i18n import t
from payload_security import (
    ASSET_NAME,
    PayloadError,
    assert_safe_zip,
    sibling_sig_path,
    verify_files,
    zip_entry_unsafe,
)
from release_manifest import check_manifest, load_signed_manifest
from uninstall_stub import write_uninstall_cmd
from version import APP_VERSION, read_program_version, strip_release_tag, write_program_version

WAIT_TIMEOUT_SEC = 60.0
COPY_RETRY_SEC = 60.0
COPY_RETRY_SLEEP_SEC = 0.2
NEW_EXE_WATCH_SEC = 10.0
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
DETACHED_APPLY_ENV = "CASCADE_APPLY_DETACHED"
PREV_DIR_NAME = "Cascade.prev"
KEEP_INSTALL_FILES = frozenset({"cascade.version", "Uninstall.cmd"})
STAGING_PREFIXES = ("cascade-payload-", "cascade-unpack-")
MB_ICONINFORMATION = 0x00000040


def settings_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(root) / "CascadeClient"


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\CascadeClient"


def _write_uninstall_registry(install_dir: Path, version: str) -> None:
    if sys.platform != "win32":
        return
    if os.environ.get("CASCADE_SETUP_TEST", "").strip().lower() in {"1", "true", "yes"}:
        return
    dest = Path(install_dir).resolve()
    temp_root = Path(os.environ.get("TEMP") or os.environ.get("TMP") or tempfile.gettempdir()).resolve()
    try:
        dest.relative_to(temp_root)
        return
    except ValueError:
        pass
    import winreg

    stub = dest / "Uninstall.cmd"
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "DarkM cascade-client")
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "DarkM")
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(dest))
            winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, str(stub))
            winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
    except OSError:
        return


def refuse_settings_target(install_dir: Path) -> None:
    settings = settings_dir()
    if not settings.exists():
        if _is_inside(install_dir, settings):
            raise SystemExit("refusing to write into the settings directory")
        return
    if _is_inside(install_dir, settings):
        raise SystemExit("refusing to write into the settings directory")


def wait_for_pid(pid: int, timeout: float = WAIT_TIMEOUT_SEC) -> bool:
    """Return True when pid is gone. False on timeout. pid <= 0 is already gone."""
    if pid <= 0:
        return True
    if sys.platform == "win32":
        import ctypes

        SYNCHRONIZE = 0x00100000
        WAIT_OBJECT_0 = 0
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return True
        try:
            result = ctypes.windll.kernel32.WaitForSingleObject(
                handle, int(timeout * 1000)
            )
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
        return result == WAIT_OBJECT_0
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.2)
    try:
        os.kill(pid, 0)
    except OSError:
        return True
    return False


def _safe_members(archive: zipfile.ZipFile, dest: Path) -> list[zipfile.ZipInfo]:
    dest_resolved = dest.resolve()
    members: list[zipfile.ZipInfo] = []
    for info in archive.infolist():
        if zip_entry_unsafe(info.filename):
            raise RuntimeError(f"unsafe zip path: {info.filename}")
        name = info.filename.replace("\\", "/")
        if not name or name.endswith("/"):
            continue
        target = (dest / name).resolve()
        if not _is_inside(target, dest_resolved) and target != dest_resolved:
            raise RuntimeError(f"unsafe zip path: {info.filename}")
        members.append(info)
    return members


def extract_zip(zip_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        members = _safe_members(archive, dest)
        for info in members:
            name = info.filename.replace("\\", "/")
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)


def payload_root(extracted: Path) -> Path:
    children = [p for p in extracted.iterdir()]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return extracted


def copy_files(source: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for root, _dirs, files in os.walk(source):
        rel = Path(root).relative_to(source)
        target_dir = dest / rel
        if _is_inside(target_dir, settings_dir()):
            raise SystemExit("refusing to write into the settings directory")
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            src_file = Path(root) / name
            dst_file = target_dir / name
            if _is_inside(dst_file, settings_dir()):
                raise SystemExit("refusing to write into the settings directory")
            tmp = dst_file.with_name(dst_file.name + ".new")
            shutil.copy2(src_file, tmp)
            os.replace(tmp, dst_file)


def pids_for_image(exe: Path) -> list[int]:
    """PIDs whose image is exe. Used to unlock install_dir\\Cascade.exe before copy."""
    try:
        target = Path(exe).resolve()
    except OSError:
        return []
    if not target.is_file() or sys.platform != "win32":
        return []
    kernel32 = ctypes.windll.kernel32
    th32cs_snapprocess = 0x00000002
    query_limited = 0x1000
    invalid = ctypes.c_void_p(-1).value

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

    snapshot = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
    if snapshot == invalid:
        return []
    pids: list[int] = []
    me = os.getpid()
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            if entry.szExeFile.lower() == target.name.lower():
                pid = int(entry.th32ProcessID)
                if pid != me:
                    handle = kernel32.OpenProcess(query_limited, False, pid)
                    if handle:
                        try:
                            buf = ctypes.create_unicode_buffer(32768)
                            size = wintypes.DWORD(len(buf))
                            ok = kernel32.QueryFullProcessImageNameW(
                                handle, 0, buf, ctypes.byref(size)
                            )
                            if ok and Path(buf.value).resolve() == target:
                                pids.append(pid)
                        finally:
                            kernel32.CloseHandle(handle)
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


def stop_image_pids(exe: Path) -> None:
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32
    for pid in pids_for_image(exe):
        handle = kernel32.OpenProcess(0x0001, False, int(pid))
        if not handle:
            continue
        try:
            kernel32.TerminateProcess(handle, 1)
        finally:
            kernel32.CloseHandle(handle)


def unlock_install_exe(install_dir: Path) -> None:
    """Stop leftover install-dir Cascade.exe (helper) so the new files can replace it."""
    exe = Path(install_dir) / "Cascade.exe"
    stop_image_pids(exe)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline and pids_for_image(exe):
        time.sleep(0.05)


def _finish_install(
    source: Path,
    install_dir: Path,
    *,
    manifest_path: Path | None = None,
    allow_test: bool = False,
    staging_dir: Path | None = None,
) -> int:
    """Copy the new payload over the install, then roll back if it does not stay up.

    The install is snapshotted to Cascade.prev once. Locked files are retried
    until COPY_RETRY_SEC. A dead new exe restores that one snapshot.
    """
    refuse_settings_target(install_dir)
    try:
        version = accepted_payload_version(
            manifest_path,
            allow_test=allow_test,
            staging_dir=staging_dir,
        )
    except PayloadError:
        gui_logger().exception("manifest rejected")
        return 1
    try:
        prev = snapshot_install(install_dir)
    except Exception:
        gui_logger().exception("install snapshot failed")
        return 1
    tree = payload_root(source)
    deadline = time.time() + _copy_retry_sec()
    while True:
        try:
            unlock_install_exe(install_dir)
            copy_files(tree, install_dir)
            remove_stale_files(install_dir, tree)
            write_program_version(install_dir, version)
            write_uninstall_cmd(install_dir)
            _write_uninstall_registry(install_dir, version)
            break
        except OSError:
            if time.time() >= deadline:
                gui_logger().exception("payload copy failed")
                _rollback_install(install_dir, prev)
                return 1
            time.sleep(COPY_RETRY_SLEEP_SEC)
    try:
        proc = start_installed_client(install_dir)
    except OSError:
        gui_logger().exception("relaunch failed")
        _rollback_install(install_dir, prev)
        return 1
    if proc is not None and not new_exe_stayed_up(proc):
        gui_logger().error("new exe exited within the watch window")
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass
        _rollback_install(install_dir, prev)
        return 1
    return 0


def _detached_creation_flags() -> int:
    if sys.platform != "win32":
        return 0
    return (
        int(getattr(subprocess, "DETACHED_PROCESS", 0))
        | int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        | int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        | CREATE_BREAKAWAY_FROM_JOB
    )


def spawn_detached_self() -> bool:
    """Re-launch this apply process so it survives when the old UI exits.

    Old frozen clients Popen the payload restarter without DETACHED_PROCESS.
    When they destroy the window, Windows kills that child and leave
    Cascade.exe.new behind. A frozen restarter immediately starts a
    breakaway copy of itself, then the first process exits.
    """
    if os.environ.get(DETACHED_APPLY_ENV, "").strip() == "1":
        return False
    if not getattr(sys, "frozen", False):
        return False
    env = os.environ.copy()
    env[DETACHED_APPLY_ENV] = "1"
    exe = str(Path(sys.executable).resolve())
    try:
        subprocess.Popen(
            [exe, *sys.argv[1:]],
            cwd=str(Path(exe).parent),
            env=env,
            close_fds=True,
            creationflags=_detached_creation_flags(),
        )
    except OSError:
        gui_logger().exception("detached apply spawn failed")
        return False
    return True


def start_installed_client(install_dir: Path):
    exe = Path(install_dir) / "Cascade.exe"
    if not exe.is_file():
        return None
    env = os.environ.copy()
    env.pop(DETACHED_APPLY_ENV, None)
    return subprocess.Popen(
        [str(exe), "--after-update"],
        cwd=str(exe.parent),
        env=env,
        close_fds=True,
        creationflags=_detached_creation_flags(),
    )


def _copy_retry_sec() -> float:
    raw = os.environ.get("CASCADE_COPY_RETRY_SEC", "").strip()
    if not raw:
        return COPY_RETRY_SEC
    try:
        return float(raw)
    except ValueError:
        return COPY_RETRY_SEC


def _watch_sec() -> float:
    raw = os.environ.get("CASCADE_UPDATE_WATCH_SEC", "").strip()
    if not raw:
        return NEW_EXE_WATCH_SEC
    try:
        return float(raw)
    except ValueError:
        return NEW_EXE_WATCH_SEC


def _update_test_mode() -> bool:
    return os.environ.get("CASCADE_UPDATE_TEST", "").strip().lower() in {"1", "true", "yes"}


def new_exe_stayed_up(proc: object) -> bool:
    """True when the new process is still running after the watch window."""
    poll = getattr(proc, "poll", None)
    if not callable(poll):
        return True
    if poll() is not None:
        return False
    limit = _watch_sec()
    if limit <= 0:
        return True
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if poll() is not None:
            return False
        time.sleep(0.05)
    return poll() is None


def show_rollback_message(text: str | None = None) -> None:
    message = text or t("update_rollback", "ru")
    if _update_test_mode():
        dest = os.environ.get("CASCADE_ROLLBACK_MESSAGE_FILE", "").strip()
        if dest:
            Path(dest).write_text(message, encoding="utf-8")
        return
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, message, "DarkM cascade-client", MB_ICONINFORMATION)


def previous_install_dir(install_dir: Path) -> Path:
    return Path(install_dir).resolve().parent / PREV_DIR_NAME


def snapshot_install(install_dir: Path) -> Path | None:
    """Copy the install to Cascade.prev once. Refuses to wipe a foreign prev folder."""
    install_dir = Path(install_dir).resolve()
    if not install_dir.is_dir() or not any(install_dir.iterdir()):
        return None
    prev = previous_install_dir(install_dir)
    if prev == install_dir:
        raise RuntimeError("refusing to snapshot onto the install dir")
    if prev.exists():
        has_files = any(prev.iterdir())
        if has_files and not (prev / "cascade.version").is_file():
            raise RuntimeError("refusing to replace Cascade.prev without cascade.version")
        shutil.rmtree(prev)
    shutil.copytree(install_dir, prev)
    return prev


def restore_snapshot(install_dir: Path, prev: Path) -> None:
    install_dir = Path(install_dir).resolve()
    prev = Path(prev).resolve()
    if prev.name != PREV_DIR_NAME or prev.parent != install_dir.parent:
        raise RuntimeError("refusing to restore from an unexpected folder")
    if not (prev / "cascade.version").is_file():
        raise RuntimeError("refusing to restore without cascade.version")
    if install_dir.exists() and not (install_dir / "cascade.version").is_file():
        raise RuntimeError("refusing to remove a folder without cascade.version")
    if install_dir.exists():
        shutil.rmtree(install_dir)
    shutil.copytree(prev, install_dir)


def remove_stale_files(install_dir: Path, source: Path) -> None:
    """Delete install files that the new payload does not contain."""
    keep: set[str] = set()
    for dirpath, _dirs, files in os.walk(source):
        for name in files:
            rel = (Path(dirpath) / name).relative_to(source).as_posix()
            keep.add(rel)
    install_dir = Path(install_dir)
    for dirpath, _dirs, files in os.walk(install_dir, topdown=False):
        current = Path(dirpath)
        for name in files:
            rel = (current / name).relative_to(install_dir).as_posix()
            if rel not in keep and rel not in KEEP_INSTALL_FILES:
                (current / name).unlink()
        if current == install_dir:
            continue
        rel_dir = current.relative_to(install_dir).as_posix()
        if not (source / rel_dir).is_dir():
            try:
                current.rmdir()
            except OSError:
                pass


def delete_staging(path: Path | None) -> None:
    if path is None:
        return
    target = Path(path)
    try:
        if not target.exists():
            return
        resolved = target.resolve()
    except OSError:
        return
    if not resolved.name.startswith(STAGING_PREFIXES):
        return
    shutil.rmtree(resolved, ignore_errors=True)
    if not resolved.exists() or _update_test_mode() or sys.platform != "win32":
        return
    if any(mark in resolved.name for mark in ('"', "&", "|", ">")):
        return
    script = f'ping 127.0.0.1 -n 6 >nul & rmdir /s /q "{resolved}"'
    try:
        subprocess.Popen(
            ["cmd", "/c", script],
            close_fds=True,
            creationflags=_detached_creation_flags(),
        )
    except OSError:
        gui_logger().exception("staging delete schedule failed")


def implicit_staging_dir(source: Path) -> Path | None:
    parent = Path(source).resolve().parent
    if parent.name.startswith("cascade-payload-"):
        return parent
    return None


def accepted_payload_version(
    manifest_path: Path | None,
    *,
    allow_test: bool,
    staging_dir: Path | None,
) -> str:
    if manifest_path is None:
        return APP_VERSION
    document = load_signed_manifest(manifest_path)
    zip_path = None
    if staging_dir is not None:
        candidate = Path(staging_dir) / ASSET_NAME
        if candidate.is_file():
            zip_path = candidate
    if zip_path is None:
        raise PayloadError("manifest required")
    check_manifest(
        document,
        tag=str(document.get("version") or ""),
        allow_test=allow_test,
        zip_path=zip_path,
    )
    return strip_release_tag(str(document.get("version") or ""))


def _rollback_install(install_dir: Path, prev: Path | None) -> None:
    if prev is None:
        return
    try:
        restore_snapshot(install_dir, prev)
    except Exception:
        gui_logger().exception("rollback restore failed")
        return
    show_rollback_message()
    try:
        start_installed_client(install_dir)
    except OSError:
        gui_logger().exception("rollback relaunch failed")


def apply_extracted(
    source: Path,
    install_dir: Path,
    parent_pid: int,
    *,
    manifest_path: Path | None = None,
    allow_test: bool = False,
    staging_dir: Path | None = None,
) -> int:
    if spawn_detached_self():
        return 0
    refuse_settings_target(install_dir)
    staging = staging_dir if staging_dir is not None else implicit_staging_dir(source)
    try:
        if getattr(sys, "frozen", False):
            wait_for_pid(parent_pid)
        return _finish_install(
            source,
            install_dir,
            manifest_path=manifest_path,
            allow_test=allow_test,
            staging_dir=staging,
        )
    except Exception:
        gui_logger().exception("apply extracted failed")
        return 1
    finally:
        delete_staging(staging)


def apply_zip(
    zip_path: Path,
    install_dir: Path,
    parent_pid: int,
    sig_path: Path | None = None,
    *,
    manifest_path: Path | None = None,
    allow_test: bool = False,
    staging_dir: Path | None = None,
) -> int:
    if spawn_detached_self():
        return 0
    refuse_settings_target(install_dir)
    sig = sig_path if sig_path is not None else sibling_sig_path(zip_path)
    try:
        verify_files(zip_path, sig)
    except PayloadError:
        gui_logger().exception("payload verify failed")
        for path in (zip_path, sig):
            try:
                if path.is_file():
                    path.unlink()
            except OSError:
                gui_logger().exception("rejected payload delete failed")
        return 1
    refuse_settings_target(install_dir)
    staging = Path(tempfile.mkdtemp(prefix="cascade-unpack-"))
    try:
        assert_safe_zip(zip_path)
        extract_zip(zip_path, staging)
        if getattr(sys, "frozen", False):
            wait_for_pid(parent_pid)
        return _finish_install(
            staging,
            install_dir,
            manifest_path=manifest_path,
            allow_test=allow_test,
            staging_dir=staging_dir or staging,
        )
    except Exception:
        gui_logger().exception("apply zip failed")
        return 1
    finally:
        delete_staging(staging)
        if staging_dir is not None and staging_dir.resolve() != staging.resolve():
            delete_staging(staging_dir)


def _settings_unchanged(before: tuple[tuple[str, int, int], ...], after: tuple[tuple[str, int, int], ...]) -> bool:
    """Rejected payloads are logged under logs/. That is not a settings change."""

    def keep(rows: tuple[tuple[str, int, int], ...]) -> tuple[tuple[str, int, int], ...]:
        return tuple(row for row in rows if row[0] != "logs" and not row[0].startswith("logs/"))

    return keep(before) == keep(after)


def _snapshot(path: Path) -> tuple[tuple[str, int, int], ...]:
    if not path.exists():
        return ()
    rows: list[tuple[str, int, int]] = []
    for root, _dirs, files in os.walk(path):
        for name in files:
            full = Path(root) / name
            try:
                st = full.stat()
            except OSError:
                continue
            rel = str(full.relative_to(path)).replace("\\", "/")
            rows.append((rel, int(st.st_mtime_ns), int(st.st_size)))
    return tuple(sorted(rows))


def self_test() -> int:
    from nacl.signing import SigningKey
    import payload_security as sec

    os.environ["CASCADE_UPDATE_TEST"] = "1"
    os.environ["CASCADE_UPDATE_WATCH_SEC"] = "0"
    settings = settings_dir()
    before = _snapshot(settings)
    original = sec.UPDATE_PUBLIC_KEY_HEX
    key = SigningKey.generate()
    sec.UPDATE_PUBLIC_KEY_HEX = key.verify_key.encode().hex()
    try:
        with tempfile.TemporaryDirectory(prefix="cascade-updater-test-") as raw:
            td = Path(raw)
            install = td / "install"
            install.mkdir()
            (install / "keep.txt").write_text("keep-me", encoding="utf-8")
            write_program_version(install, "0.0.2")
            zip_path = td / "tiny.zip"
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("hello.txt", "from-zip")
                archive.writestr("nested/a.txt", "nested-ok")
            sig_path = sibling_sig_path(zip_path)
            sig_path.write_bytes(key.sign(zip_path.read_bytes()).signature)
            code = apply_zip(zip_path, install, parent_pid=0, sig_path=sig_path)
            if code != 0:
                print("fail: apply_zip returned", code, file=sys.stderr)
                return 1
            hello = (install / "hello.txt").read_text(encoding="utf-8")
            nested = (install / "nested" / "a.txt").read_text(encoding="utf-8")
            if hello != "from-zip" or nested != "nested-ok":
                print("fail: install dir contents", file=sys.stderr)
                return 1
            if (install / "keep.txt").exists():
                print("fail: stale install file was kept", file=sys.stderr)
                return 1
            if read_program_version(install) != APP_VERSION:
                print("fail: version file", file=sys.stderr)
                return 1
            if not (install / "Uninstall.cmd").is_file():
                print("fail: uninstall cmd was not rewritten", file=sys.stderr)
                return 1
            if (install / "Cascade.exe").exists():
                print("fail: test zip must not contain Cascade.exe", file=sys.stderr)
                return 1
            launched: list[object] = []
            real_popen = subprocess.Popen

            def fake_popen(cmd, **kwargs):
                launched.append((list(cmd), kwargs))

                class Proc:
                    pid = 1

                    def poll(self):
                        return None

                return Proc()

            subprocess.Popen = fake_popen  # type: ignore[method-assign]
            try:
                (install / "Cascade.exe").write_bytes(b"fake-installed-exe")
                extracted = td / "extracted"
                extracted.mkdir()
                (extracted / "hello2.txt").write_text("from-extracted", encoding="utf-8")
                (extracted / "Cascade.exe").write_bytes(b"new-exe")
                code = apply_extracted(extracted, install, parent_pid=0)
                if code != 0:
                    print("fail: apply_extracted returned", code, file=sys.stderr)
                    return 1
                if (install / "hello2.txt").read_text(encoding="utf-8") != "from-extracted":
                    print("fail: apply_extracted did not copy", file=sys.stderr)
                    return 1
                if (install / "Cascade.exe").read_bytes() != b"new-exe":
                    print("fail: apply_extracted did not replace exe", file=sys.stderr)
                    return 1
                if (
                    len(launched) != 1
                    or Path(launched[0][0][0]).name != "Cascade.exe"
                    or launched[0][0][1:] != ["--after-update"]
                ):
                    print("fail: apply_extracted did not relaunch", launched, file=sys.stderr)
                    return 1
                if test_live_parent_applies(td, install, launched, real_popen) != 0:
                    return 1
            finally:
                subprocess.Popen = real_popen  # type: ignore[method-assign]
            slip = td / "slip.zip"
            with zipfile.ZipFile(slip, "w") as archive:
                archive.writestr("../escape.txt", "nope")
            slip_sig = sibling_sig_path(slip)
            slip_sig.write_bytes(key.sign(slip.read_bytes()).signature)
            before_install = _snapshot(install)
            if apply_zip(slip, install, parent_pid=0, sig_path=slip_sig) == 0:
                print("fail: zip slip must be rejected", file=sys.stderr)
                return 1
            if _snapshot(install) != before_install:
                print("fail: zip slip changed install dir", file=sys.stderr)
                return 1
            flipped = td / "flipped.zip"
            flipped.write_bytes(zip_path.read_bytes())
            blob = bytearray(flipped.read_bytes())
            blob[0] ^= 0x01
            flipped.write_bytes(bytes(blob))
            flipped_sig = sibling_sig_path(flipped)
            flipped_sig.write_bytes(sig_path.read_bytes())
            if apply_zip(flipped, install, parent_pid=0, sig_path=flipped_sig) == 0:
                print("fail: flipped zip must be rejected", file=sys.stderr)
                return 1
    finally:
        sec.UPDATE_PUBLIC_KEY_HEX = original
    after = _snapshot(settings)
    if not _settings_unchanged(before, after):
        print("fail: settings dir changed", file=sys.stderr)
        return 1
    print("updater self-test ok")
    return 0


def test_live_parent_applies(
    td: Path,
    install: Path,
    launched: list[object],
    real_popen,
) -> int:
    """Parent pid still alive must copy and start, not return 1."""
    alive = real_popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        live_src = td / "live-parent"
        live_src.mkdir()
        (live_src / "from-live-parent.txt").write_text("copied-while-parent-alive", encoding="utf-8")
        (live_src / "Cascade.exe").write_bytes(b"live-parent-exe")
        launched.clear()
        code = apply_extracted(live_src, install, parent_pid=int(alive.pid))
        if code != 0:
            print("fail: test_live_parent_applies returned", code, file=sys.stderr)
            return 1
        marker = (install / "from-live-parent.txt").read_text(encoding="utf-8")
        if marker != "copied-while-parent-alive":
            print("fail: test_live_parent_applies did not copy", file=sys.stderr)
            return 1
        if (install / "Cascade.exe").read_bytes() != b"live-parent-exe":
            print("fail: test_live_parent_applies did not replace exe", file=sys.stderr)
            return 1
        if alive.poll() is not None:
            print("fail: test_live_parent_applies parent exited before apply", file=sys.stderr)
            return 1
        if (
            len(launched) != 1
            or Path(launched[0][0][0]).name != "Cascade.exe"
            or launched[0][0][1:] != ["--after-update"]
        ):
            print("fail: test_live_parent_applies did not start client", launched, file=sys.stderr)
            return 1
    finally:
        alive.kill()
        alive.wait(timeout=5)
    return 0


def _take_option(args: list[str], name: str) -> tuple[list[str], str | None]:
    kept: list[str] = []
    value: str | None = None
    index = 0
    while index < len(args):
        if args[index] == name and index + 1 < len(args):
            value = args[index + 1]
            index += 2
            continue
        kept.append(args[index])
        index += 1
    return kept, value


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--self-test"]:
        return self_test()
    allow_test = "--allow-test" in args
    args = [item for item in args if item != "--allow-test"]
    args, manifest_text = _take_option(args, "--manifest")
    args, staging_text = _take_option(args, "--staging")
    manifest_path = Path(manifest_text) if manifest_text else None
    staging_dir = Path(staging_text) if staging_text else None
    if args[:1] == ["--apply-extracted"]:
        if len(args) != 4:
            print(
                "usage: updater.py --apply-extracted <dir> <install_dir> <parent_pid>",
                file=sys.stderr,
            )
            return 2
        try:
            parent_pid = int(args[3])
        except ValueError:
            print("invalid parent pid", file=sys.stderr)
            return 2
        source = Path(args[1])
        if not source.is_dir():
            print("extracted dir not found", file=sys.stderr)
            return 2
        return apply_extracted(
            source,
            Path(args[2]),
            parent_pid,
            manifest_path=manifest_path,
            allow_test=allow_test,
            staging_dir=staging_dir,
        )
    if len(args) not in {3, 4}:
        print("usage: updater.py <zip> <install_dir> <parent_pid> [sig]", file=sys.stderr)
        print("       updater.py --apply-extracted <dir> <install_dir> <parent_pid>", file=sys.stderr)
        print("       updater.py --self-test", file=sys.stderr)
        return 2
    zip_path = Path(args[0])
    install_dir = Path(args[1])
    try:
        parent_pid = int(args[2])
    except ValueError:
        print("invalid parent pid", file=sys.stderr)
        return 2
    if not zip_path.is_file():
        print("zip not found", file=sys.stderr)
        return 2
    sig_path = Path(args[3]) if len(args) == 4 else sibling_sig_path(zip_path)
    return apply_zip(
        zip_path,
        install_dir,
        parent_pid,
        sig_path=sig_path,
        manifest_path=manifest_path,
        allow_test=allow_test,
        staging_dir=staging_dir,
    )


if __name__ == "__main__":
    raise SystemExit(main())
