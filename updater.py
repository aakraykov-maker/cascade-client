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
from payload_security import (
    PayloadError,
    assert_safe_zip,
    sibling_sig_path,
    verify_files,
    zip_entry_unsafe,
)
from version import APP_VERSION, write_program_version

WAIT_TIMEOUT_SEC = 60.0
COPY_RETRY_SEC = 60.0
COPY_RETRY_SLEEP_SEC = 0.2
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
DETACHED_APPLY_ENV = "CASCADE_APPLY_DETACHED"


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
    stop_image_pids(Path(install_dir) / "Cascade.exe")


def _finish_install(source: Path, install_dir: Path) -> int:
    """Copy payload into install_dir even if the UI pid is still alive.

    Locked files are retried until COPY_RETRY_SEC. The helper does not return 1
    only because wait_for_pid saw a live parent.
    """
    refuse_settings_target(install_dir)
    deadline = time.time() + COPY_RETRY_SEC
    while True:
        try:
            unlock_install_exe(install_dir)
            copy_files(payload_root(source), install_dir)
            write_program_version(install_dir, APP_VERSION)
            _write_uninstall_registry(install_dir, APP_VERSION)
            start_installed_client(install_dir)
            return 0
        except OSError:
            if time.time() >= deadline:
                gui_logger().exception("payload copy failed")
                return 1
            time.sleep(COPY_RETRY_SLEEP_SEC)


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


def start_installed_client(install_dir: Path) -> None:
    exe = Path(install_dir) / "Cascade.exe"
    if not exe.is_file():
        return
    env = os.environ.copy()
    env.pop(DETACHED_APPLY_ENV, None)
    subprocess.Popen(
        [str(exe), "--after-update"],
        cwd=str(exe.parent),
        env=env,
        close_fds=True,
        creationflags=_detached_creation_flags(),
    )


def apply_extracted(source: Path, install_dir: Path, parent_pid: int) -> int:
    if spawn_detached_self():
        return 0
    refuse_settings_target(install_dir)
    if getattr(sys, "frozen", False):
        wait_for_pid(parent_pid)
    try:
        return _finish_install(source, install_dir)
    except Exception:
        gui_logger().exception("apply extracted failed")
        return 1


def apply_zip(zip_path: Path, install_dir: Path, parent_pid: int, sig_path: Path | None = None) -> int:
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
        return _finish_install(staging, install_dir)
    except Exception:
        gui_logger().exception("apply zip failed")
        shutil.rmtree(staging, ignore_errors=True)
        return 1
    finally:
        shutil.rmtree(staging, ignore_errors=True)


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
            keep = (install / "keep.txt").read_text(encoding="utf-8")
            if hello != "from-zip" or nested != "nested-ok" or keep != "keep-me":
                print("fail: install dir contents", file=sys.stderr)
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
    if before != after:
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


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--self-test"]:
        return self_test()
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
        return apply_extracted(source, Path(args[2]), parent_pid)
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
    return apply_zip(zip_path, install_dir, parent_pid, sig_path=sig_path)


if __name__ == "__main__":
    raise SystemExit(main())
