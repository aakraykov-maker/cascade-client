"""Order and cleanup decisions. Does not start sing-box or change routes."""

from __future__ import annotations

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import (
    VlessProfile,
    build_singbox_config,
    connect_sequence,
    drop_leftover_tun,
    failure_cleanup_sequence,
    log_shows_engine_ready,
    may_steal_default_route,
    wait_for_engine_ready,
)
from i18n import t
from ui import version_text
from version import APP_VERSION, is_newer


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _sample() -> VlessProfile:
    return VlessProfile(
        host="127.0.0.1",
        port=443,
        uuid="00000000-0000-0000-0000-000000000000",
        remark="t",
    )


def main() -> int:
    expect(APP_VERSION == "0.0.2fix", "APP_VERSION")
    expect(version_text() == "ver. 0.0.2fix", "version_text")
    expect(is_newer("0.0.2fix", "0.0.2"), "0.0.2fix newer than 0.0.2")
    expect(t("update_body", "ru") == "Вам доступно обновление клиента. Хотите обновиться сейчас?", "ru update")
    expect(not may_steal_default_route(path_ready=False), "no steal before path")
    expect(may_steal_default_route(path_ready=True), "steal after path")
    expect(connect_sequence(path_ready=False) == ("abort",), "abort sequence")
    expect(
        connect_sequence(path_ready=True) == ("start_tun", "wait_started", "mark_connected"),
        "ready sequence",
    )
    expect(failure_cleanup_sequence()[0] == "stop_engine", "stop first")
    expect(failure_cleanup_sequence()[-1] == "drop_leftover_tun", "then drop tun")
    idle = build_singbox_config(_sample(), [], steal_default=False)
    tun = idle["inbounds"][0]
    expect(tun["auto_route"] is False, "no auto_route until ready")
    expect(tun["strict_route"] is False, "no strict_route kill switch")
    armed = build_singbox_config(_sample(), [], steal_default=True)
    expect(armed["inbounds"][0]["auto_route"] is True, "auto_route after ready")
    expect(armed["inbounds"][0]["strict_route"] is False, "strict_route stays off")
    cmds = drop_leftover_tun(apply=False)
    expect(cmds[0][0] == "netsh", "cleanup is netsh")
    expect("cascade" in " ".join(cmds[0]), "cleanup names tun iface")
    expect(log_shows_engine_ready("INFO sing-box started (0.01s)"), "ready marker")
    expect(not log_shows_engine_ready("INFO something else"), "not ready")
    wait_for_engine_ready(io.BytesIO(b"INFO inbound/tun[tun-in]: started\n"))
    wait_for_engine_ready(io.BytesIO(b"INFO sing-box started (0.02s)\n"))
    with TemporaryDirectory() as raw:
        dest = Path(raw) / "run.json"
        from engine import write_runtime_config

        write_runtime_config(_sample(), dest, steal_default=False)
        loaded = json.loads(dest.read_text(encoding="utf-8"))
        expect(loaded["inbounds"][0]["auto_route"] is False, "written idle tun")
    print("connect order tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
