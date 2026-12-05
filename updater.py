"""Apply a payload zip to the install dir after the parent process exits.

Does not start Cascade.exe, does not touch %LOCALAPPDATA%\\CascadeClient,
and does not register autostart.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

WAIT_TIMEOUT_SEC = 60.0


def settings_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(root) / "CascadeClient"


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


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


def apply_zip(zip_path: Path, install_dir: Path, parent_pid: int) -> int:
    refuse_settings_target(install_dir)
    if not wait_for_pid(parent_pid, WAIT_TIMEOUT_SEC):
        return 1
    refuse_settings_target(install_dir)
    staging = Path(tempfile.mkdtemp(prefix="cascade-unpack-"))
    try:
        extract_zip(zip_path, staging)
        copy_files(payload_root(staging), install_dir)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return 0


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
    settings = settings_dir()
    before = _snapshot(settings)
    with tempfile.TemporaryDirectory(prefix="cascade-updater-test-") as raw:
        td = Path(raw)
        install = td / "install"
        install.mkdir()
        (install / "keep.txt").write_text("keep-me", encoding="utf-8")
        zip_path = td / "tiny.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("hello.txt", "from-zip")
            archive.writestr("nested/a.txt", "nested-ok")
        code = apply_zip(zip_path, install, parent_pid=0)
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
    after = _snapshot(settings)
    if before != after:
        print("fail: settings dir changed", file=sys.stderr)
        return 1
    print("updater self-test ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--self-test"]:
        return self_test()
    if len(args) != 3:
        print("usage: updater.py <zip> <install_dir> <parent_pid>", file=sys.stderr)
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
    return apply_zip(zip_path, install_dir, parent_pid)


if __name__ == "__main__":
    raise SystemExit(main())
