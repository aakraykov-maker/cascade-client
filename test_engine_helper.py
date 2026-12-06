"""Helper protocol and task args. Does not start sing-box or change routes."""

from __future__ import annotations

from pathlib import Path

from engine_helper import (
    AUTH_TOKEN,
    EngineSession,
    _task_create_args,
    handle_message,
)

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _method(src: str, name: str) -> str:
    token = f"def {name}"
    start = src.find(token)
    expect(start >= 0, f"missing {name}")
    rest = src[start + len(token) :]
    nxt = rest.find("\n    def ")
    return src[start:] if nxt < 0 else src[start : start + len(token) + nxt]


def main() -> int:
    session = EngineSession()
    expect(handle_message(session, {"op": "ping", "auth": AUTH_TOKEN}) == {"ok": True}, "ping")
    denied = handle_message(session, {"op": "ping"})
    expect(denied.get("ok") is False, "ping without auth")
    unknown = handle_message(session, {"op": "nope", "auth": AUTH_TOKEN})
    expect(unknown.get("ok") is False, "unknown op")
    args = _task_create_args()
    expect("/IT" not in args, "task is not interactive")
    expect("/RL" not in args and "HIGHEST" not in args, "not interactive-highest")
    expect("/RU" in args and "SYSTEM" in args, "SYSTEM principal")
    expect("/F" in args, "replace with /F")
    expect("--engine-helper" in " ".join(args), "helper flag")
    helper_src = ROOT.joinpath("engine_helper.py").read_text(encoding="utf-8")
    expect("multiprocessing" not in helper_src, "no multiprocessing pipe")
    expect("127.0.0.1" in helper_src, "loopback helper")
    expect('"/End"' in helper_src, "dead helper is ended")
    run_existing = _method(helper_src, "try_run_existing_task")
    expect("end_helper_task" in run_existing, "end before /Run when ping failed")
    expect("returncode" in run_existing, "/Run result is checked")
    expect("return wait_for_helper(" in run_existing, "True only when helper accepts")
    req = _method(helper_src, "request_install_helper")
    expect("helper_task_exists" in req, "no UAC when task exists")
    expect(req.find("helper_task_exists") < req.find("ShellExecuteW"), "task check before runas")
    app_src = ROOT.joinpath("app.py").read_text(encoding="utf-8")
    connect = _method(app_src, "connect")
    expect("ping_helper" not in connect, "connect does not block on helper")
    expect("wait_for_helper" not in connect, "connect does not wait on UI thread")
    expect("try_run_existing_task" not in connect, "connect does not run the task on UI thread")
    expect("draw_connect(\"connecting\")" in connect, "connecting state from controller")
    expect("threading.Thread" in connect, "connect work is off the UI thread")
    ensure = _method(app_src, "_ensure_helper")
    expect("try_run_existing_task" in ensure, "dead task is restarted")
    expect("request_install_helper" in ensure, "dead task is replaced if /Run fails")
    expect("helper_task_exists" not in ensure, "existing task is not a hard stop")
    expect("start_engine" not in ensure, "GUI does not start sing-box")
    ui_src = ROOT.joinpath("ui.py").read_text(encoding="utf-8")
    expect("_tick_connect" in ui_src, "connect button animation")
    print("engine helper tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
