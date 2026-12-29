"""Reconnect GUI wiring. No TUN, no helper, no tunnel."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ["CASCADE_SKIP_TUN"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
if "--selftest" not in sys.argv:
    sys.argv.append("--selftest")

from PySide6.QtWidgets import QApplication

import app as appmod
import qt_ui
import store
from app import Controller
from connection import PATH_DOWN_STREAK_SEC, Phase, RetryDecision
from i18n import t
from qt_host import QtWindowHost
from qt_scheduler import QtScheduler
from qt_tray import tray_tooltip
from qt_ui import CascadeQtUI
from store import get_language

_WM_POWERBROADCAST = 0x0218
_PBT_APMRESUMEAUTOMATIC = 0x0012


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _prepare() -> None:
    store.save_settings = lambda _settings: None  # type: ignore[assignment]
    qt_ui.save_settings = store.save_settings  # type: ignore[assignment]
    appmod.save_settings = store.save_settings  # type: ignore[assignment]
    QApplication.instance() or QApplication([])


def _controller(*, tray: bool = False) -> tuple[QtWindowHost, Controller]:
    host = QtWindowHost()
    host.ui_class = CascadeQtUI
    host.scheduler_class = QtScheduler
    if tray:
        host.owns_tray = True
        host.ensure_tray = lambda _controller: None
        host.remove_tray = lambda: None
    return host, Controller(host)


def _alive(host: QtWindowHost) -> bool:
    if getattr(host, "_accept_close", False):
        return False
    try:
        host.widget.objectName()
    except RuntimeError:
        return False
    return True


def _close(host: QtWindowHost, application: Controller) -> None:
    try:
        application._destroy_tray_hwnd()
    except OSError:
        pass
    try:
        application.sched.cancel_all()
    except (RuntimeError, ValueError):
        pass
    try:
        host.destroy()
    except RuntimeError:
        pass


def _pump(ready, timeout_ms: int = 3000) -> None:
    application = QApplication.instance()
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        if application is not None:
            application.processEvents()
        if ready():
            return
        time.sleep(0.03)


def _patch_stop() -> None:
    absent = Path(os.environ.get("TEMP", ".")) / "cascade-reconnect-ui-absent.json"
    appmod.teardown_vpn_session = lambda timeout=20.0: {"ok": True}  # type: ignore[assignment]
    appmod.stop_helper_process = lambda timeout=12.0: {"ok": True}  # type: ignore[assignment]
    appmod.runtime_config_path = lambda: absent  # type: ignore[assignment]


def _silence_modals(application: Controller, seen: list[str]) -> None:
    application.ui.error = lambda text: seen.append("error")  # type: ignore[method-assign]
    application.ui.info = lambda text: seen.append("info")  # type: ignore[method-assign]
    application.ui.ask_yes = lambda text: seen.append("yes") or False  # type: ignore[method-assign]


def _assert_strings() -> None:
    expect(t("reconnect_wait", "ru") == "Переподключение через N с…", "russian wait string")
    expect(t("reconnect_wait", "en") == "Reconnecting in N s…", "english wait string")
    expect(t("status_processing", "ru") == "Обработка", "russian boot wait string")
    expect(t("status_processing", "en") == "Processing", "english boot wait string")


def _assert_autoconnect_and_connect() -> None:
    host, application = _controller()
    saved_skip = appmod.skip_live_tun
    try:
        application.settings["profiles"] = [{"id": "a", "name": "A", "body": "x"}]
        application.settings["active_id"] = "a"
        calls: list[str] = []
        application.link.request_autoconnect = lambda: calls.append("autoconnect") or "ignored"  # type: ignore[method-assign]
        application.link.request_connect = lambda: calls.append("connect") or "ignored"  # type: ignore[method-assign]
        appmod.skip_live_tun = lambda: False  # type: ignore[assignment]
        application.autoconnect()
        expect(calls == ["autoconnect"], "autoconnect calls request_autoconnect")
        application.connect()
        expect(calls == ["autoconnect", "connect"], "user connect calls request_connect")
    finally:
        appmod.skip_live_tun = saved_skip  # type: ignore[assignment]
        _close(host, application)


def _assert_disconnect() -> None:
    _patch_stop()
    host, application = _controller()
    try:
        calls: list[str] = []
        real = application.link.request_disconnect

        def wrapped() -> str:
            calls.append("disconnect")
            return real()

        application.link.request_disconnect = wrapped  # type: ignore[method-assign]
        application.link.phase = Phase.CONNECTED
        application.process = True
        application._busy = False
        application._drop_reason = ""
        application._after_disconnect = None
        application.disconnect()
        expect(calls == ["disconnect"], "disconnect calls request_disconnect")
    finally:
        _close(host, application)


def _assert_quit() -> None:
    _patch_stop()
    host, application = _controller()
    calls: list[str] = []
    real_quit = application.link.request_quit
    real_cancel = application.link.cancel_attempt

    def wrapped_quit() -> str:
        calls.append("quit")
        return real_quit()

    def wrapped_cancel() -> str:
        calls.append("cancel")
        return real_cancel()

    application.link.request_quit = wrapped_quit  # type: ignore[method-assign]
    application.link.cancel_attempt = wrapped_cancel  # type: ignore[method-assign]
    application._quit_from_tray()
    expect(calls == ["quit"], "quit calls request_quit and not cancel_attempt")
    _pump(lambda: not _alive(host))
    expect(not _alive(host), "quit closes the window")


def _assert_wait_is_detail() -> None:
    host, application = _controller()
    modals: list[str] = []
    seen: list[dict] = []

    class _Tray:
        def set_state(self, **kwargs: object) -> None:
            seen.append(kwargs)

    try:
        _silence_modals(application, modals)
        host._qt_tray = _Tray()
        application.link.poll_retry = lambda **_kwargs: RetryDecision("wait", "reconnect_wait", 7)  # type: ignore[method-assign]
        application._poll_tray_cmd()
        expected = t("reconnect_wait", get_language()).replace("N", "7")
        expect(application.ui.detail_var.get() == expected, "wait sets the detail line")
        expect(seen, "wait syncs the Qt tray")
        tip = tray_tooltip(
            tunnel_up=bool(seen[-1]["tunnel_up"]),
            busy=bool(seen[-1]["busy"]),
            stopping=bool(seen[-1]["stopping"]),
            server_name=str(seen[-1].get("server_name") or ""),
            language=get_language(),
        )
        expect(tip != expected, "tray tooltip is the state word, not the wait sentence")
        expect(modals == [], "wait does not open a modal")
        expect(application._busy is False, "wait does not start a connect")
    finally:
        _close(host, application)


def _assert_hidden_probe_gate() -> None:
    host, application = _controller()
    try:
        application.link.want_connected = True
        application.process = None
        application._busy = False
        application._stopping = False
        application._quitting = False
        application._in_tray = True
        expect(application._reconnect_probe_due(), "hidden reconnect still probes")
        expect(application._idle_probe_allowed(), "probe gate opens while reconnecting in the tray")
        application.link.want_connected = False
        expect(not application._idle_probe_allowed(), "hidden idle probe stays off")
    finally:
        _close(host, application)


def _assert_power_flag() -> None:
    host, application = _controller(tray=True)
    try:
        expect(application._tray_wndproc_ref is not None, "tray wndproc")
        application._tray_cmd = ""
        application._power_resume = False

        def tk_bomb(*_args, **_kwargs):
            raise AssertionError("Tk called from wndproc")

        saved_idle = host.update_idletasks
        host.after = tk_bomb  # type: ignore[attr-defined]
        host.update = tk_bomb  # type: ignore[attr-defined]
        host.update_idletasks = tk_bomb  # type: ignore[method-assign]
        result = application._tray_wndproc_ref(
            application._tray_hwnd,
            _WM_POWERBROADCAST,
            _PBT_APMRESUMEAUTOMATIC,
            0,
        )
        expect(result == 1, "resume returns without DefWindowProc")
        expect(application._power_resume is True, "resume is only a flag")
        expect(application._tray_cmd == "", "resume does not queue a tray command")
        expect(application.link._resume_grace_until is None, "wndproc does not call note_resumed")
        show = application._tray_wndproc_ref(application._tray_hwnd, application._show_msg, 0, 0)
        expect(show == 0, "show returns 0")
        expect(application._tray_cmd == "show", "show still only queues show")
        expect(application._power_resume is True, "show leaves the power flag")
        del host.update
        host.update_idletasks = saved_idle  # type: ignore[method-assign]
        application._poll_tray_cmd()
        expect(application._power_resume is False, "poll drains the power flag")
        expect(application.link._resume_grace_until is not None, "poll calls note_resumed")
    finally:
        _close(host, application)


def _prime_tunnel(application: Controller) -> None:
    application._quitting = False
    application._stopping = False
    application.process = True
    application.link.phase = Phase.DISCONNECTED
    application.link.detail_key = ""
    expect(application.link.request_connect() == "start", "health fixture connects")
    application.link.connect_succeeded(1.0)
    expect(application.link.phase is Phase.CONNECTED, "health fixture is connected")


def _assert_helper_miss_needs_two() -> None:
    host, application = _controller()
    stops: list[str] = []
    application._stop_after_loss = lambda key: stops.append(key)  # type: ignore[method-assign]
    try:
        _prime_tunnel(application)
        application._apply_status(application._run_id, False, None, "up")
        expect(stops == [], "one helper miss does not stop")
        expect(application.link.phase is Phase.CONNECTED, "one helper miss leaves the tunnel up")
        expect(application.process is True, "one helper miss keeps the process")
        application._apply_status(application._run_id, True, True, "up")
        application._apply_status(application._run_id, False, None, "up")
        expect(stops == [], "a reached status breaks the helper-miss streak")
        expect(application.link.phase is Phase.CONNECTED, "one miss after recovery stays up")
        application._apply_status(application._run_id, False, None, "up")
        expect(stops == ["health_api_lost"], "two consecutive helper misses stop")

        _prime_tunnel(application)
        stops.clear()
        for _ in range(4):
            application._apply_status(application._run_id, False, None, "up", {}, True)
        expect(stops == [], "helper misses with a live tunnel do not stop")
        application._apply_status(application._run_id, True, False, "up")
        expect(stops == ["health_engine_dead"], "engine death still stops at once")

        worker = Path(__file__).resolve().parent.joinpath("app.py").read_text(encoding="utf-8")
        start = worker.find("def _connect_worker")
        end = worker.find("def _connect_ok")
        expect(start >= 0 and end > start, "connect worker is in app.py")
        expect("_ensure_helper" in worker[start:end], "reconnect start still calls _ensure_helper")
    finally:
        _close(host, application)


def _assert_path_miss_does_not_stop() -> None:
    host, application = _controller()
    stops: list[str] = []
    application._stop_after_loss = lambda key: stops.append(key)  # type: ignore[method-assign]
    saved_clock = appmod.time.monotonic
    clock = {"now": 5000.0}
    appmod.time.monotonic = lambda: clock["now"]  # type: ignore[method-assign]
    try:
        _prime_tunnel(application)
        application._apply_status(application._run_id, True, True, "unreachable")
        expect(stops == [], "one path miss does not stop")
        expect(application.link.phase is Phase.CONNECTED, "one path miss leaves the tunnel up")
        clock["now"] += 10.0
        application._apply_status(application._run_id, True, True, "unreachable")
        clock["now"] += 10.0
        application._apply_status(application._run_id, True, True, "unreachable")
        expect(application.link.degraded is True, "three path misses show a poor link")
        expect(application._detail_key == "link_degraded", "poor link uses the degraded notice")
        clock["now"] += PATH_DOWN_STREAK_SEC
        application._apply_status(application._run_id, True, True, "unreachable")
        expect(stops == [], "a 30s path miss streak does not stop")
        expect(application.link.phase is Phase.CONNECTED, "a 30s path miss streak leaves the tunnel up")
        expect(application.process is True, "a 30s path miss streak keeps the process")
        expect(application.link.degraded is True, "a 30s path miss streak stays degraded")
        application._apply_status(application._run_id, True, False, "up")
        expect(stops == ["health_engine_dead"], "engine death still stops after a path miss")
    finally:
        appmod.time.monotonic = saved_clock  # type: ignore[method-assign]
        _close(host, application)


def _assert_api_lost_does_not_stop() -> None:
    host, application = _controller()
    stops: list[str] = []
    application._stop_after_loss = lambda key: stops.append(key)  # type: ignore[method-assign]
    lost = {"ok": True, "healthy": False, "reason": "health_api_lost", "api_ok": False}
    try:
        _prime_tunnel(application)
        application._apply_health(application._run_id, lost)
        expect(stops == [], "one health_api_lost does not stop")
        expect(application.link.phase is Phase.CONNECTED, "one health_api_lost leaves the tunnel up")
        expect(application.process is True, "one health_api_lost keeps the process")
        application._apply_health(application._run_id, lost)
        expect(stops == [], "two health_api_lost results do not stop")
        expect(application.link.phase is Phase.CONNECTED, "two health_api_lost results leave the tunnel up")
        expect(application.process is True, "two health_api_lost results keep the process")
        expect(application.link.degraded is True, "clash health miss marks a poor link")

        _prime_tunnel(application)
        stops.clear()
        application._apply_health(application._run_id, lost)
        application._apply_health(application._run_id, {"ok": True, "healthy": True})
        application._apply_health(application._run_id, lost)
        expect(stops == [], "clash health misses still do not stop after recovery")
        expect(application.link.phase is Phase.CONNECTED, "one loss after recovery stays up")

        _prime_tunnel(application)
        stops.clear()
        application._apply_health(
            application._run_id,
            {"ok": True, "healthy": False, "reason": "health_engine_dead"},
        )
        expect(stops == ["health_engine_dead"], "a dead engine stops at once")

        _prime_tunnel(application)
        stops.clear()
        application._apply_health(
            application._run_id,
            {"ok": True, "healthy": False, "reason": "health_adapter_gone"},
        )
        expect(stops == ["health_adapter_gone"], "a missing adapter stops at once")

        _prime_tunnel(application)
        stops.clear()
        disconnects: list[str] = []
        application.disconnect = lambda: disconnects.append("disconnect")  # type: ignore[method-assign]
        application._apply_health(
            application._run_id,
            {"ok": True, "healthy": True, "api_ok": False, "dns_state": "fail"},
        )
        application.link.note_dns_health("fail")
        application._sync_degraded()
        expect(stops == [], "degraded health does not stop")
        expect(disconnects == [], "degraded does not call disconnect")
        expect(application.link.phase is Phase.CONNECTED, "degraded stays connected")
        expect(application.process is True, "degraded keeps the process")
        expect(application.link.degraded is True, "dns and api pile-up is degraded")

        _prime_tunnel(application)
        stops.clear()
        application.disconnect = Controller.disconnect.__get__(application, Controller)  # type: ignore[method-assign]
        application._stop_after_loss = lambda key: stops.append(key)  # type: ignore[method-assign]
        application._apply_status(
            application._run_id,
            True,
            True,
            "up",
            {"ok": True, "running": True, "iface_gone": True},
        )
        expect(stops == ["health_iface_gone"], "iface-gone stops the session")

        starts: list[str] = []
        application._start_engine = lambda *_args, **_kwargs: starts.append("start") or {"ok": True}  # type: ignore[method-assign]
        application.process = None
        application.link.phase = Phase.DISCONNECTED
        application._restore_connected_watch(
            {"api_ok": True, "dns_state": "ok", "adapter_present": True}
        )
        expect(starts == [], "reattach does not start a second engine")
        expect(application.process is True, "reattach restores the watch")
        expect(application.link.phase is Phase.CONNECTED, "reattach is connected")
    finally:
        _close(host, application)


def _arm_reconnect_probe(application: Controller, armed: list[str]) -> None:
    application.settings["profiles"] = [{"id": "a", "name": "A", "body": "x"}]
    application.settings["active_id"] = "a"
    application._arm_connect_attempt = lambda _item: armed.append("arm")  # type: ignore[method-assign]


def _wait_stop(application: Controller) -> None:
    _pump(lambda: not application._stopping and not application._busy)
    due = application.link.retry_due_at
    expect(due is not None, "a health loss schedules a delayed reconnect")
    expect(application.link.poll_retry(now=due - 0.1, uplink=True, probe_up=True).action == "wait", "reconnect waits")
    application._apply_retry(application.link.poll_retry(now=due, uplink=True, probe_up=True))


def _assert_boot_status() -> None:
    saved_skip = appmod.skip_live_tun
    host = None
    application = None
    empty = {
        "reattach": False,
        "running": False,
        "adapter_present": False,
        "iface_gone": False,
        "api_ok": False,
        "dns_state": "unknown",
    }
    try:
        appmod.skip_live_tun = lambda: False  # type: ignore[assignment]
        host, application = _controller()
        application.sched.cancel_all()
        lang = get_language()
        expect(application._boot_pending is True, "launch leaves boot pending")
        expect(
            application.ui.home.statusLabel.text() == t("status_processing", lang),
            "boot wait shows processing",
        )
        if lang == "ru":
            expect(application.ui.home.statusLabel.text() == "Обработка", "russian boot wait")
        application.ui.draw_connect("connecting")
        expect(
            application.ui.home.statusLabel.text() == t("status_connecting", lang),
            "connecting wins over boot wait",
        )
        application.ui.draw_connect("on")
        expect(
            application.ui.home.statusLabel.text() == t("status_on", lang),
            "connected wins over boot wait",
        )
        application.ui.draw_connect("off")
        application.settings["autoconnect"] = False
        application._boot_done(empty)
        expect(application._boot_pending is False, "idle boot clears pending")
        expect(
            application.ui.home.statusLabel.text() == t("status_off", lang),
            "idle after boot shows disconnected",
        )
        application._boot_pending = True
        application.ui.refresh_status()
        application._boot_done(
            {
                "reattach": True,
                "running": True,
                "adapter_present": True,
                "iface_gone": False,
                "api_ok": True,
                "dns_state": "ok",
            }
        )
        expect(application.link.phase is Phase.CONNECTED, "reattach boot is connected")
        expect(
            application.ui.home.statusLabel.text() == t("status_on", lang),
            "reattach boot shows connected",
        )
    finally:
        appmod.skip_live_tun = saved_skip  # type: ignore[assignment]
        if host is not None and application is not None:
            _close(host, application)


def _assert_warmup_exception_finishes_boot() -> None:
    host, application = _controller()
    saved_skip = appmod.skip_live_tun
    saved_warm = appmod.warm_existing_helper
    reattached: list[str] = []
    empty = {
        "reattach": False,
        "running": False,
        "adapter_present": False,
        "iface_gone": False,
        "api_ok": False,
        "dns_state": "unknown",
    }
    try:
        application.settings["autoconnect"] = False
        application._boot_pending = True
        appmod.skip_live_tun = lambda: False  # type: ignore[assignment]

        def boom() -> bool:
            raise ValueError("bad ping")

        def snapshot() -> dict:
            reattached.append("reattach")
            return empty

        appmod.warm_existing_helper = boom  # type: ignore[assignment]
        application._reattach_snapshot = snapshot  # type: ignore[method-assign]
        application._boot_session()
        _pump(lambda: not application._boot_pending)
        expect(reattached == ["reattach"], "warmup exception still reattaches")
        expect(application._boot_pending is False, "warmup exception clears boot pending")
        expect(
            not (application._busy or application.process is not None or application._boot_pending),
            "warmup exception does not leave connect blocked",
        )
        expect(
            application.ui.home.statusLabel.text() == t("status_off", get_language()),
            "idle after boot shows disconnected",
        )
    finally:
        appmod.skip_live_tun = saved_skip  # type: ignore[assignment]
        appmod.warm_existing_helper = saved_warm  # type: ignore[assignment]
        _close(host, application)


def _assert_iface_gone_reconnects() -> None:
    """Real stop path. Do not stub _stop_after_loss. iface-gone must leave CONNECTED and reconnect."""
    _patch_stop()
    host, application = _controller()
    saved_skip = appmod.skip_live_tun
    armed: list[str] = []
    try:
        appmod.skip_live_tun = lambda: False  # type: ignore[assignment]
        _silence_modals(application, [])
        _arm_reconnect_probe(application, armed)

        _prime_tunnel(application)
        application.link.want_connected = True
        application._apply_status(application._run_id, False, None, "up")
        application._apply_status(application._run_id, False, None, "up")
        _wait_stop(application)
        expect(application.link.phase is not Phase.CONNECTED, "two helper misses leave connected")
        expect(armed == ["arm"], "two helper misses arm reconnect")

        armed.clear()
        _prime_tunnel(application)
        application.link.want_connected = True
        application._apply_status(
            application._run_id,
            True,
            True,
            "up",
            {"ok": True, "running": True, "iface_gone": True},
        )
        _wait_stop(application)
        expect(application.link.phase is not Phase.CONNECTED, "status iface-gone leaves connected")
        expect(application.process is None, "status iface-gone clears the process")
        expect(armed == ["arm"], "status iface-gone arms reconnect")

        armed.clear()
        _prime_tunnel(application)
        application.link.want_connected = True
        application._apply_health(
            application._run_id,
            {"ok": True, "healthy": False, "reason": "health_iface_gone", "iface_gone": True},
        )
        _wait_stop(application)
        expect(application.link.phase is not Phase.CONNECTED, "health iface-gone leaves connected")
        expect(armed == ["arm"], "health iface-gone arms reconnect")

        armed.clear()
        application.process = None
        application._busy = False
        application._stopping = False
        application.link.phase = Phase.DISCONNECTED
        application.link.want_connected = False
        application._boot_done(
            {
                "reattach": False,
                "running": True,
                "adapter_present": True,
                "iface_gone": True,
                "api_ok": True,
                "dns_state": "unknown",
            }
        )
        _wait_stop(application)
        expect(application.link.phase is not Phase.CONNECTED, "boot iface-gone leaves connected")
        expect(armed == ["arm"], "boot iface-gone arms reconnect")
        app_src = Path(__file__).resolve().parent.joinpath("app.py").read_text(encoding="utf-8")
        expect("_ensure_helper" in app_src, "reconnect still uses _ensure_helper")
        boot_at = app_src.find("def _boot_session(")
        expect(boot_at >= 0, "boot session is in app.py")
        boot_src = app_src[boot_at : app_src.find("def _reattach_snapshot(")]
        expect("warm_existing_helper" in boot_src, "gui start warms the helper")
        expect("_ensure_helper" not in boot_src, "gui start does not call _ensure_helper")
        expect("recover_stale_path" not in boot_src, "gui start does not recover")
    finally:
        appmod.skip_live_tun = saved_skip  # type: ignore[assignment]
        _close(host, application)


def main() -> int:
    _prepare()
    _assert_strings()
    _assert_autoconnect_and_connect()
    _assert_disconnect()
    _assert_quit()
    _assert_wait_is_detail()
    _assert_hidden_probe_gate()
    _assert_power_flag()
    _assert_helper_miss_needs_two()
    _assert_path_miss_does_not_stop()
    _assert_api_lost_does_not_stop()
    _assert_boot_status()
    _assert_warmup_exception_finishes_boot()
    _assert_iface_gone_reconnects()
    print("reconnect ui tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
