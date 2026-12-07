"""Structured service start protocol. Does not start sing-box, the service, or schtasks."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

import engine
import engine_helper
import helper_protocol
from engine_helper import handle_message
from helper_protocol import HELPER_PROTO, LEGACY_AUTH_TOKEN, PIPE_NAME, parse_start_fields


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


class FakeSession:
    def __init__(self) -> None:
        self.proc = None
        self.watch_pid = None
        self.exit_serve = False
        self.allowed_gui = Path("C:/Program Files/DarkM Cascade/Cascade.exe")
        self._lock = threading.Lock()
        self.started_path: Path | None = None
        self.start_calls = 0

    def start(self, config_path: Path) -> str:
        self.started_path = Path(config_path)
        self.start_calls += 1
        return "ready"

    def stop(self) -> None:
        self.proc = None

    def recover(self) -> None:
        return None

    def request_exit(self) -> None:
        self.exit_serve = True
        self.stop()

    def wait_ready(self) -> str:
        return "ready"


def _valid_fields(**overrides) -> dict:
    body = {
        "op": "start",
        "auth": "unit-test-secret",
        "host": "example.invalid",
        "port": 41821,
        "uuid": "00000000-0000-4000-8000-000000000000",
        "bypass": ["notepad.exe"],
        "lan_direct": False,
    }
    body.update(overrides)
    return body


def main() -> int:
    helper_protocol.read_helper_secret = lambda: "unit-test-secret"
    orig_check = engine.check_config
    orig_data_dir = helper_protocol.helper_data_dir
    orig_acl = helper_protocol.apply_admin_acl
    orig_build = engine.build_singbox_config
    orig_image = helper_protocol.process_image_path
    engine.check_config = lambda path: None
    helper_protocol.apply_admin_acl = lambda path, *, user_read_sid="": None

    session = FakeSession()
    denied = handle_message(session, {"op": "start", "host": "example.invalid"})
    expect(denied.get("ok") is False, "start without auth")
    legacy_start = handle_message(session, _valid_fields(auth=LEGACY_AUTH_TOKEN))
    expect(legacy_start.get("ok") is False, "old constant refused on start")
    expect(session.start_calls == 0, "legacy start must not run")
    unknown = handle_message(session, {"op": "nope", "auth": "unit-test-secret"})
    expect(unknown.get("ok") is False, "unknown op")
    ping = handle_message(session, {"op": "ping", "auth": "unit-test-secret"})
    expect(ping.get("ok") is True and ping.get("proto") == HELPER_PROTO, "ping proto")
    expect(
        handle_message(session, {"op": "ping", "auth": LEGACY_AUTH_TOKEN}).get("ok") is False,
        "legacy ping denied",
    )
    expect(
        handle_message(FakeSession(), {"op": "quit", "auth": LEGACY_AUTH_TOKEN}).get("ok") is True,
        "legacy quit allowed",
    )
    expect(
        handle_message(FakeSession(), {"op": "stop", "auth": LEGACY_AUTH_TOKEN}).get("ok") is True,
        "legacy stop allowed",
    )
    expect(
        handle_message(FakeSession(), {"op": "recover", "auth": LEGACY_AUTH_TOKEN}).get("ok")
        is False,
        "legacy recover denied",
    )
    for bad in (
        _valid_fields(config="C:\\temp\\x.json"),
        _valid_fields(path="C:\\temp\\x.json"),
        _valid_fields(file="C:\\temp\\x.json"),
        _valid_fields(extra=1),
        _valid_fields(host="bad host"),
        _valid_fields(port=0),
        _valid_fields(uuid="AAAAAAAA-0000-4000-8000-000000000000"),
        _valid_fields(bypass=["../x.exe"]),
    ):
        expect(handle_message(FakeSession(), bad).get("ok") is False, "rejected bad start")
    parsed, err = parse_start_fields(_valid_fields(config="x"))
    expect(parsed is None and err == "refused", "parse refuses config")

    with TemporaryDirectory(prefix="cascade-watch-") as watch_raw:
        install = Path(watch_raw) / "DarkM Cascade"
        install.mkdir()
        outside = Path(watch_raw) / "other"
        outside.mkdir()
        orig_install = helper_protocol.helper_install_dir
        helper_protocol.helper_install_dir = lambda: install
        try:
            helper_protocol.process_image_path = lambda pid: Path("C:/Windows/System32/notepad.exe")
            watch_bad = handle_message(
                FakeSession(), {"op": "watch", "pid": 44, "auth": "unit-test-secret"}
            )
            expect(watch_bad.get("ok") is False, "watch rejects non-Cascade image")
            helper_protocol.process_image_path = lambda pid: outside / "Cascade.exe"
            watch_out = handle_message(
                FakeSession(), {"op": "watch", "pid": 46, "auth": "unit-test-secret"}
            )
            expect(watch_out.get("ok") is False, "watch rejects Cascade.exe outside install dir")
            helper_protocol.process_image_path = lambda pid: install / "Cascade.exe"
            watch_ok = handle_message(
                FakeSession(), {"op": "watch", "pid": 45, "auth": "unit-test-secret"}
            )
            expect(watch_ok.get("ok") is True, "watch accepts Cascade.exe in install dir")
            prev_cwd = os.getcwd()
            try:
                os.chdir(install)
                helper_protocol.process_image_path = lambda pid: Path("Cascade.exe")
                watch_bare = handle_message(
                    FakeSession(), {"op": "watch", "pid": 47, "auth": "unit-test-secret"}
                )
                expect(
                    watch_bare.get("ok") is False,
                    "bare Cascade.exe rejected even when cwd is the install dir",
                )
            finally:
                os.chdir(prev_cwd)
        finally:
            helper_protocol.helper_install_dir = orig_install

    with TemporaryDirectory(prefix="cascade-helper-proto-") as raw:
        root = Path(raw)
        helper_protocol.helper_data_dir = lambda: root
        builds: list[tuple] = []

        def spy(profile, bypass_paths=None, *, steal_default=False, lan_direct=False, **_kwargs):
            builds.append(
                (
                    profile.host,
                    profile.port,
                    profile.uuid,
                    list(bypass_paths or []),
                    lan_direct,
                    steal_default,
                )
            )
            return orig_build(
                profile,
                bypass_paths,
                steal_default=steal_default,
                lan_direct=lan_direct,
                **_kwargs,
            )

        engine.build_singbox_config = spy
        real = FakeSession()
        fields = _valid_fields(
            host="203.0.113.10",
            port=41821,
            uuid="12345678-1234-1234-1234-123456789abc",
            bypass=["Steam.exe", "game.exe"],
            lan_direct=True,
        )
        reply = handle_message(real, fields)
        expect(reply.get("ok") is True, f"valid start {reply}")
        expect(real.start_calls == 1, "one start")
        expect(real.started_path is not None, "start path")
        started = real.started_path
        expect(str(started).lower().startswith(str(root).lower()), "config under helper dir")
        expect("LocalAppData" not in str(started), "not local app data")
        host, port, uid, names, lan, steal = builds[0]
        expect(
            (host, port, uid, names, lan, steal)
            == (
                "203.0.113.10",
                41821,
                "12345678-1234-1234-1234-123456789abc",
                ["Steam.exe", "game.exe"],
                True,
                False,
            ),
            "builder fields",
        )
        payload = json.loads(started.read_text(encoding="utf-8"))
        expect(payload["outbounds"][0]["server"] == "203.0.113.10", "written host")

    engine.check_config = orig_check
    engine.build_singbox_config = orig_build
    helper_protocol.helper_data_dir = orig_data_dir
    helper_protocol.apply_admin_acl = orig_acl
    helper_protocol.process_image_path = orig_image

    src = Path(engine_helper.__file__).read_text(encoding="utf-8")
    expect("CreateNamedPipe" in src or "win32pipe" in Path(
        Path(engine_helper.__file__).parent / "engine_service.py"
    ).read_text(encoding="utf-8"), "named pipe server")
    expect(PIPE_NAME.endswith("DarkMCascadeEngine"), "pipe name")
    thin = Path(__file__).resolve().parent.joinpath("installer", "thin_setup.py").read_text(
        encoding="utf-8"
    )
    expect("from helper_protocol import" in thin, "installer imports shared constants")
    expect('HELPER_AUTH = "DarkMCascadeEngine"' not in thin, "no copied auth constant")
    expect("message[\"config\"]" not in src, "no config path from client")
    expect(os.getpid() > 0, "pid")
    print("helper protocol tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
