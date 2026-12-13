"""Rollback and staging cleanup on a temp install. Does not touch the live client."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import updater
from i18n import t
from version import read_program_version, write_program_version

REAL_PROGRAM = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / "Cascade"


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def not_real(path: Path) -> None:
    resolved = path.resolve()
    expect(resolved != REAL_PROGRAM.resolve(), "test used the real program dir")
    expect(REAL_PROGRAM.resolve() not in resolved.parents, "test nested in the real program dir")


def _env() -> dict[str, str | None]:
    keys = (
        "CASCADE_UPDATE_TEST",
        "CASCADE_UPDATE_WATCH_SEC",
        "CASCADE_COPY_RETRY_SEC",
        "CASCADE_ROLLBACK_MESSAGE_FILE",
    )
    return {key: os.environ.get(key) for key in keys}


def _restore_env(saved: dict[str, str | None]) -> None:
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def main() -> int:
    saved = _env()
    os.environ["CASCADE_UPDATE_TEST"] = "1"
    os.environ["CASCADE_UPDATE_WATCH_SEC"] = "0"
    os.environ["CASCADE_COPY_RETRY_SEC"] = "0"
    launched: list[list[str]] = []
    real_popen = updater.subprocess.Popen
    real_copy = updater.copy_files

    def dead_popen(cmd, **kwargs):
        launched.append(list(cmd))

        class Proc:
            pid = len(launched)

            def poll(self):
                return 1 if self.pid == 1 else None

            def kill(self):
                return None

        return Proc()

    try:
        with tempfile.TemporaryDirectory(prefix="cascade-rollback-") as raw:
            root = Path(raw)
            install = root / "Cascade"
            install.mkdir()
            not_real(install)
            (install / "old.txt").write_text("old-file", encoding="utf-8")
            (install / "Cascade.exe").write_bytes(b"old-exe")
            write_program_version(install, "0.0.4betatest.18")
            message_file = root / "rollback.txt"
            os.environ["CASCADE_ROLLBACK_MESSAGE_FILE"] = str(message_file)
            staging = Path(tempfile.mkdtemp(prefix="cascade-payload-", dir=root))
            source = staging / "unpacked"
            source.mkdir()
            (source / "new.txt").write_text("new-file", encoding="utf-8")
            (source / "Cascade.exe").write_bytes(b"new-exe")
            updater.subprocess.Popen = dead_popen  # type: ignore[method-assign]
            try:
                code = updater.apply_extracted(source, install, parent_pid=0, staging_dir=staging)
            finally:
                updater.subprocess.Popen = real_popen  # type: ignore[method-assign]
            expect(code == 1, "dead exe must fail the apply")
            expect((install / "old.txt").read_text(encoding="utf-8") == "old-file", "old file restored")
            expect(not (install / "new.txt").exists(), "new file rolled back")
            expect((install / "Cascade.exe").read_bytes() == b"old-exe", "old exe restored")
            expect(read_program_version(install) == "0.0.4betatest.18", "old version restored")
            expect(message_file.read_text(encoding="utf-8") == t("update_rollback", "ru"), "russian rollback message")
            expect(not staging.exists(), "staging dir deleted after rollback")
            expect(len(launched) == 2, "new exe and the restored exe were both started")
            expect(launched[1][1:] == ["--after-update"], "restored exe skips autoconnect")

            message_file.unlink()
            launched.clear()
            updater.subprocess.Popen = dead_popen  # type: ignore[method-assign]

            def boom(source_dir: Path, dest: Path) -> None:
                (dest / "corrupt.txt").write_text("bad", encoding="utf-8")
                raise OSError("disk")

            updater.copy_files = boom  # type: ignore[method-assign]
            staging_fail = Path(tempfile.mkdtemp(prefix="cascade-payload-", dir=root))
            fail_source = staging_fail / "unpacked"
            fail_source.mkdir()
            (fail_source / "Cascade.exe").write_bytes(b"nope")
            try:
                failed = updater.apply_extracted(
                    fail_source, install, parent_pid=0, staging_dir=staging_fail
                )
            finally:
                updater.copy_files = real_copy  # type: ignore[method-assign]
            expect(failed == 1, "copy failure must fail the apply")
            expect(not (install / "corrupt.txt").exists(), "partial copy was restored")
            expect((install / "old.txt").read_text(encoding="utf-8") == "old-file", "old file kept after copy failure")
            expect(read_program_version(install) == "0.0.4betatest.18", "version kept after copy failure")
            expect(message_file.is_file(), "copy failure shows the rollback message")
            expect(not staging_fail.exists(), "staging dir deleted after copy failure")
    finally:
        updater.subprocess.Popen = real_popen  # type: ignore[method-assign]
        updater.copy_files = real_copy  # type: ignore[method-assign]
        _restore_env(saved)
    print("update rollback tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
