"""Rotating redacted logs for GUI and helper."""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zipfile import ZipFile

from redact import redact_text
import version

_MAX_BYTES = 1_000_000
_BACKUP = 3


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_text(str(record.getMessage()))
        record.args = ()
        return True


def gui_log_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    path = Path(root) / "CascadeClient" / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def helper_log_dir() -> Path:
    root = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
    path = Path(root) / "DarkMCascade" / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logger(name: str, directory: Path) -> logging.Logger:
    log = logging.getLogger(name)
    if log.handlers:
        return log
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        directory / f"{name}.log",
        maxBytes=_MAX_BYTES,
        backupCount=_BACKUP,
        encoding="utf-8",
    )
    handler.addFilter(RedactFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


def gui_logger() -> logging.Logger:
    return setup_logger("gui", gui_log_dir())


def helper_logger() -> logging.Logger:
    return setup_logger("helper", helper_log_dir())


def write_report_zip(dest: Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(dest, "w") as archive:
        archive.writestr("version.txt", version.APP_VERSION + "\n")
        for folder in (gui_log_dir(), helper_log_dir()):
            if not folder.is_dir():
                continue
            for path in folder.iterdir():
                if path.is_file():
                    archive.write(path, arcname=f"{folder.name}/{path.name}")
    return dest
