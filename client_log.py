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


class RedactFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


def log_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    path = Path(root) / "CascadeClient" / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logger(name: str) -> logging.Logger:
    log = logging.getLogger(name)
    if log.handlers:
        return log
    directory = log_dir()
    handler = RotatingFileHandler(
        directory / f"{name}.log",
        maxBytes=_MAX_BYTES,
        backupCount=_BACKUP,
        encoding="utf-8",
    )
    handler.addFilter(RedactFilter())
    handler.setFormatter(
        RedactFormatter("%(asctime)s %(levelname)s %(message)s")
    )
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


def gui_logger() -> logging.Logger:
    return setup_logger("gui")


def helper_logger() -> logging.Logger:
    return setup_logger("helper")


def write_report_zip(dest: Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    folder = log_dir()
    with ZipFile(dest, "w") as archive:
        archive.writestr("version.txt", version.APP_VERSION + "\n")
        if folder.is_dir():
            for path in folder.iterdir():
                if path.is_file():
                    archive.write(path, arcname=f"logs/{path.name}")
    return dest
