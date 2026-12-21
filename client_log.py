"""Rotating redacted logs for GUI and helper."""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zipfile import ZipFile

from redact import redact_hosts, redact_ips, redact_secrets
import version

_MAX_BYTES = 1_000_000
_BACKUP = 3
DROP_REASON_TOKENS = frozenset({
    "path_down",
    "health_api_lost",
    "health_engine_dead",
    "health_adapter_gone",
    "health_iface_gone",
})
DEGRADED_TOKEN = "link_degraded"


def full_destination_logs() -> bool:
    """True only for a test program version. Stable builds stay redacted."""
    return version.is_test_version(version.APP_VERSION)


def redact_log_text(text: str) -> str:
    """Secrets always go. Destinations stay only in a test build."""
    cleaned = redact_secrets(text)
    if full_destination_logs():
        return cleaned
    return redact_hosts(redact_ips(cleaned))


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_log_text(str(record.getMessage()))
        record.args = ()
        return True


class RedactFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_log_text(super().format(record))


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


def log_drop_reason(reason: str) -> str:
    """Write a grep-able drop token to gui.log. Returns the token used."""
    token = reason if reason in DROP_REASON_TOKENS else "health_engine_dead"
    try:
        gui_logger().warning("drop_reason=%s", token)
    except Exception:
        pass
    return token


def log_degraded(active: bool) -> None:
    """Grep-able degraded token. Does not drop the tunnel."""
    try:
        gui_logger().warning("link_state=%s", DEGRADED_TOKEN if active else "link_ok")
    except Exception:
        pass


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
