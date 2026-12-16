"""Reconnect GUI wiring. No TUN, no helper, no tunnel."""

from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path

os.environ["CASCADE_SKIP_TUN"] = "1"

import app as appmod  # noqa: E402
from app import Controller  # noqa: E402
from connection import Phase, RetryDecision  # noqa: E402
from i18n import t  # noqa: E402
from store import get_language  # noqa: E402

_WM_POWERBROADCAST = 0x0218
_PBT_APMRESUMEAUTOMATIC = 0x0012


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _close(root: tk.Tk) -> None:
    try:
        if not root.winfo_exists():
            return
        pending = root.tk.splitlist(root.tk.call("after", "info"))
        for item in pending:
            try:
                root.after_cancel(item)
            except tk.TclError:
                pass
        root.destroy()
    except tk.TclError:
        return


def _patch_stop() -> None:
    absent = Path(os.environ.get("TEMP", ".")) / "cascade-reconnect-ui-absent.json"
    appmod.teardown_vpn_session = lambda timeout=20.0: {"ok": True}  # type: ignore[assignment]
    appmod.stop_helper_process = lambda timeout=12.0: {"ok": True}  # type: ignore[assignment]
    appmod.runtime_config_path = lambda: absent  # type: ignore[assignment]


def _controller() -> tuple[tk.Tk, Controller]:
    root = tk.Tk()
    root.withdraw()
    return root, Controller(root)


def _silence_modals(application: Controller, seen: list[str]) -> None:
    application.ui.error = lambda text: seen.append("error")  # type: ignore[method-assign]
    application.ui.info = lambda text: seen.append("info")  # type: ignore[method-assign]
    application.ui.ask_yes = lambda text: seen.append("yes") or False  # type: ignore[method-assign]


def _assert_strings() -> None:
    expect(t("reconnect_wait", "ru") == "Переподключение через N с…", "russian wait string")
    expect(t("reconnect_wait", "en") == "Reconnecting in N s…", "english wait string")


def _assert_autoconnect_and_connect() -> None:
    root, application = _controller()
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
        _close(root)


def _assert_disconnect() -> None:
    _patch_stop()
    root, application = _controller()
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
        _close(root)


def _assert_quit() -> None:
    _patch_stop()
    root, application = _controller()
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

    def ready() -> bool:
        try:
            return not root.winfo_exists()
        except tk.TclError:
            return True

    state = {"left": 3000}

    def tick() -> None:
        if ready():
            root.quit()
            return
        state["left"] -= 30
        if state["left"] <= 0:
            root.quit()
            return
        root.after(30, tick)

    root.after(30, tick)
    root.mainloop()
    expect(ready(), "quit closes the window")


def _assert_wait_is_detail() -> None:
    root, application = _controller()
    modals: list[str] = []
    try:
        _silence_modals(application, modals)
        application.link.poll_retry = lambda **_kwargs: RetryDecision("wait", "reconnect_wait", 7)  # type: ignore[method-assign]
        application._poll_tray_cmd()
        expected = t("reconnect_wait", get_language()).replace("N", "7")
        expect(application.ui.detail_var.get() == expected, "wait sets the detail line")
        expect(application._tray_tip_text == expected, "wait sets the tray tooltip")
        expect(modals == [], "wait does not open a modal")
        expect(application._busy is False, "wait does not start a connect")
    finally:
        _close(root)


def _assert_hidden_probe_gate() -> None:
    root, application = _controller()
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
        _close(root)


def _assert_power_flag() -> None:
    root, application = _controller()
    saved = {
        "after": root.after,
        "update": root.update,
        "update_idletasks": root.update_idletasks,
    }
    try:
        expect(application._tray_wndproc_ref is not None, "tray wndproc")
        application._tray_cmd = ""
        application._power_resume = False

        def tk_bomb(*_args, **_kwargs):
            raise AssertionError("Tk called from wndproc")

        root.after = tk_bomb  # type: ignore[method-assign]
        root.update = tk_bomb  # type: ignore[method-assign]
        root.update_idletasks = tk_bomb  # type: ignore[method-assign]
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
        root.after = saved["after"]  # type: ignore[method-assign]
        root.update = saved["update"]  # type: ignore[method-assign]
        root.update_idletasks = saved["update_idletasks"]  # type: ignore[method-assign]
        application._poll_tray_cmd()
        expect(application._power_resume is False, "poll drains the power flag")
        expect(application.link._resume_grace_until is not None, "poll calls note_resumed")
    finally:
        root.after = saved["after"]  # type: ignore[method-assign]
        root.update = saved["update"]  # type: ignore[method-assign]
        root.update_idletasks = saved["update_idletasks"]  # type: ignore[method-assign]
        try:
            application._remove_tray()
            application._destroy_tray_hwnd()
        except tk.TclError:
            pass
        _close(root)


def _prime_tunnel(application: Controller) -> None:
    application._quitting = False
    application._stopping = False
    application.process = True
    application._api_lost_streak = 0
    application.link.phase = Phase.DISCONNECTED
    application.link.detail_key = ""
    expect(application.link.request_connect() == "start", "health fixture connects")
    application.link.connect_succeeded(1.0)
    expect(application.link.phase is Phase.CONNECTED, "health fixture is connected")


def _assert_api_lost_needs_two() -> None:
    root, application = _controller()
    stops: list[str] = []
    application._stop_after_loss = lambda key: stops.append(key)  # type: ignore[method-assign]
    lost = {"ok": True, "healthy": False, "reason": "health_api_lost"}
    try:
        _prime_tunnel(application)
        application._apply_health(application._run_id, lost)
        expect(stops == [], "one health_api_lost does not stop")
        expect(application.link.phase is Phase.CONNECTED, "one health_api_lost leaves the tunnel up")
        expect(application.process is True, "one health_api_lost keeps the process")
        application._apply_health(application._run_id, lost)
        expect(stops == ["health_api_lost"], "two health_api_lost results stop")

        _prime_tunnel(application)
        stops.clear()
        application._apply_health(application._run_id, lost)
        application._apply_health(application._run_id, {"ok": True, "healthy": True})
        application._apply_health(application._run_id, lost)
        expect(stops == [], "a healthy result breaks the api-lost streak")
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
    finally:
        _close(root)


def main() -> int:
    _assert_strings()
    _assert_autoconnect_and_connect()
    _assert_disconnect()
    _assert_quit()
    _assert_wait_is_detail()
    _assert_hidden_probe_gate()
    _assert_power_flag()
    _assert_api_lost_needs_two()
    print("reconnect ui tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
