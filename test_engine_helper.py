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
    token = f"def {name}("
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
    orig_stop = EngineSession._stop_locked

    def _fake_stop(self) -> None:
        self.proc = None

    EngineSession._stop_locked = _fake_stop
    try:
        quitting = EngineSession()
        quit_reply = handle_message(quitting, {"op": "quit", "auth": AUTH_TOKEN})
        expect(quit_reply.get("ok") is True, "quit ok")
        expect(quitting.exit_serve is True, "quit ends helper process")
    finally:
        EngineSession._stop_locked = orig_stop
    args = _task_create_args()
    expect("/IT" not in args, "task is not interactive")
    expect("/RL" not in args and "HIGHEST" not in args, "not interactive-highest")
    expect("/RU" in args and "SYSTEM" in args, "SYSTEM principal")
    expect("/F" in args, "replace with /F")
    expect("--engine-helper" in " ".join(args), "helper flag")
    helper_src = ROOT.joinpath("engine_helper.py").read_text(encoding="utf-8")
    install = _method(helper_src, "install_helper_elevated")
    expect("_allow_helper_task_on_battery" in install, "battery flags after create")
    expect(
        install.find("returncode") < install.find("_allow_helper_task_on_battery"),
        "flags only after successful create",
    )
    allow = _method(helper_src, "_allow_helper_task_on_battery")
    expect("DisallowStartIfOnBatteries" in allow, "allow start on battery")
    expect("StopIfGoingOnBatteries" in allow, "do not stop on battery")
    expect("$false" in allow, "both battery settings are false")
    expect("TASK_NAME" in allow, "same DarkMCascadeEngine task")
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
    expect("recover_stale_path" in ensure, "stale tun recovered before watch")
    expect(ensure.find("recover_stale_path") < ensure.find("_watch_gui"), "recover before watch")
    serve_src = _method(helper_src, "serve")
    expect("threading.Thread" in serve_src, "helper accepts ping while start runs")
    expect("stop_engine_images" in serve_src, "helper boot kills leftover sing-box")
    expect(
        serve_src.find("stop_engine_images") < serve_src.find("drop_leftover_tun"),
        "boot kills image before drop tun",
    )
    expect("drop_leftover_tun" in serve_src, "helper boot drops leftover tun")
    expect("wait_until_ready" in helper_src, "ready is the clash API check")
    expect("engine_fail_text" not in helper_src, "log text is not the ready signal")
    expect("_fresh_start" not in app_src, "no fresh-start retry")
    expect("show_retry_notice" not in app_src, "no retry popup")
    expect("def teardown_vpn_session" in helper_src, "quit teardown API")
    expect("def recover_stale_path" in helper_src, "crash recover API")
    expect('op == "recover"' in helper_src, "recover helper op")
    stop_src = _method(helper_src, "_stop_locked")
    module_next = stop_src.find("\ndef ")
    if module_next > 0:
        stop_src = stop_src[:module_next]
    expect("stop_engine_images" not in stop_src, "stop does not scan leftover images")
    expect("sup.stop()" in stop_src, "stop closes the owned job")
    expect("drop_leftover_tun" in stop_src, "stop drops tun only when cleanup runs")
    start_src = _method(helper_src, "_start_locked")
    expect("_stop_locked" in start_src, "start tears down leftover first")
    expect("_probe_path" in start_src, "probe after leftover drop")
    expect(start_src.find("_stop_locked") < start_src.find("_probe_path"), "drop before probe")
    quit_src = _method(app_src, "_request_stop_and_destroy")
    expect("join(" not in quit_src, "quit does not block the window thread")
    expect("Thread" in quit_src, "quit teardown is a worker")
    expect("_post_ui" in quit_src, "worker reports back through the ui queue")
    expect("teardown_vpn_session" in app_src, "controller uses teardown API")
    expect("stop_helper_process" in app_src, "GUI shutdown stops helper process")
    shutdown_src = _method(app_src, "_shutdown_helper_and_tunnel")
    expect("teardown_vpn_session" in shutdown_src, "shutdown drops tunnel first")
    expect("stop_helper_process" in shutdown_src, "shutdown requests helper exit")
    expect(
        shutdown_src.find("teardown_vpn_session") < shutdown_src.find("stop_helper_process"),
        "tunnel stop before helper exit",
    )
    expect(quit_src.find("_shutdown_helper_and_tunnel") >= 0, "window close uses helper stop")
    expect('op == "quit"' in helper_src, "helper quit op")
    reap = _method(helper_src, "_reap_dead_gui")
    expect("request_exit" in reap, "dead GUI exits helper process")
    req = _method(helper_src, "request_exit")
    expect("exit_serve" in req, "request_exit ends serve loop")
    expect("listen_sock" in req, "request_exit unblocks accept")
    expect("self.stop()" in req, "request_exit drops tunnel")
    expect("end_helper_task" in _method(helper_src, "stop_helper_process"), "GUI stop ends task")
    expect("_terminate_pid" in _method(helper_src, "stop_helper_process"), "leftover helper process is ended")
    expect("--stop-helper" in app_src, "CLI helper stop for uninstall")
    ui_src = ROOT.joinpath("ui.py").read_text(encoding="utf-8")
    expect("_tick_connect" in ui_src, "connect button animation")
    print("engine helper tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
