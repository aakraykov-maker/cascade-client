"""Personal Windows client for this cascade. Looks like Amnezia; speaks plain VLESS."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes

import store
import version
from client_log import gui_logger, log_degraded, log_drop_reason
from connection import (
    DEGRADED_KEY,
    HEALTH_INTERVAL_SEC,
    IFACE_GONE_REASON,
    PROBE_INTERVAL_SEC,
    STATS_HIDDEN_INTERVAL_SEC,
    STATS_INTERVAL_SEC,
    STATUS_INTERVAL_SEC,
    ConnectionMachine,
    Phase,
    should_probe_idle,
)
from engine import (
    ProfileError,
    VlessProfile,
    _uplink_ipv4,
    ensure_engine,
    is_hysteria2,
    parse_profile_text,
    probe_server_kind,
    bypass_start_entries,
    strip_terminal_color,
    tun_adapter_present,
)
from bypass_rules import split_entries
from engine_helper import (
    helper_call,
    helper_is_current,
    recover_stale_path,
    request_install_helper,
    retire_other_helper,
    stop_helper_process,
    subscribe_helper,
    task_definition_current,
    teardown_vpn_session,
    try_run_existing_task,
    wait_for_helper,
    warm_existing_helper,
)
from gui_instance import TRAY_CLASS, register_show_message
from i18n import t
from store import (
    active_profile,
    add_bypass_cidr as store_add_bypass_cidr,
    add_bypass_domain as store_add_bypass_domain,
    add_bypass_exe,
    add_profile,
    apply_autostart,
    autostart_approved_first_byte,
    autostart_is_registered,
    autostart_run_command,
    get_language,
    launch_command,
    set_autostart_run_command,
    load_settings,
    remove_bypass_cidr as store_remove_bypass_cidr,
    remove_bypass_domain as store_remove_bypass_domain,
    remove_bypass_exe,
    remove_profile,
    runtime_config_path,
    save_settings,
)

_WM_POWERBROADCAST = 0x0218
_PBT_APMRESUMECRITICAL = 0x0006
_PBT_APMRESUMESUSPEND = 0x0007
_PBT_APMRESUMEAUTOMATIC = 0x0012
_RESUME_WPARAMS = {
    _PBT_APMRESUMECRITICAL,
    _PBT_APMRESUMESUSPEND,
    _PBT_APMRESUMEAUTOMATIC,
}
_HEALTH_LOSS = frozenset({
    "health_engine_dead",
    "health_api_lost",
    "health_adapter_gone",
    "health_iface_gone",
})
_ERROR_CLASS_ALREADY_EXISTS = 1410
_WS_POPUP = 0x80000000
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(
    _LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)
CONNECT_CANCEL_LOCK_SEC = 10.0
CONNECT_HOLD_SHOW_SEC = 1.0
CONNECT_HOLD_FILL_SEC = 2.0
CONNECT_HOLD_TOTAL_SEC = CONNECT_HOLD_SHOW_SEC + CONNECT_HOLD_FILL_SEC


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HCURSOR),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class ConnectCancelled(Exception):
    pass


def skip_live_tun() -> bool:
    return os.environ.get("CASCADE_SKIP_TUN", "").strip() in {"1", "true", "yes"}


def enable_taskbar_icon() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Cascade.Client")
    except OSError:
        pass


class Controller:
    def __init__(self, root: object) -> None:
        self.root = root
        gui_logger().info("client start %s", version.APP_VERSION)
        self.settings = load_settings()
        ui_cls = getattr(root, "ui_class", None)
        sched_cls = getattr(root, "scheduler_class", None)
        apply_icon = getattr(root, "apply_icon", None)
        bind_close = getattr(root, "bind_close", None)
        if ui_cls is None or sched_cls is None or not hasattr(root, "owns_tray"):
            raise RuntimeError("Qt host is missing ui_class, scheduler_class, or owns_tray")
        if not callable(apply_icon):
            raise RuntimeError("apply_icon is required")
        if not callable(bind_close):
            raise RuntimeError("bind_close is required")
        self._boot_pending = not skip_live_tun()
        self.ui = ui_cls(root, self)
        apply_icon()
        if store.LOAD_WARNING:
            self.ui.info(store.LOAD_WARNING)
        self.process = None
        self._busy = False
        self._stopping = False
        self._run_id = 0
        self._after_disconnect = None
        self.link = ConnectionMachine()
        self._drop_reason = ""
        self._detail_key = ""
        self._detail_kind = ""
        self._recovery_key = ""
        self._watch_host = ""
        self._watch_port = 0
        self._watch_protocol = ""
        self._destroy_posted = False
        self.ui.autostart_var.set(bool(self.settings.get("autostart", True)))
        self.ui.autoconnect_var.set(bool(self.settings.get("autoconnect", True)))
        self.ui.lan_direct_var.set(bool(self.settings.get("lan_direct", False)))
        if bool(self.settings.get("autostart", True)):
            approved = autostart_approved_first_byte()
            if approved is None:
                apply_autostart(True)
            elif approved == 0x02:
                wanted = launch_command()
                if autostart_run_command() != wanted:
                    set_autostart_run_command(wanted)
        elif autostart_is_registered():
            apply_autostart(False)
        self.refresh_list()
        self.refresh_bypass()
        self._probe_token = 0
        self._tray_hwnd = 0
        self._tray_wndproc_ref = None
        self._tray_wndclass = None
        self._in_tray = False
        self._taskbar_min = False
        self._tray_cmd = ""
        self._power_resume = False
        self._uplink_value = None
        self._uplink_known = False
        self._uplink_up = False
        self._uplink_sampled_at = 0.0
        self._probe_up = False
        self._stats_hiccups = 0
        self._stats_polled_at = 0.0
        self._watch_busy: set[str] = set()
        self._helper_event: tuple[float, dict] = (0.0, {})
        self._reconnect_delay_sec = None
        self._show_msg = 0
        self._tray_poll_armed = False
        self._connect_lock_until = 0.0
        self._quitting = False
        self._hold_t0 = 0.0
        self._hold_show_job = None
        self._hold_tick_job = None
        self._hold_abort_job = None
        self._hold_fired = False
        bind_close(self.hide_to_tray)
        host_event = type("_HostEvent", (), {"widget": root})()
        bind_unmap = getattr(root, "bind_unmap", None)
        if bind_unmap:
            bind_unmap(lambda event=host_event: self._on_root_unmap(event))
        bind_map = getattr(root, "bind_map", None)
        if bind_map:
            bind_map(lambda event=host_event: self._on_root_map(event))
        self.sched = sched_cls(root)
        self._ensure_always_tray()
        self.sched.after(int(PROBE_INTERVAL_SEC * 1000), self._tick_probe)
        skip_autoconnect = "--after-update" in sys.argv
        if self._boot_pending:
            self.sched.after(200, self._boot_session)
        elif (
            self.settings.get("autoconnect")
            and active_profile(self.settings)
            and not skip_autoconnect
        ):
            self.sched.after(400, self.autoconnect)

    def refresh_list(self) -> None:
        self.ui.render_profiles(self.settings.get("profiles") or [], self.settings.get("active_id") or "")

    def refresh_bypass(self) -> None:
        paths: list[str] = []
        for item in self.settings.get("bypass_exes") or []:
            if isinstance(item, dict):
                path = str(item.get("path") or "").strip()
            else:
                path = str(item or "").strip()
            if path:
                paths.append(path)
        self.ui.render_bypass(paths)
        self.refresh_bypass_domains()
        self.refresh_bypass_cidrs()

    def refresh_bypass_domains(self) -> None:
        raw = self.settings.get("bypass_domains") or []
        items = [str(item) for item in raw if str(item).strip()]
        self.ui.render_bypass_domains(items)

    def refresh_bypass_cidrs(self) -> None:
        raw = self.settings.get("bypass_cidrs") or []
        items = [str(item) for item in raw if str(item).strip()]
        self.ui.render_bypass_cidrs(items)

    def _post_ui(self, callback) -> None:
        self.sched.post(callback)

    def _window_visible(self) -> bool:
        if self._in_tray or self._quitting or self._taskbar_min:
            return False
        try:
            state = str(self.root.state())
        except (ValueError, RuntimeError):
            return False
        if state in {"iconic", "withdrawn", "icon"}:
            return False
        try:
            return bool(self.root.winfo_viewable())
        except (ValueError, RuntimeError):
            return False

    def _schedule_probe(self) -> None:
        try:
            self.sched.after(int(PROBE_INTERVAL_SEC * 1000), self._tick_probe)
        except (ValueError, RuntimeError):
            return

    def _reconnect_probe_due(self) -> bool:
        return (
            bool(self.link.want_connected)
            and not self._tunnel_up()
            and not self._busy
            and not self._stopping
            and not self._quitting
        )

    def _idle_probe_allowed(self) -> bool:
        if self._reconnect_probe_due():
            return True
        return should_probe_idle(
            window_visible=self._window_visible(),
            busy=bool(self._busy),
            tunnel_up=self.process is not None,
        )

    def _tick_probe(self) -> None:
        self._probe_token += 1
        token = self._probe_token
        if not self._idle_probe_allowed():
            self._schedule_probe()
            return
        item = active_profile(self.settings)
        if item is None:
            self.ui.set_reach_lamp(False, connecting=False)
            self._schedule_probe()
            return
        try:
            profile = parse_profile_text(str(item.get("body") or ""))
        except Exception:
            self.ui.set_reach_lamp(False, connecting=False)
            self._schedule_probe()
            return
        host, port = profile.host, profile.port
        protocol = profile.protocol

        def work() -> None:
            kind = probe_server_kind(host, port, protocol=protocol)
            self._post_ui(lambda: self._probe_done(token, kind))

        threading.Thread(target=work, daemon=True).start()
        self._schedule_probe()

    def _probe_done(self, token: int, kind: str) -> None:
        if token != self._probe_token:
            return
        if not self._idle_probe_allowed():
            return
        self._probe_up = kind == "up"
        self.ui.set_reach_lamp(kind == "up", connecting=False)
        action = self.link.note_probe(kind, now=time.monotonic())
        if action == "error":
            self._show_detail("path_down", "error")
            return
        if action == "recovered":
            self._show_detail("path_recovered", "ok")
            return
        if kind == "up" and self._detail_key == "path_down":
            self._show_detail("path_recovered", "ok")

    def on_autostart(self) -> None:
        enabled = bool(self.ui.autostart_var.get())
        self.settings["autostart"] = enabled
        save_settings(self.settings)
        apply_autostart(enabled)

    def on_autoconnect(self) -> None:
        self.settings["autoconnect"] = bool(self.ui.autoconnect_var.get())
        save_settings(self.settings)

    def on_lan_direct(self) -> None:
        self.settings["lan_direct"] = bool(self.ui.lan_direct_var.get())
        save_settings(self.settings)
        self._reapply_if_connected()

    def select_profile(self, pid: str) -> None:
        pid = str(pid or "")
        if not pid:
            return
        previous = str(self.settings.get("active_id") or "")
        self.settings["active_id"] = pid
        save_settings(self.settings)
        self.refresh_list()
        if previous == pid:
            return
        if self.process is None or self._busy or self._stopping:
            return
        if self.link.phase is not Phase.CONNECTED:
            self.link.phase = Phase.CONNECTED
        self._after_disconnect = self.connect
        self.ui.draw_connect("switching")
        self.disconnect()

    def delete_profile(self, pid: str) -> None:
        pid = str(pid or "")
        if not pid:
            return
        if not any(str(item.get("id") or "") == pid for item in (self.settings.get("profiles") or [])):
            return
        if self._busy:
            self.ui.info(t("delete_wait", get_language()))
            return
        if self.process is not None and str(self.settings.get("active_id") or "") == pid:
            self._after_disconnect = lambda: self._delete_profile_now(pid)
            self.disconnect()
            return
        self._delete_profile_now(pid)

    def _delete_profile_now(self, pid: str) -> None:
        remove_profile(self.settings, pid)
        self.settings = load_settings()
        self.refresh_list()

    def import_link(self) -> None:
        raw = self.ui.ask_link()
        if not raw:
            return
        self.import_raw_link(raw)

    def import_raw_link(self, raw: str) -> None:
        """Same parse and add path as the Add dialog. The link is not shown."""
        text = str(raw or "").strip()
        if not text:
            return
        try:
            profile = parse_profile_text(text)
        except ProfileError as exc:
            self.ui.error(str(exc))
            return
        add_profile(self.settings, profile.remark, text)
        self.settings = load_settings()
        self.refresh_list()

    def add_bypass(self) -> None:
        path = self.ui.ask_exe()
        if not path:
            return
        try:
            add_bypass_exe(self.settings, path)
        except ValueError as exc:
            self.ui.error(str(exc))
            return
        self.refresh_bypass()
        self._reapply_if_connected()

    def remove_bypass(self) -> None:
        path = self.ui.selected_bypass()
        if not path:
            self.ui.info(t("pick_program", get_language()))
            return
        remove_bypass_exe(self.settings, path)
        self.refresh_bypass()
        self._reapply_if_connected()

    def add_bypass_batch(self, kind: str, text: str) -> bool:
        if kind == "sites":
            add_one = store_add_bypass_domain
            key = "bypass_domains"
            refresh = self.refresh_bypass_domains
        elif kind == "ips":
            add_one = store_add_bypass_cidr
            key = "bypass_cidrs"
            refresh = self.refresh_bypass_cidrs
        else:
            return False
        before = list(self.settings.get(key) or [])
        rejected = False
        for piece in split_entries(text):
            reason = add_one(self.settings, piece)
            if reason:
                rejected = True
        after = list(self.settings.get(key) or [])
        stored = after != before
        if stored:
            refresh()
        if rejected:
            self.ui.error(t("bypass_not_added", get_language()))
        if stored:
            self._reapply_if_connected()
        return not rejected

    def remove_bypass_domain(self) -> None:
        raw = self.ui.selected_bypass_domain()
        if not str(raw).strip():
            self.ui.info(t("pick_bypass_row", get_language()))
            return
        store_remove_bypass_domain(self.settings, raw)
        self.refresh_bypass_domains()
        self._reapply_if_connected()

    def remove_bypass_cidr(self) -> None:
        raw = self.ui.selected_bypass_cidr()
        if not str(raw).strip():
            self.ui.info(t("pick_bypass_row", get_language()))
            return
        store_remove_bypass_cidr(self.settings, raw)
        self.refresh_bypass_cidrs()
        self._reapply_if_connected()

    def _reapply_if_connected(self) -> None:
        if self.process is None or self._busy:
            return
        self._after_disconnect = self.connect
        self.disconnect()

    def connect_lock_active(self) -> bool:
        return self._busy and self.process is None and time.monotonic() < self._connect_lock_until

    def _show_stop_busy(self) -> None:
        self.ui.show_stop_in_progress(clicked=True)

    def on_connect_click(self) -> None:
        if self._stopping:
            self._show_stop_busy()
            return
        if self._busy and self.process is None:
            if self.connect_lock_active():
                return
            self.cancel_connect()
            return
        self.toggle_connection()

    def _cancel_hold_jobs(self) -> None:
        for attr in ("_hold_show_job", "_hold_tick_job", "_hold_abort_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.sched.after_cancel(job)
                except (ValueError, RuntimeError):
                    pass
            setattr(self, attr, None)

    def on_connect_press(self, _event=None) -> None:
        self._cancel_hold_jobs()
        self._hold_fired = False
        self._hold_t0 = time.monotonic()
        try:
            self._hold_show_job = self.sched.after(
                int(CONNECT_HOLD_SHOW_SEC * 1000), self._hold_show_ring
            )
            self._hold_abort_job = self.sched.after(
                int(CONNECT_HOLD_TOTAL_SEC * 1000), self._hold_force_abort
            )
            self._hold_tick_job = self.sched.after(40, self._hold_tick_ring)
        except (ValueError, RuntimeError):
            return

    def _hold_fill(self) -> float:
        elapsed = time.monotonic() - self._hold_t0
        if elapsed < CONNECT_HOLD_SHOW_SEC:
            return 0.0
        return min(1.0, (elapsed - CONNECT_HOLD_SHOW_SEC) / CONNECT_HOLD_FILL_SEC)

    def _hold_show_ring(self) -> None:
        self._hold_show_job = None
        self.ui.show_connect_hold_ring(self._hold_fill())

    def _hold_tick_ring(self) -> None:
        if self._hold_fired:
            return
        if time.monotonic() - self._hold_t0 >= CONNECT_HOLD_SHOW_SEC:
            self.ui.show_connect_hold_ring(self._hold_fill())
        try:
            self._hold_tick_job = self.sched.after(40, self._hold_tick_ring)
        except (ValueError, RuntimeError):
            self._hold_tick_job = None

    def _hold_force_abort(self) -> None:
        self._hold_abort_job = None
        self._hold_fired = True
        self._cancel_hold_jobs()
        self.ui.hide_connect_hold_ring()
        self.cancel_connect()

    def on_connect_release(self, _event=None) -> None:
        fired = self._hold_fired
        self._cancel_hold_jobs()
        self.ui.hide_connect_hold_ring()
        if fired:
            return
        self.on_connect_click()

    def toggle_connection(self) -> None:
        if self._stopping:
            self._show_stop_busy()
            return
        if self._busy:
            return
        if self.process is not None:
            self.disconnect()
            return
        self.connect()

    def cancel_connect(self) -> None:
        if self._stopping:
            self._show_stop_busy()
            return
        if not self._busy or self.process is not None:
            return
        self._after_disconnect = None
        self.link.cancel_attempt()
        self._run_id += 1
        run_id = self._run_id
        self._connect_lock_until = 0.0
        self._stopping = True
        self.ui.draw_connect("stopping")
        threading.Thread(target=self._cancel_connect_worker, args=(run_id,), daemon=True).start()

    def _cancel_connect_worker(self, run_id: int) -> None:
        self._stop_engine()
        self._post_ui(lambda rid=run_id: self._connect_failed(None, rid))

    def _ask_on_main(self, fn):
        box: list = []
        done = threading.Event()

        def run() -> None:
            try:
                box.append(fn())
            finally:
                done.set()

        self._post_ui(run)
        done.wait()
        return box[0] if box else None

    def _after_modal(self, fn):
        """Run fn on a later UI turn, after the Yes dialog has released its grab."""
        box: list = []
        done = threading.Event()

        def run() -> None:
            try:
                box.append(fn())
            finally:
                done.set()

        def later() -> None:
            self.sched.after_idle(run)

        self._post_ui(later)
        done.wait()
        return box[0] if box else None

    def _watch_gui(self) -> None:
        helper_call({"op": "watch", "pid": os.getpid()}, timeout=3.0, retry=False)

    def _ensure_helper(self) -> None:
        if helper_is_current() or retire_other_helper():
            recover_stale_path()
            self._watch_gui()
            return
        if task_definition_current() and try_run_existing_task():
            recover_stale_path()
            self._watch_gui()
            return
        if task_definition_current():
            raise RuntimeError(t("tun_helper_failed", get_language()))
        accepted = self._ask_on_main(lambda: self.ui.ask_yes(t("tun_admin", get_language())))
        if not accepted:
            raise ConnectCancelled()
        launched = self._after_modal(
            lambda: request_install_helper(int(self.root.winfo_id()))
        )
        if not launched or not wait_for_helper():
            raise RuntimeError(t("tun_helper_failed", get_language()))
        recover_stale_path()
        self._watch_gui()

    def _lamp_busy(self) -> None:
        self.ui.set_reach_lamp(False, connecting=True)

    def connect(self) -> None:
        self._request_and_start(automatic=False)

    def autoconnect(self) -> None:
        if self.process is not None or self.link.phase is Phase.CONNECTED:
            return
        self._request_and_start(automatic=True)

    def _boot_session(self) -> None:
        if self._quitting or skip_live_tun():
            self._boot_pending = False
            self.ui.refresh_status()
            return

        def work() -> None:
            try:
                warm_existing_helper()
            except Exception:
                # битый ping не должен оставить boot_pending
                pass
            snapshot = self._reattach_snapshot()
            self._post_ui(lambda: self._boot_done(snapshot))

        threading.Thread(target=work, daemon=True).start()

    def _reattach_snapshot(self) -> dict:
        """Ask the helper whether the engine and TUN survived a GUI restart."""
        empty = {
            "reattach": False,
            "running": False,
            "adapter_present": False,
            "iface_gone": False,
            "api_ok": False,
            "dns_state": "unknown",
        }
        try:
            if not helper_is_current():
                return empty
            self._watch_gui()
            status = helper_call({"op": "status"}, timeout=2.5, retry=False)
            health = helper_call({"op": "health"}, timeout=3.0, retry=False)
        except Exception:
            return empty
        running = bool(status.get("ok") and status.get("running"))
        adapter = bool(health.get("adapter_present") or status.get("adapter_present"))
        iface_gone = bool(health.get("iface_gone") or status.get("iface_gone"))
        api_ok = bool(health.get("api_ok") if "api_ok" in health else status.get("api_ok"))
        dns_state = str(health.get("dns_state") or status.get("dns_state") or "unknown")
        return {
            "reattach": running and adapter and not iface_gone,
            "running": running,
            "adapter_present": adapter,
            "iface_gone": iface_gone,
            "api_ok": api_ok,
            "dns_state": dns_state,
        }

    def _boot_done(self, snapshot: dict) -> None:
        self._boot_pending = False
        if self._quitting:
            return
        if snapshot.get("reattach"):
            self._restore_connected_watch(snapshot)
            self.ui.refresh_status()
            return
        if snapshot.get("running") and (
            snapshot.get("iface_gone") or not snapshot.get("adapter_present")
        ):
            self.link.want_connected = True
            self.link.restore_connected(time.monotonic())
            self.process = True
            if snapshot.get("iface_gone"):
                self.link.note_iface_gone()
                self._stop_after_loss(self.link.detail_key or IFACE_GONE_REASON)
            else:
                self.link.health_check(
                    engine_alive=True, api_ok=True, adapter_present=False
                )
                self._stop_after_loss(self.link.detail_key or "health_adapter_gone")
            self.ui.refresh_status()
            return
        skip_autoconnect = "--after-update" in sys.argv
        if (
            self.settings.get("autoconnect")
            and active_profile(self.settings)
            and not skip_autoconnect
        ):
            self.autoconnect()
        self.ui.refresh_status()

    def _restore_connected_watch(self, snapshot: dict) -> None:
        """Restore Connected watch. Does not start a second engine."""
        if self.process is not None or self._busy or self._stopping:
            return
        item = active_profile(self.settings)
        host = ""
        port = 0
        if item is not None:
            try:
                profile = parse_profile_text(str(item.get("body") or ""))
                host, port = profile.host, int(profile.port)
                protocol = profile.protocol
            except Exception:
                host, port = "", 0
                protocol = ""
        else:
            protocol = ""
        self.link.restore_connected(time.monotonic())
        self.process = True
        self._busy = False
        self._stopping = False
        self._watch_host = host
        self._watch_port = port
        self._watch_protocol = protocol
        self._stats_hiccups = 0
        self._drop_reason = ""
        gui_logger().info("gui_reattach")
        self.ui.draw_connect("on")
        self.ui.set_reach_lamp(True, connecting=False)
        self._show_current_stats()
        self._arm_watch(self._run_id)
        self.link.note_local_health(
            api_ok=bool(snapshot.get("api_ok")),
            dns_state=str(snapshot.get("dns_state") or "unknown"),
        )
        self._sync_degraded()

    def _request_and_start(self, *, automatic: bool) -> None:
        if self._stopping:
            self._show_stop_busy()
            return
        if self._busy or self.process is not None or self._boot_pending:
            return
        item = active_profile(self.settings)
        if item is None:
            if not automatic:
                self.ui.info(t("add_config_first", get_language()))
            return
        if skip_live_tun():
            return
        if automatic:
            outcome = self.link.request_autoconnect()
        else:
            outcome = self.link.request_connect()
        if outcome != "start":
            return
        self._arm_connect_attempt(item)

    def _arm_connect_attempt(self, item: dict | None) -> None:
        if item is None or self._stopping or self._busy or self.process is not None:
            return
        if skip_live_tun():
            return
        self._busy = True
        self._run_id += 1
        run_id = self._run_id
        gui_logger().info("connect_start")
        self._connect_lock_until = time.monotonic() + CONNECT_CANCEL_LOCK_SEC
        self.ui.draw_connect("connecting")
        self._show_detail("", "")
        self._show_idle_stats()
        self._lamp_busy()
        bypass = list(self.settings.get("bypass_exes") or [])
        lan_direct = bool(self.settings.get("lan_direct", False))
        raw_domains = self.settings.get("bypass_domains", [])
        raw_cidrs = self.settings.get("bypass_cidrs", [])
        bypass_domains = list(raw_domains) if isinstance(raw_domains, list) else raw_domains
        bypass_cidrs = list(raw_cidrs) if isinstance(raw_cidrs, list) else raw_cidrs
        threading.Thread(
            target=self._connect_worker,
            args=(item, bypass, lan_direct, bypass_domains, bypass_cidrs, run_id),
            daemon=True,
        ).start()

    def _reply_state(self, reply: dict) -> str:
        if reply.get("ok"):
            return "ready"
        state = str(reply.get("state") or "")
        if state in {"starting", "dead", "unreachable"}:
            return state
        return "dead"

    def _start_engine(
        self,
        profile: VlessProfile,
        bypass_names: list[str],
        lan_direct: bool,
        bypass_domains: object,
        bypass_cidrs: object,
    ) -> dict:
        body: dict = {
            "op": "start",
            "host": profile.host,
            "port": int(profile.port),
            "bypass": list(bypass_names),
            "lan_direct": bool(lan_direct),
            "bypass_domains": bypass_domains,
            "bypass_cidrs": bypass_cidrs,
        }
        if is_hysteria2(profile):
            body["protocol"] = "hysteria2"
            body["password"] = profile.password
            body["sni"] = profile.sni
            body["insecure"] = bool(profile.insecure)
            if profile.spki_pin:
                body["spkiPin"] = profile.spki_pin
            if profile.obfs:
                body["obfs"] = profile.obfs
                body["obfs_password"] = profile.obfs_password
        else:
            body["uuid"] = profile.uuid
        return helper_call(body, timeout=40.0)

    def _stop_engine(self) -> None:
        teardown_vpn_session(timeout=20.0)

    def _failure_text(self, reply: dict) -> str:
        reason = str(reply.get("reason") or "")
        key = {
            "process_exited": "ready_process_exited",
            "version_failed": "ready_version_failed",
            "tun_absent": "ready_tun_absent",
            "deadline": "ready_deadline",
            "unreachable": "ready_unreachable",
            "bad_fields": "helper_bad_fields",
            "path_rejected": "helper_path_rejected",
            "acl": "helper_acl",
        }.get(reason)
        if reply.get("error") == "denied":
            return t("helper_denied", get_language())
        if key is None:
            return strip_terminal_color(str(reply.get("error") or "helper start failed"))[:400]
        text = t(key, get_language())
        detail = strip_terminal_color(str(reply.get("detail") or "").strip())
        if detail and reason == "process_exited":
            return f"{text} {detail}"[:400]
        return text

    def _connect_start(
        self,
        profile: VlessProfile,
        bypass_names: list[str],
        lan_direct: bool,
        bypass_domains: object,
        bypass_cidrs: object,
        run_id: int,
    ) -> dict:
        reply = self._start_engine(
            profile, bypass_names, lan_direct, bypass_domains, bypass_cidrs
        )
        if run_id != self._run_id:
            return {"ok": False, "error": "cancelled"}
        if self._reply_state(reply) == "ready":
            self._watch_gui()
            return reply
        self._stop_engine()
        return reply

    def _connect_worker(
        self,
        item: dict,
        bypass: list[str],
        lan_direct: bool,
        bypass_domains: object,
        bypass_cidrs: object,
        run_id: int,
    ) -> None:
        engine_err: list[BaseException] = []

        def pull_engine() -> None:
            try:
                ensure_engine()
            except Exception as exc:
                engine_err.append(exc)

        engine_thread = threading.Thread(target=pull_engine, daemon=True)
        engine_thread.start()
        try:
            self._ensure_helper()
            engine_thread.join()
            if engine_err:
                raise engine_err[0]
            if run_id != self._run_id:
                self._stop_engine()
                return
            profile = parse_profile_text(str(item.get("body") or ""))
            names = bypass_start_entries(bypass)
            reply = self._connect_start(
                profile, names, lan_direct, bypass_domains, bypass_cidrs, run_id
            )
            if run_id != self._run_id:
                self._stop_engine()
                return
            if self._reply_state(reply) != "ready":
                raise RuntimeError(self._failure_text(reply))
        except ConnectCancelled:
            engine_thread.join()
            self._stop_engine()
            self._post_ui(lambda rid=run_id: self._connect_failed(None, rid))
            return
        except Exception as exc:
            engine_thread.join()
            self._stop_engine()
            self._post_ui(lambda e=exc, rid=run_id: self._connect_failed(e, rid))
            return
        if run_id != self._run_id:
            self._stop_engine()
            return
        host, port = profile.host, int(profile.port)
        protocol = profile.protocol
        self._post_ui(
            lambda rid=run_id, h=host, p=port, pr=protocol: self._connect_ok(rid, h, p, pr)
        )

    def _connect_ok(self, run_id: int, host: str = "", port: int = 0, protocol: str = "") -> None:
        if run_id != self._run_id:
            return
        self.link.connect_succeeded(time.monotonic())
        self.process = True
        self._busy = False
        self._stopping = False
        self._connect_lock_until = 0.0
        self._watch_host = host
        self._watch_port = int(port)
        self._watch_protocol = protocol
        if str(protocol) == "hysteria2":
            gui_logger().info(
                "connect_ready host=%s port=%s protocol=hysteria2", host, int(port)
            )
        else:
            gui_logger().info("connect_ready host=%s port=%s", host, int(port))
        self._stats_hiccups = 0
        self._drop_reason = ""
        self._show_detail("", "")
        self.ui.draw_connect("on")
        self.ui.set_reach_lamp(True, connecting=False)
        self._show_current_stats()
        self._arm_watch(run_id)

    def _connect_failed(self, exc: Exception | None, run_id: int) -> None:
        if run_id != self._run_id:
            return
        automatic = self.link.phase is Phase.CONNECTING and bool(self.link._attempt_automatic)
        if self.link.phase is Phase.CONNECTING:
            if exc is None:
                self.link.cancel_attempt()
                self.link.stop_finished()
            else:
                self.link.connect_failed("connect_failed", now=time.monotonic())
        elif self.link.phase is Phase.DISCONNECTING:
            self.link.pending = None
            self.link.stop_finished()
        self._busy = False
        self._stopping = False
        self.process = None
        self._connect_lock_until = 0.0
        self.link.clear_stats()
        if exc is None:
            gui_logger().info("connect_fail cancelled")
        else:
            gui_logger().warning("connect_fail %s", str(exc)[:400])
        self.ui.draw_connect("off")
        self.ui.set_reach_lamp(False, connecting=False)
        self._show_idle_stats()
        if exc is not None and not automatic:
            self.ui.error(str(exc)[:400])

    def disconnect(self) -> None:
        if self.link.phase is Phase.CONNECTED and not self._drop_reason:
            if self._after_disconnect is not None:
                self.link.begin_server_switch()
            else:
                self.link.request_disconnect()
        gui_logger().info("disconnect")
        self._run_id += 1
        run_id = self._run_id
        self.process = None
        self._busy = True
        self._stopping = True
        self._connect_lock_until = 0.0
        if self._after_disconnect is None and not self._drop_reason:
            self.ui.draw_connect("stopping")
        elif self._drop_reason and self.ui._connect_state not in {"stopping", "switching"}:
            self.ui.draw_connect("stopping")
        threading.Thread(target=self._disconnect_worker, args=(run_id,), daemon=True).start()

    def _disconnect_worker(self, run_id: int) -> None:
        reply = teardown_vpn_session(timeout=20.0)
        if not reply.get("ok") and tun_adapter_present():
            gui_logger().warning("stop_failed %s", str(reply.get("error") or "")[:200])
            reply = helper_call({"op": "stop"}, timeout=10.0, retry=True)
            if not reply.get("ok") and tun_adapter_present():
                gui_logger().warning("stop_forced")
                stop_helper_process(timeout=5.0)
        cfg = runtime_config_path()
        if cfg.is_file():
            try:
                cfg.unlink()
            except OSError:
                pass
        self._post_ui(lambda rid=run_id: self._disconnect_done(rid))

    def _disconnect_done(self, run_id: int) -> None:
        if run_id != self._run_id:
            return
        follow = self._after_disconnect
        self._after_disconnect = None
        reason = self._drop_reason
        self._drop_reason = ""
        if self.link.phase is Phase.DISCONNECTING:
            self.link.pending = None
            self.link.stop_finished()
        self.process = None
        self._busy = False
        self._stopping = False
        self._connect_lock_until = 0.0
        self.link.clear_stats()
        if follow is not None and not reason:
            follow()
            return
        self.ui.set_reach_lamp(False, connecting=False)
        if reason:
            self._show_lost(reason)
        else:
            self._show_detail("", "")
            self.ui.draw_connect("off")
        self._show_idle_stats()
        if reason in _HEALTH_LOSS and self.link.want_connected and not self._quitting:
            self._probe_up = True
            self.link.schedule_loss_retry(time.monotonic())

    def _reconnect_wait_text(self, delay_sec: float | None) -> str:
        seconds = max(0, int(delay_sec or 0))
        return t("reconnect_wait", get_language()).replace("N", str(seconds))

    def _show_detail(self, key: str, kind: str) -> None:
        if key == "reconnect_wait":
            text = self._reconnect_wait_text(self._reconnect_delay_sec)
        else:
            text = t(key, get_language()) if key else ""
        if (
            key == self._detail_key
            and kind == self._detail_kind
            and text == self.ui.detail_var.get()
        ):
            return
        self._detail_key = key
        self._detail_kind = kind
        if key == "path_recovered":
            self._recovery_key = key
        elif kind == "error":
            self._recovery_key = ""
        elif not key:
            self._recovery_key = ""
        self.ui.set_detail(text, kind=kind)

    def _show_reconnect_wait(self, delay_sec: float | None) -> None:
        self._reconnect_delay_sec = delay_sec
        self._show_detail("reconnect_wait", "")

    def _apply_retry(self, decision) -> None:
        action = decision.action
        if action == "wait":
            self._show_reconnect_wait(decision.delay_sec)
            return
        if action != "start":
            return
        gui_logger().info("reconnect")
        self._arm_connect_attempt(active_profile(self.settings))

    def _note_uplink_sample(self) -> None:
        current = _uplink_ipv4()
        if self._uplink_known and current != self._uplink_value:
            self.link.note_uplink_changed()
        self._uplink_value = current
        self._uplink_known = True
        self._uplink_up = current is not None

    def _poll_link_retry(self) -> None:
        now = time.monotonic()
        if now - self._uplink_sampled_at >= 1.0:
            self._uplink_sampled_at = now
            self._note_uplink_sample()
        decision = self.link.poll_retry(now=now, uplink=self._uplink_up, probe_up=self._probe_up)
        self._apply_retry(decision)

    def _drain_power_resume(self) -> None:
        if not self._power_resume:
            return
        self._power_resume = False
        self.link.note_resumed(time.monotonic())

    def _show_lost(self, reason_key: str) -> None:
        self.ui.draw_connect("off")
        self._show_detail(reason_key, "error")

    def _show_idle_stats(self) -> None:
        self.ui.set_traffic_values(0, 0, 0, 0, 0)

    def _show_current_stats(self) -> None:
        if self.link.phase is not Phase.CONNECTED:
            self._show_idle_stats()
            return
        seconds = self.link.session_seconds(time.monotonic())
        self.ui.set_traffic_values(
            self.link.down_bps,
            self.link.up_bps,
            self.link.session_down,
            self.link.session_up,
            seconds,
        )

    def repaint_connection(self) -> None:
        if self._detail_key:
            kind = (
                self._detail_kind
                if self._detail_key in {"reconnect_wait", DEGRADED_KEY}
                else (self._detail_kind or "error")
            )
            self._show_detail(self._detail_key, kind)
        self._show_current_stats()

    def _connected_watch(self, run_id: int) -> bool:
        return (
            run_id == self._run_id
            and self.process is not None
            and not self._stopping
            and not self._quitting
            and self.link.phase is Phase.CONNECTED
        )

    def _arm_watch(self, run_id: int) -> None:
        self._helper_event = (0.0, {})
        self._watch_once("subscribe", lambda: subscribe_helper(self._on_helper_event))
        self.sched.after(int(STATS_INTERVAL_SEC * 1000), lambda rid=run_id: self._stats_tick(rid))
        self.sched.after(int(STATUS_INTERVAL_SEC * 1000), lambda rid=run_id: self._status_tick(rid))
        self.sched.after(int(HEALTH_INTERVAL_SEC * 1000), lambda rid=run_id: self._health_tick(rid))

    def _on_helper_event(self, event: dict) -> None:
        self._helper_event = (time.monotonic(), event)

    def _pushed(self, kind: str) -> dict:
        at, event = self._helper_event
        part = event.get(kind)
        if not at or time.monotonic() - at > STATUS_INTERVAL_SEC or not isinstance(part, dict):
            return {"ok": False, "error": "helper silent"}
        return part

    def _watch_once(self, kind: str, work) -> None:
        """Run one request of this kind at a time. A busy kind skips the tick."""
        if kind in self._watch_busy:
            return
        self._watch_busy.add(kind)

        def run() -> None:
            try:
                work()
            finally:
                self._watch_busy.discard(kind)

        threading.Thread(target=run, daemon=True).start()

    def _stats_tick(self, run_id: int) -> None:
        if not self._connected_watch(run_id):
            return
        now = time.monotonic()
        if self._window_visible() or now - self._stats_polled_at >= STATS_HIDDEN_INTERVAL_SEC:
            self._stats_polled_at = now
            self._apply_stats(run_id, self._pushed("stats"))
        try:
            self.sched.after(int(STATS_INTERVAL_SEC * 1000), lambda rid=run_id: self._stats_tick(rid))
        except (ValueError, RuntimeError):
            return

    def _apply_stats(self, run_id: int, reply: dict) -> None:
        if not self._connected_watch(run_id):
            return
        if reply.get("ok") and reply.get("running") is False:
            if self.link.status_sample(reached=True, engine_running=False) == "error":
                self._stop_after_loss(self.link.detail_key)
            return
        if reply.get("hiccup") or not reply.get("ok"):
            self.link.note_traffic_gap()
            self._stats_hiccups += 1
            if self._stats_hiccups >= 2:
                self.link.note_api_hiccup()
        else:
            self._stats_hiccups = 0
            self.link.session_down = int(reply.get("download_total") or 0)
            self.link.session_up = int(reply.get("upload_total") or 0)
            if reply.get("speed_known"):
                self.link.down_bps = int(reply.get("down_bps") or 0)
                self.link.up_bps = int(reply.get("up_bps") or 0)
        self._sync_degraded()
        self._show_current_stats()

    def _status_tick(self, run_id: int) -> None:
        if not self._connected_watch(run_id):
            return
        host, port = self._watch_host, self._watch_port
        protocol = self._watch_protocol

        def work() -> None:
            reply = self._pushed("status")
            if not reply.get("ok"):
                subscribe_helper(self._on_helper_event)
            reached = bool(reply.get("ok")) and "running" in reply
            running = bool(reply.get("running")) if reached else None
            # TUN живёт, пока жив движок: медленный helper не повод рвать туннель.
            tunnel_alive = not reached and tun_adapter_present()
            kind = "up"
            if host:
                kind = probe_server_kind(
                    host, port, timeout=2.0, uplink=True, protocol=protocol
                )
            self._post_ui(
                lambda: self._apply_status(run_id, reached, running, kind, reply, tunnel_alive)
            )

        self._watch_once("status", work)
        try:
            self.sched.after(int(STATUS_INTERVAL_SEC * 1000), lambda rid=run_id: self._status_tick(rid))
        except (ValueError, RuntimeError):
            return

    def _apply_status(
        self,
        run_id: int,
        reached: bool,
        running: bool | None,
        kind: str,
        reply: dict | None = None,
        tunnel_alive: bool = False,
    ) -> None:
        if not self._connected_watch(run_id):
            return
        sample = self.link.status_sample(
            reached=reached, engine_running=running, tunnel_alive=tunnel_alive
        )
        if not reached:
            gui_logger().info("helper_miss count=%s", self.link.helper_miss_count)
        gui_logger().info("probe_kind=%s", kind)
        if sample == "error":
            self._stop_after_loss(self.link.detail_key)
            return
        payload = reply if isinstance(reply, dict) else {}
        if running and payload.get("iface_gone"):
            if self.link.note_iface_gone() == "error":
                self._stop_after_loss(self.link.detail_key or IFACE_GONE_REASON)
            return
        self._probe_up = kind == "up"
        self.link.note_probe(kind, now=time.monotonic())
        if reached and running:
            dns_state = str(payload.get("dns_state") or "unknown")
            api_ok = bool(payload.get("api_ok")) if "api_ok" in payload else True
            self.link.note_local_health(api_ok=api_ok, dns_state=dns_state)
        self._sync_degraded()

    def _health_tick(self, run_id: int) -> None:
        if not self._connected_watch(run_id):
            return

        self._apply_health(run_id, self._pushed("health"))
        try:
            self.sched.after(int(HEALTH_INTERVAL_SEC * 1000), lambda rid=run_id: self._health_tick(rid))
        except (ValueError, RuntimeError):
            return

    def _apply_health(self, run_id: int, reply: dict) -> None:
        if not self._connected_watch(run_id):
            return
        if not reply.get("ok"):
            return
        if reply.get("iface_gone") or str(reply.get("reason") or "") == IFACE_GONE_REASON:
            if self.link.note_iface_gone() == "error":
                self._stop_after_loss(self.link.detail_key or IFACE_GONE_REASON)
            return
        if reply.get("healthy"):
            engine_alive, api_ok, adapter = True, True, True
        else:
            reason = str(reply.get("reason") or "")
            if reason not in {"health_engine_dead", "health_api_lost", "health_adapter_gone"}:
                reason = "health_engine_dead"
            if reason == "health_api_lost":
                self.link.note_api_hiccup()
                self.link.note_dns_health(str(reply.get("dns_state") or "unknown"))
                self._sync_degraded()
                return
            engine_alive = reason != "health_engine_dead"
            api_ok = True
            adapter = reason != "health_adapter_gone"
        if self.link.health_check(
            engine_alive=engine_alive,
            api_ok=api_ok,
            adapter_present=adapter,
        ) == "error":
            self._stop_after_loss(self.link.detail_key)
            return
        dns_state = str(reply.get("dns_state") or "unknown")
        local_api = bool(reply.get("api_ok")) if "api_ok" in reply else True
        self.link.note_local_health(api_ok=local_api, dns_state=dns_state)
        self._sync_degraded()

    def _sync_degraded(self) -> None:
        """Show a poor-link notice while Connected. Does not disconnect."""
        if self.link.phase is not Phase.CONNECTED or self.process is None:
            return
        if self.link.degraded:
            if self._detail_key != DEGRADED_KEY:
                log_degraded(True)
            self._show_detail(DEGRADED_KEY, "wait")
            return
        if self._detail_key == DEGRADED_KEY:
            log_degraded(False)
            self._show_detail("", "")

    def _stop_after_loss(self, reason_key: str) -> None:
        self._drop_reason = log_drop_reason(reason_key or "health_engine_dead")
        self._after_disconnect = None
        self.link.pending = None
        if self._quitting or self._stopping:
            return
        if self.process is not None or self._busy:
            self.disconnect()
            return
        self._show_lost(self._drop_reason)
        self._drop_reason = ""
        self._show_idle_stats()

    def _tunnel_up(self) -> bool:
        return self.process is not None

    def hide_to_tray(self) -> None:
        self._go_to_tray()

    def _minimize_to_taskbar(self) -> None:
        if self._in_tray or self._quitting:
            return
        self._taskbar_min = True
        try:
            self.root.iconify()
        except (ValueError, RuntimeError):
            self._taskbar_min = False

    def _on_root_unmap(self, event) -> None:
        if event.widget is not self.root:
            return
        if self._in_tray or self._quitting:
            return
        # System minimize stays on the taskbar. X uses bind_close → tray.

    def _on_root_map(self, event) -> None:
        if event.widget is not self.root:
            return
        self._taskbar_min = False

    def _hide_ui_for_quit(self) -> None:
        try:
            self.root.withdraw()
        except (ValueError, RuntimeError):
            pass
        tray = getattr(self.root, "_qt_tray", None)
        if tray is not None:
            try:
                tray.hide()
            except (RuntimeError, ValueError):
                pass
        self._destroy_tray_hwnd()

    def _shutdown_helper_and_tunnel(self) -> None:
        stop_helper_process(timeout=25.0)

    def _request_stop_and_destroy(self) -> None:
        if self._destroy_posted:
            return
        self._destroy_posted = True
        self._quitting = True
        self._probe_token += 1
        self._run_id += 1
        self.process = None
        self._after_disconnect = None
        self.link.pending = None
        self._hide_ui_for_quit()

        def work() -> None:
            try:
                self._shutdown_helper_and_tunnel()
            finally:
                self._post_ui(self._finish_destroy)

        threading.Thread(target=work, daemon=True).start()

    def _finish_destroy(self) -> None:
        cfg = runtime_config_path()
        if cfg.is_file():
            try:
                cfg.unlink()
            except OSError:
                pass
        self._remove_tray()
        self._destroy_tray_hwnd()
        self.sched.cancel_all()
        self.root.destroy()

    def _ensure_always_tray(self) -> None:
        if self._quitting:
            return
        if not getattr(self.root, "owns_tray", False):
            return
        self.root.ensure_tray(self)
        self._ensure_tray_hwnd()
        self._arm_tray_poll()

    def _go_to_tray(self) -> None:
        if self._in_tray:
            return
        self._ensure_always_tray()
        self._in_tray = True
        try:
            self.root.withdraw()
        except (ValueError, RuntimeError):
            self._in_tray = False

    def _show_from_tray(self) -> None:
        if self._quitting:
            return
        self._in_tray = False
        self._taskbar_min = False
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.update_idletasks()
            self.root.lift()
            self.root.focus_force()
        except (ValueError, RuntimeError):
            self._in_tray = True

    def _tray_toggle_connection(self) -> None:
        if self._stopping:
            self._after_disconnect = None
            self.link.cancel_attempt()
            self._show_stop_busy()
            return
        if self._busy and self.process is None:
            self.cancel_connect()
            return
        self.toggle_connection()

    def _quit_from_tray(self) -> None:
        if self._quitting:
            return
        self.link.request_quit()
        self._quitting = True
        self._request_stop_and_destroy()

    def _dispatch_tray_cmd(self) -> None:
        cmd = self._tray_cmd
        self._tray_cmd = ""
        if cmd == "show":
            self._show_from_tray()

    def _arm_tray_poll(self) -> None:
        if self._tray_poll_armed:
            return
        self._tray_poll_armed = True
        try:
            self.sched.after(50, self._poll_tray_cmd)
        except (ValueError, RuntimeError):
            self._tray_poll_armed = False

    def _poll_tray_cmd(self) -> None:
        try:
            if not self._quitting:
                self._drain_power_resume()
                self._poll_link_retry()
            self._dispatch_tray_cmd()
            if not self._quitting:
                self.sched.after(50, self._poll_tray_cmd)
            else:
                self._tray_poll_armed = False
        except (ValueError, RuntimeError):
            self._tray_poll_armed = False

    def _def_window_proc(self, h, msg, wparam, lparam):
        call = ctypes.windll.user32.DefWindowProcW
        call.restype = _LRESULT
        call.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        return call(h, msg, wparam, lparam)

    def _ensure_tray_hwnd(self) -> int:
        if self._tray_hwnd:
            return int(self._tray_hwnd)
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        hinst = kernel32.GetModuleHandleW(None)
        show_msg = register_show_message()
        self._show_msg = show_msg

        def wndproc(h, msg, wparam, lparam):
            try:
                if show_msg and int(msg) == show_msg:
                    self._tray_cmd = "show"
                    return 0
                if int(msg) == _WM_POWERBROADCAST:
                    if int(wparam) in _RESUME_WPARAMS:
                        self._power_resume = True
                        return 1
            except Exception:
                pass
            return self._def_window_proc(h, msg, wparam, lparam)

        self._tray_wndproc_ref = _WNDPROC(wndproc)
        wndclass = _WNDCLASSW()
        wndclass.lpfnWndProc = self._tray_wndproc_ref
        wndclass.hInstance = hinst
        wndclass.lpszClassName = TRAY_CLASS
        self._tray_wndclass = wndclass
        kernel32.SetLastError(0)
        atom = int(user32.RegisterClassW(ctypes.byref(wndclass)) or 0)
        if not atom:
            err = int(kernel32.GetLastError() or 0)
            if err not in {0, _ERROR_CLASS_ALREADY_EXISTS}:
                self._tray_wndproc_ref = None
                self._tray_wndclass = None
                return 0
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        hwnd = int(
            user32.CreateWindowExW(
                _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE,
                TRAY_CLASS,
                "CascadeTray",
                _WS_POPUP,
                0,
                0,
                0,
                0,
                None,
                None,
                hinst,
                None,
            )
            or 0
        )
        if not hwnd:
            self._tray_wndproc_ref = None
            self._tray_wndclass = None
            return 0
        self._tray_hwnd = hwnd
        return hwnd

    def _destroy_tray_hwnd(self) -> None:
        hwnd = int(self._tray_hwnd or 0)
        if hwnd:
            try:
                ctypes.windll.user32.DestroyWindow(hwnd)
            except OSError:
                pass
        self._tray_hwnd = 0
        self._tray_wndproc_ref = None
        self._tray_wndclass = None

    def _remove_tray(self) -> None:
        if getattr(self.root, "owns_tray", False):
            self.root.remove_tray()
