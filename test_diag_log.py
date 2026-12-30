"""Stage 1 diagnostic logging. No TUN, no process, no live firewall."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import client_log
from client_log import (
    full_destination_logs,
    log_degraded,
    log_drop_reason,
    redact_log_text,
    setup_logger,
)
from dns_guard import IfRow, arm_port53_block
from engine import VlessProfile, build_singbox_config, singbox_log_level
from version import APP_VERSION, is_test_version


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


_HOST = "blocked.example"
_IP = "203.0.113.10"
_PORT = "443"
_SAMPLE = (
    f"conn dest={_HOST} ip={_IP} port={_PORT} outbound=proxy result=timeout "
    "password=sample-pass vless://00000000-0000-4000-8000-000000000000@203.0.113.10:443"
)


def _close_logger(name: str) -> None:
    log = logging.getLogger(name)
    for handler in list(log.handlers):
        handler.flush()
        handler.close()
        log.removeHandler(handler)


def _read_log(root: Path, name: str) -> str:
    _close_logger(name)
    return (root / "CascadeClient" / "logs" / f"{name}.log").read_text(encoding="utf-8")


def _assert_version_gate() -> None:
    expect(APP_VERSION == "0.1.7releasetest.3", "APP_VERSION is the test build")
    expect(is_test_version(APP_VERSION), "APP_VERSION is a test version")
    expect(not is_test_version("0.1.2release"), "0.1.2release is not a test version")
    expect(not is_test_version("0.1.3release"), "0.1.3release is not a test version")
    expect(not is_test_version("0.1.4release"), "0.1.4release is not a test version")
    expect(not is_test_version("0.1.5release"), "0.1.5release is not a test version")
    expect(not is_test_version("0.1.6release"), "0.1.6release is not a test version")
    expect(not is_test_version("0.1.7release"), "0.1.7release is not a test version")
    expect(is_test_version("0.1.7releasetest.3"), "0.1.7releasetest.3 stays a test version")
    expect(is_test_version("0.1.7releasetest.2"), "0.1.7releasetest.2 stays a test version")
    expect(is_test_version("0.1.7releasetest.1"), "0.1.7releasetest.1 stays a test version")
    expect(is_test_version("0.1.2releasetest.1"), "0.1.2releasetest.1 stays a test version")
    expect(is_test_version("0.1.3releasetest.6"), "0.1.3releasetest.6 stays a test version")
    expect(is_test_version("0.1.4releasetest.3"), "0.1.4releasetest.3 stays a test version")
    expect(is_test_version("0.1.5releasetest.5"), "0.1.5releasetest.5 stays a test version")
    expect(is_test_version("0.1.6releasetest.1"), "0.1.6releasetest.1 stays a test version")
    expect(is_test_version("0.1.6releasetest.2"), "0.1.6releasetest.2 stays a test version")
    expect(is_test_version("0.1.6releasetest.3"), "0.1.6releasetest.3 stays a test version")
    expect(full_destination_logs(), "test APP_VERSION turns full destination logs on")
    expect(singbox_log_level() == "info", "test APP_VERSION raises sing-box log detail")
    conf = build_singbox_config(
        VlessProfile(
            host="example.invalid",
            port=443,
            uuid="00000000-0000-4000-8000-000000000000",
            remark="t",
        ),
        [],
    )
    expect(conf["log"]["level"] == "info", "test config log level is info")
    with patch.object(client_log.version, "APP_VERSION", "0.1.2release"):
        expect(not is_test_version("0.1.2release"), "stable string stays not a test version")
        expect(not full_destination_logs(), "stable APP_VERSION keeps redacted logs")
        expect(singbox_log_level() == "warn", "stable APP_VERSION keeps warn")
        stable_conf = build_singbox_config(
            VlessProfile(
                host="example.invalid",
                port=443,
                uuid="00000000-0000-4000-8000-000000000000",
                remark="t",
            ),
            [],
        )
        expect(stable_conf["log"]["level"] == "warn", "stable config log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.3release"):
        expect(not full_destination_logs(), "0.1.3release keeps full destination logs off")
        expect(singbox_log_level() == "warn", "0.1.3release keeps sing-box log at warn")
        public_conf = build_singbox_config(
            VlessProfile(
                host="example.invalid",
                port=443,
                uuid="00000000-0000-4000-8000-000000000000",
                remark="t",
            ),
            [],
        )
        expect(public_conf["log"]["level"] == "warn", "0.1.3release config log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.4release"):
        expect(not full_destination_logs(), "0.1.4release keeps full destination logs off")
        expect(singbox_log_level() == "warn", "0.1.4release keeps sing-box log at warn")
        public_conf = build_singbox_config(
            VlessProfile(
                host="example.invalid",
                port=443,
                uuid="00000000-0000-4000-8000-000000000000",
                remark="t",
            ),
            [],
        )
        expect(public_conf["log"]["level"] == "warn", "0.1.4release config log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.5release"):
        expect(not full_destination_logs(), "0.1.5release keeps full destination logs off")
        expect(singbox_log_level() == "warn", "0.1.5release keeps sing-box log at warn")
        public_conf = build_singbox_config(
            VlessProfile(
                host="example.invalid",
                port=443,
                uuid="00000000-0000-4000-8000-000000000000",
                remark="t",
            ),
            [],
        )
        expect(public_conf["log"]["level"] == "warn", "0.1.5release config log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.4releasetest.3"):
        expect(full_destination_logs(), "test APP_VERSION still turns full destination logs on")
        expect(singbox_log_level() == "info", "test APP_VERSION still raises sing-box log detail")
    expect(full_destination_logs(), "APP_VERSION patch does not stick")
    expect(singbox_log_level() == "info", "test log level returns after the patch")


def _assert_redaction_modes() -> None:
    with patch.object(client_log.version, "APP_VERSION", "0.1.2release"):
        stable = redact_log_text(_SAMPLE)
        expect(_HOST not in stable, "stable redacts host")
        expect(_IP not in stable, "stable redacts ip")
        expect("[redacted-host]" in stable, "stable host placeholder")
        expect("[redacted-ip]" in stable, "stable ip placeholder")
        expect("sample-pass" not in stable, "stable still strips password")
        expect("vless://[redacted]" in stable, "stable still strips vless")
        expect("powershell.exe" in redact_log_text("run powershell.exe"), "file suffix stays")

    with patch.object(client_log.version, "APP_VERSION", "0.1.3release"):
        public = redact_log_text(_SAMPLE)
        expect(_HOST not in public, "public mode redacts host")
        expect(_IP not in public, "public mode redacts ip")
        expect("[redacted-host]" in public, "public host placeholder")
        expect("[redacted-ip]" in public, "public ip placeholder")
        expect("sample-pass" not in public, "public mode still strips password")
        expect("vless://[redacted]" in public, "public mode still strips vless")
    with patch.object(client_log.version, "APP_VERSION", "0.1.4release"):
        public = redact_log_text(_SAMPLE)
        expect(_HOST not in public, "public mode redacts host")
        expect(_IP not in public, "public mode redacts ip")
        expect("[redacted-host]" in public, "public host placeholder")
        expect("[redacted-ip]" in public, "public ip placeholder")
        expect("sample-pass" not in public, "public mode still strips password")
        expect("vless://[redacted]" in public, "public mode still strips vless")
    with patch.object(client_log.version, "APP_VERSION", "0.1.5release"):
        public = redact_log_text(_SAMPLE)
        expect(_HOST not in public, "0.1.5release redacts host")
        expect(_IP not in public, "0.1.5release redacts ip")
        expect("[redacted-host]" in public, "0.1.5release host placeholder")
        expect("[redacted-ip]" in public, "0.1.5release ip placeholder")
        expect("sample-pass" not in public, "0.1.5release still strips password")
        expect("vless://[redacted]" in public, "0.1.5release still strips vless")
    with patch.object(client_log.version, "APP_VERSION", "0.1.7release"):
        public = redact_log_text(_SAMPLE)
        expect(_HOST not in public, "public mode redacts host")
        expect(_IP not in public, "public mode redacts ip")
        expect("[redacted-host]" in public, "public host placeholder")
        expect("[redacted-ip]" in public, "public ip placeholder")
        expect("sample-pass" not in public, "public mode still strips password")
        expect("vless://[redacted]" in public, "public mode still strips vless")
    with patch.object(client_log.version, "APP_VERSION", "0.1.4releasetest.3"):
        opened = redact_log_text(_SAMPLE)
        expect(_HOST in opened, "test mode keeps host")
        expect(_IP in opened, "test mode keeps ip")
        expect(_PORT in opened, "test mode keeps port")
        expect("outbound=proxy" in opened, "test mode keeps outbound")
        expect("result=timeout" in opened, "test mode keeps timeout")
        expect("sample-pass" not in opened, "test mode still strips password")
        expect("vless://[redacted]" in opened, "test mode still strips vless")
        expect("00000000-0000-4000-8000-000000000000" not in opened, "test mode still strips uuid")


def _assert_logger_modes() -> None:
    old = os.environ.get("LOCALAPPDATA")
    try:
        with TemporaryDirectory(prefix="cascade-diag-stable-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("diag-stable")
            with patch.object(client_log.version, "APP_VERSION", "0.1.2release"):
                log = setup_logger("diag-stable")
                log.info("%s", _SAMPLE)
                text = _read_log(Path(raw), "diag-stable")
            expect(_HOST not in text, "stable file redacts host")
            expect(_IP not in text, "stable file redacts ip")
            expect("sample-pass" not in text, "stable file strips password")

        with TemporaryDirectory(prefix="cascade-diag-public-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("diag-public")
            with patch.object(client_log.version, "APP_VERSION", "0.1.3release"):
                log = setup_logger("diag-public")
                log.info("%s", _SAMPLE)
                text = _read_log(Path(raw), "diag-public")
            expect(_HOST not in text, "public file redacts host")
            expect(_IP not in text, "public file redacts ip")
            expect("sample-pass" not in text, "public file strips password")

        with TemporaryDirectory(prefix="cascade-diag-public4-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("diag-public4")
            with patch.object(client_log.version, "APP_VERSION", "0.1.4release"):
                log = setup_logger("diag-public4")
                log.info("%s", _SAMPLE)
                text = _read_log(Path(raw), "diag-public4")
            expect(_HOST not in text, "0.1.4release file redacts host")
            expect(_IP not in text, "0.1.4release file redacts ip")
            expect("sample-pass" not in text, "0.1.4release file strips password")

        with TemporaryDirectory(prefix="cascade-diag-public5-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("diag-public5")
            with patch.object(client_log.version, "APP_VERSION", "0.1.5release"):
                log = setup_logger("diag-public5")
                log.info("%s", _SAMPLE)
                text = _read_log(Path(raw), "diag-public5")
            expect(_HOST not in text, "0.1.5release file redacts host")
            expect(_IP not in text, "0.1.5release file redacts ip")
            expect("sample-pass" not in text, "0.1.5release file strips password")

        with TemporaryDirectory(prefix="cascade-diag-test-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("diag-test")
            with patch.object(client_log.version, "APP_VERSION", "0.1.4releasetest.3"):
                log = setup_logger("diag-test")
                log.info("%s", _SAMPLE)
                text = _read_log(Path(raw), "diag-test")
            expect(_HOST in text, "test file keeps host")
            expect(_IP in text, "test file keeps ip")
            expect(_PORT in text, "test file keeps port")
            expect("sample-pass" not in text, "test file still strips password")
            expect("vless://[redacted]" in text, "test file still strips vless")
    finally:
        _close_logger("diag-stable")
        _close_logger("diag-public")
        _close_logger("diag-public4")
        _close_logger("diag-public5")
        _close_logger("diag-test")
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def _assert_drop_reason() -> None:
    old = os.environ.get("LOCALAPPDATA")
    try:
        with TemporaryDirectory(prefix="cascade-diag-drop-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("gui")
            token = log_drop_reason("path_down")
            expect(token == "path_down", "drop helper returns the token")
            log_drop_reason("health_api_lost")
            log_drop_reason("health_engine_dead")
            log_drop_reason("health_adapter_gone")
            log_drop_reason("health_iface_gone")
            log_degraded(True)
            text = _read_log(Path(raw), "gui")
            expect("drop_reason=path_down" in text, "path_down token")
            expect("drop_reason=health_api_lost" in text, "health_api_lost token")
            expect("drop_reason=health_engine_dead" in text, "health_engine_dead token")
            expect("drop_reason=health_adapter_gone" in text, "health_adapter_gone token")
            expect("drop_reason=health_iface_gone" in text, "health_iface_gone token")
            expect("link_state=link_degraded" in text, "degraded token")
    finally:
        _close_logger("gui")
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def _assert_port53_exit_text() -> None:
    old = os.environ.get("LOCALAPPDATA")
    ethernet = IfRow("Ethernet", 6, True, False)
    try:
        with TemporaryDirectory(prefix="cascade-diag-p53-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            _close_logger("helper")
            with (
                patch("dns_guard.read_if_rows", return_value=[ethernet]),
                patch("dns_guard.read_address_types", return_value={"ethernet": 6}),
                patch("dns_guard._clear_port53_filters", return_value=(0, "")),
                patch(
                    "dns_guard._arm_port53_filters",
                    return_value=(
                        1,
                        "wfp filter add failed password=sample-pass host=blocked.example",
                        [],
                    ),
                ),
                patch.object(client_log.version, "APP_VERSION", "0.1.2release"),
            ):
                aliases = arm_port53_block()
            expect(aliases == [], "failed arm returns no aliases")
            text = _read_log(Path(raw), "helper")
            expect("port 53 block failed code=1" in text, "failure code logged")
            expect("wfp filter add failed" in text, "wfp text logged")
            expect("sample-pass" not in text, "failure password stripped")
            expect(_HOST not in text, "stable failure host redacted")
    finally:
        _close_logger("helper")
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def main() -> int:
    _assert_version_gate()
    _assert_redaction_modes()
    _assert_logger_modes()
    _assert_drop_reason()
    _assert_port53_exit_text()
    print("diag log tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
