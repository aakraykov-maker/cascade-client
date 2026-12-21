"""sing-box stderr reaches helper.log redacted. No process, no TUN."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import client_log
from engine import EngineSupervisor
from engine_helper import _detail


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


_FAKE_ID = "00000000-0000-4000-8000-000000000099"
_FAKE_IP = "203.0.113.55"
_LINE = (
    "FATAL inbound failed peer "
    + _FAKE_IP
    + " id "
    + _FAKE_ID
    + " password=sample-pass token=sample-token private_key=sample-key"
    + ' "secret": "json-sample-secret"'
    + " Bearer sample-bearer vless://"
    + _FAKE_ID
    + "@"
    + _FAKE_IP
    + ":443 -----BEGIN PRIVATE KEY-----pem-sample-body-----END PRIVATE KEY-----"
)


def _close_helper() -> None:
    log = logging.getLogger("helper")
    for handler in list(log.handlers):
        handler.flush()
        handler.close()
        log.removeHandler(handler)


def _assert_process_exit_log() -> None:
    line = "set ipv6 address: Element not found"
    script = (
        "import sys; sys.stderr.write("
        + repr(line + "\n")
        + "); sys.stderr.flush(); raise SystemExit(3)"
    )
    _close_helper()
    with TemporaryDirectory(prefix="cascade-stderr-exit-") as raw:
        os.environ["LOCALAPPDATA"] = raw
        sup = EngineSupervisor()
        try:
            sup.spawn([sys.executable, "-c", script])
            assert sup._waiter is not None
            sup._waiter.join(timeout=15)
            detail = _detail(sup)
            text = _read_log(Path(raw))
        finally:
            sup.stop()
        expect(detail == line, "ui detail is the stderr line")
        expect(line in text, "process-exit log stores the stderr line")
        expect("stage4-stderr-marker" not in text, "log is not only the marker")
        expect(text.count("sing-box:") >= 1, "log names sing-box")


def _read_log(root: Path) -> str:
    _close_helper()
    return (root / "CascadeClient" / "logs" / "helper.log").read_text(encoding="utf-8")


def _assert_test_mode_keeps_destination() -> None:
    _close_helper()
    with TemporaryDirectory(prefix="cascade-stderr-testmode-") as raw:
        os.environ["LOCALAPPDATA"] = raw
        with patch.object(client_log, "full_destination_logs", return_value=True):
            sup = EngineSupervisor()
            line = (
                "INFO inbound connection to blocked.example:443 "
                + _FAKE_IP
                + " outbound/proxy password=sample-pass"
            )
            sup._remember_stderr(line)
            text = _read_log(Path(raw))
        expect("blocked.example" in text, "test mode keeps host")
        expect(_FAKE_IP in text, "test mode keeps ip")
        expect("443" in text, "test mode keeps port")
        expect("outbound/proxy" in text, "test mode keeps outbound")
        expect("sample-pass" not in text, "test mode still strips password")
        expect(sup.process_handle is None, "test mode starts no process")


def main() -> int:
    old = os.environ.get("LOCALAPPDATA")
    try:
        with TemporaryDirectory(prefix="cascade-stderr-log-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            root = Path(raw)
            with patch.object(client_log, "full_destination_logs", return_value=False):
                sup = EngineSupervisor()
                expect(sup.process_handle is None, "no process started")
                sup._remember_stderr(_LINE)
                for _ in range(3):
                    sup._remember_stderr(_LINE)
                text = _read_log(root)
                expect(text.count("FATAL inbound failed") == 1, "first line kept once")
                expect("suppressed" not in text, "repeats are not copied before flush")
                sup._flush_stderr_suppressed()
                sup._remember_stderr("WARN route changed")
                sup._remember_stderr("WARN route changed")
                sup._remember_stderr("WARN route changed")
                sup._flush_stderr_suppressed()
                text = _read_log(root)
                expect("FATAL inbound failed" in text, "message meaning kept")
                expect(text.count("FATAL inbound failed") == 1, "repeated line stayed limited")
                expect("suppressed 3 repeat(s)" in text, "repeat count kept")
                expect(text.count("WARN route changed") == 1, "new line kept once")
                expect("suppressed 2 repeat(s)" in text, "new line repeats limited")
                expect(_FAKE_ID not in text, "uuid stripped")
                expect(_FAKE_IP not in text, "ip stripped")
                expect("sample-pass" not in text, "password stripped")
                expect("sample-token" not in text, "token stripped")
                expect("sample-key" not in text, "private key field stripped")
                expect("json-sample-secret" not in text, "quoted secret stripped")
                expect("sample-bearer" not in text, "bearer stripped")
                expect("pem-sample-body" not in text, "pem body stripped")
                expect("vless://[redacted]" in text, "vless link stripped")
                expect("[redacted-id]" in text, "uuid placeholder")
                expect("[redacted-ip]" in text, "ip placeholder")
                expect("[redacted-key]" in text, "pem placeholder")
                expect("BEGIN PRIVATE KEY" not in text, "pem header stripped")
                expect(sup.process_handle is None, "still no process")
            _close_helper()
            _assert_process_exit_log()
            _assert_test_mode_keeps_destination()
        print("stderr log tests ok")
        return 0
    finally:
        _close_helper()
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


if __name__ == "__main__":
    raise SystemExit(main())
