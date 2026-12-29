"""Stage 4 job object and readiness. No TUN, no sing-box run."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sys
import threading
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import client_log

from engine import (
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    LEGACY_TUN_NAMES,
    TUN_INTERFACE_NAME,
    EngineSupervisor,
    ReadinessReason,
    VlessProfile,
    _JobExtendedLimit,
    _k32,
    attach_clash_api,
    build_singbox_config,
    check_config,
    clash_version_ok,
    create_kill_on_close_job,
    ensure_engine,
    job_limit_flags,
    reserve_loopback_port,
    tun_adapter_present,
    wintun_devnode_present,
    wait_until_ready,
    write_runtime_config,
)


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


DOC_V4 = "192.0.2.1"
DOC_V6 = "2001:db8::1"
DOC_HOST = "example.invalid"
DUMMY_ID = "00000000-0000-0000-0000-000000000000"
SECRET = "stage4-secret"


def _profile(host: str) -> VlessProfile:
    return VlessProfile(host=host, port=443, uuid=DUMMY_ID, remark="t")


class _VersionHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        auth = self.headers.get("Authorization", "")
        if path != "/version" or auth != f"Bearer {SECRET}":
            self.send_response(401)
            self.end_headers()
            return
        body = b'{"version":"stage4"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: object) -> None:
        return


class _Alive:
    def __init__(self, port: int, secret: str, living: bool = True) -> None:
        self.api_port = port
        self.api_secret = secret
        self._living = living

    def alive(self) -> bool:
        return self._living


def _assert_ctypes() -> None:
    expect(_k32.CreateJobObjectW.argtypes == [wintypes.LPVOID, wintypes.LPCWSTR], "CreateJobObjectW argtypes")
    expect(_k32.CreateJobObjectW.restype is wintypes.HANDLE, "CreateJobObjectW restype")
    expect(_k32.SetInformationJobObject.restype is wintypes.BOOL, "SetInformationJobObject restype")
    expect(_k32.SetInformationJobObject.argtypes is not None, "SetInformationJobObject argtypes")
    expect(len(_k32.SetInformationJobObject.argtypes) == 4, "SetInformationJobObject arity")
    expect(_k32.AssignProcessToJobObject.restype is wintypes.BOOL, "AssignProcessToJobObject restype")
    expect(_k32.AssignProcessToJobObject.argtypes == [wintypes.HANDLE, wintypes.HANDLE], "AssignProcessToJobObject argtypes")
    expect(_k32.CreateProcessW.argtypes is not None, "CreateProcessW argtypes")
    expect(_k32.CreateProcessW.restype is wintypes.BOOL, "CreateProcessW restype")
    expect(ctypes.sizeof(_JobExtendedLimit) == 144, "extended job info matches Win64")


def _assert_job_object() -> None:
    job = create_kill_on_close_job()
    try:
        flags = job_limit_flags(job)
        expect(
            flags & JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
            "job kills processes when the handle closes",
        )
    finally:
        _k32.CloseHandle(job)


def _assert_waiter_records_exit() -> None:
    sup = EngineSupervisor()
    script = "import sys; sys.stderr.write('stage4-stderr-marker\\n'); sys.stderr.flush(); raise SystemExit(3)"
    try:
        sup.spawn([sys.executable, "-c", script])
        expect(sup.process_handle is not None, "one process handle")
        expect(sup.job_handle is not None, "job handle")
        assert sup._waiter is not None
        sup._waiter.join(timeout=15)
        expect(sup.exit_code == 3, f"waiter exit code {sup.exit_code}")
        expect(any("stage4-stderr-marker" in line for line in sup.stderr_lines), "waiter kept stderr")
        expect("sing-box" not in script, "stderr process is not sing-box")
        log = logging.getLogger("helper")
        for handler in log.handlers:
            handler.flush()
        root = os.environ.get("LOCALAPPDATA")
        expect(bool(root), "stderr log uses a temp directory")
        logged = (Path(root) / "CascadeClient" / "logs" / "helper.log").read_text(encoding="utf-8")
        expect("stage4-stderr-marker" in logged, "process exit writes stderr to the log")
    finally:
        sup.stop()
        expect(sup.process_handle is None, "process handle closed")


def _assert_kill_on_close() -> None:
    sup = EngineSupervisor()
    try:
        sup.spawn([sys.executable, "-c", "import time; time.sleep(30)"])
        expect(sup.alive(), "sleeper is alive inside the job")
        sup.stop()
        expect(not sup.alive(), "closing the job ended the process")
        expect(sup.exit_code is not None, "waiter recorded an exit code")
        expect(sup.exit_code != 259, "exit code is not STILL_ACTIVE")
    finally:
        sup.stop()


def _assert_readiness() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _VersionHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        expect(clash_version_ok(port, SECRET), "bearer /version is 200")
        expect(not clash_version_ok(port, "wrong"), "wrong bearer is not ready")
        alive = _Alive(port, SECRET, True)
        ready = wait_until_ready(alive, timeout=2.0, adapter_up=lambda: True)
        expect(ready.ok and ready.reason is ReadinessReason.READY, "version and adapter are ready")
        missing = wait_until_ready(alive, timeout=0.4, adapter_up=lambda: False)
        expect(missing.ok is False and missing.reason is ReadinessReason.TUN_ABSENT, "missing adapter is typed")
        dead = _Alive(port, SECRET, False)
        exited = wait_until_ready(dead, timeout=2.0, adapter_up=lambda: True)
        expect(exited.reason is ReadinessReason.PROCESS_EXITED, "dead process is typed")
        offline = _Alive(1, SECRET, True)
        failed = wait_until_ready(offline, timeout=0.5, adapter_up=lambda: True)
        expect(failed.reason is ReadinessReason.VERSION_FAILED, "no /version is typed")
    finally:
        server.shutdown()
        server.server_close()


def _assert_socks_clash() -> None:
    """Real sing-box, socks inbound only. Does not create a TUN."""
    socks_port = reserve_loopback_port()
    api_port = reserve_loopback_port()
    secret = "stage4-socks"
    payload = {
        "log": {"level": "warn", "timestamp": True},
        "inbounds": [
            {
                "type": "socks",
                "tag": "socks-in",
                "listen": "127.0.0.1",
                "listen_port": socks_port,
            }
        ],
        "outbounds": [{"type": "direct", "tag": "direct"}],
        "experimental": {
            "clash_api": {
                "external_controller": f"127.0.0.1:{api_port}",
                "secret": secret,
            }
        },
    }
    expect("tun" not in json.dumps(payload), "socks check has no tun inbound")
    with TemporaryDirectory(prefix="cascade-s4-socks-") as raw:
        dest = Path(raw) / "socks.json"
        dest.write_text(json.dumps(payload), encoding="utf-8")
        check_config(dest)
        sup = EngineSupervisor()
        try:
            sup.api_port = api_port
            sup.api_secret = secret
            sup.spawn([str(ensure_engine()), "run", "-c", str(dest)])
            ready = wait_until_ready(sup, timeout=8.0, adapter_up=lambda: True)
            detail = " ".join(sup.stderr_lines[-3:])
            expect(ready.ok, f"socks clash api not ready ({ready.reason.value}) {detail}")
            expect(clash_version_ok(api_port, secret), "live /version stays 200")
            expect(not clash_version_ok(api_port, "other"), "live /version rejects a bad bearer")
        finally:
            sup.stop()


def _assert_configs() -> None:
    cases = (
        (DOC_V4, False, False),
        (DOC_V6, False, False),
        (DOC_HOST, False, False),
        (DOC_V4, True, False),
        (DOC_V4, False, True),
    )
    with TemporaryDirectory(prefix="cascade-s4-") as raw:
        root = Path(raw)
        for index, (host, lan, steal) in enumerate(cases):
            conf = build_singbox_config(_profile(host), [], lan_direct=lan, steal_default=steal)
            tun = conf["inbounds"][0]
            expect(tun["strict_route"] is False, "strict_route stays false")
            expect("stack" not in tun, "stack is not set")
            expect(conf["log"]["level"] == "warn", "public log level stays warn")
            expect(conf["route"]["rules"][0].get("action") == "sniff", "sniff is first")
            expect(
                conf["route"]["rules"][1] == {"port": 53, "action": "hijack-dns"},
                "port 53 hijack follows sniff",
            )
            dest = root / f"case-{index}.json"
            write_runtime_config(_profile(host), dest, lan_direct=lan, steal_default=steal)
            attach_clash_api(dest, port=9, secret="stage4-check")
            loaded = json.loads(dest.read_text(encoding="utf-8"))
            clash = loaded["experimental"]["clash_api"]
            expect(clash["external_controller"] == "127.0.0.1:9", "clash api is loopback")
            expect("stack" not in loaded["inbounds"][0], "attach does not set stack")
            check_config(dest)
        with patch.object(client_log.version, "APP_VERSION", "0.1.2release"):
            stable = build_singbox_config(_profile(DOC_V4), [])
            expect(stable["log"]["level"] == "warn", "stable log level stays warn")
        with patch.object(client_log.version, "APP_VERSION", "0.1.3release"):
            public = build_singbox_config(_profile(DOC_V4), [])
            expect(public["log"]["level"] == "warn", "0.1.3release log level stays warn")
        with patch.object(client_log.version, "APP_VERSION", "0.1.4release"):
            current = build_singbox_config(_profile(DOC_V4), [])
            expect(current["log"]["level"] == "warn", "0.1.4release log level stays warn")
        with patch.object(client_log.version, "APP_VERSION", "0.1.5release"):
            current = build_singbox_config(_profile(DOC_V4), [])
            expect(current["log"]["level"] == "warn", "0.1.5release log level stays warn")
        with patch.object(client_log.version, "APP_VERSION", "0.1.6release"):
            current = build_singbox_config(_profile(DOC_V4), [])
            expect(current["log"]["level"] == "warn", "0.1.6release log level stays warn")
        with patch.object(client_log.version, "APP_VERSION", "0.1.7release"):
            current = build_singbox_config(_profile(DOC_V4), [])
            expect(current["log"]["level"] == "warn", "0.1.7release log level stays warn")


def _tun_presence() -> tuple[tuple[str, bool, bool], ...]:
    names = (TUN_INTERFACE_NAME, *LEGACY_TUN_NAMES)
    return tuple((name, tun_adapter_present(name), wintun_devnode_present(name)) for name in names)


def _close_helper_log() -> None:
    log = logging.getLogger("helper")
    for handler in list(log.handlers):
        handler.flush()
        handler.close()
        log.removeHandler(handler)


def main() -> int:
    before = _tun_presence()
    old = os.environ.get("LOCALAPPDATA")
    try:
        with TemporaryDirectory(prefix="cascade-supervisor-log-") as raw:
            os.environ["LOCALAPPDATA"] = raw
            try:
                _assert_ctypes()
                _assert_job_object()
                _assert_waiter_records_exit()
                _assert_kill_on_close()
                _assert_readiness()
                _assert_socks_clash()
                _assert_configs()
            finally:
                _close_helper_log()
    finally:
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old
    after = _tun_presence()
    expect(before == after, "tests did not create or remove tun adapters")
    print("engine supervisor tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
