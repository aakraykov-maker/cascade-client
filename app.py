"""Personal Windows client for this cascade. Looks like Amnezia; speaks plain VLESS."""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory

import tkinter as tk

import store
import version
from client_log import gui_logger
from connection import (
    HEALTH_API_LOST_LIMIT,
    HEALTH_INTERVAL_SEC,
    PROBE_INTERVAL_SEC,
    STATS_INTERVAL_SEC,
    STATUS_INTERVAL_SEC,
    ConnectionMachine,
    Phase,
    format_session_line,
    format_speed_line,
    should_probe_idle,
)
from engine import (
    ProfileError,
    VlessProfile,
    _uplink_ipv4,
    build_singbox_config,
    check_config,
    ensure_engine,
    icon_path,
    parse_profile_text,
    probe_server_kind,
    process_names,
    strip_terminal_color,
    write_runtime_config,
)
from bypass_rules import split_entries
from engine_helper import (
    helper_call,
    helper_is_current,
    install_helper_elevated,
    recover_stale_path,
    request_install_helper,
    retire_other_helper,
    serve as serve_engine_helper,
    stop_helper_process,
    task_definition_current,
    teardown_vpn_session,
    try_run_existing_task,
    wait_for_helper,
)
from gui_instance import claim_gui_mutex, register_show_message
from i18n import t
from store import (
    APP_NAME,
    active_profile,
    add_bypass_cidr as store_add_bypass_cidr,
    add_bypass_domain as store_add_bypass_domain,
    add_bypass_exe,
    add_profile,
    apply_autostart,
    autostart_approved_first_byte,
    autostart_is_approved,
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
from ui import CascadeUI, paste_into_text

_NIM_ADD = 0
_NIM_MODIFY = 1
_NIM_DELETE = 2
_NIF_MESSAGE = 1
_NIF_ICON = 2
_NIF_TIP = 4
_WM_TRAY = 0x8001
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205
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
})
_ERROR_CLASS_ALREADY_EXISTS = 1410
_TRAY_CLASS = "CascadeClientTrayWnd"
_WS_POPUP = 0x80000000
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_LR_DEFAULTSIZE = 0x0040
_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(
    _LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)
CONNECT_CANCEL_LOCK_SEC = 10.0
CONNECT_HOLD_SHOW_SEC = 1.0
CONNECT_HOLD_FILL_SEC = 2.0
CONNECT_HOLD_TOTAL_SEC = CONNECT_HOLD_SHOW_SEC + CONNECT_HOLD_FILL_SEC
TRAY_MENU_ROW_PX = 32
TRAY_MENU_PAD_PX = 6
TRAY_MENU_GAP_PX = 4
TRAY_MENU_RADIUS_PX = 8
TRAY_MENU_BG = "#111214"
TRAY_MENU_HOVER = "#35373c"
TRAY_MENU_FG = "#dbdee1"
TRAY_MENU_SEP = "#3f4147"
TRAY_MENU_SHADOW = "#0a0a0c"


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


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_ubyte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


class ConnectCancelled(Exception):
    pass


def skip_live_tun() -> bool:
    return os.environ.get("CASCADE_SKIP_TUN", "").strip() in {"1", "true", "yes"}


def monitor_work_area(screen_x: int, screen_y: int) -> tuple[int, int, int, int]:
    """Work area of the monitor under the point (excludes the taskbar)."""
    if sys.platform != "win32":
        return (0, 0, 1920, 1040)
    pt = wintypes.POINT(int(screen_x), int(screen_y))
    monitor = ctypes.windll.user32.MonitorFromPoint(pt, 2)

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    if monitor and ctypes.windll.user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        work = info.rcWork
        return int(work.left), int(work.top), int(work.right), int(work.bottom)
    work = wintypes.RECT()
    if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(work), 0):
        return int(work.left), int(work.top), int(work.right), int(work.bottom)
    return (0, 0, 1920, 1040)


def place_tray_menu(
    pointer_x: int,
    pointer_y: int,
    width: int,
    height: int,
    work: tuple[int, int, int, int],
    gap: int = TRAY_MENU_GAP_PX,
) -> tuple[int, int]:
    """Put the menu on the work area, opening upward when the icon is at the bottom."""
    left, top, right, bottom = work
    usable_bottom = bottom - gap
    usable_right = right - gap
    usable_left = left + gap
    usable_top = top + gap
    x = int(pointer_x) - 16
    y = int(pointer_y) - height - gap
    if y + height > usable_bottom:
        y = usable_bottom - height
    if y < usable_top:
        y = usable_top
    if x + width > usable_right:
        x = usable_right - width
    if x < usable_left:
        x = usable_left
    return x, y


def enable_taskbar_icon() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Cascade.Client")
    except OSError:
        pass


def apply_window_icon(root: tk.Tk) -> None:
    path = icon_path()
    if path is None:
        return
    try:
        root.iconbitmap(default=str(path))
    except tk.TclError:
        pass


class Controller:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        gui_logger().info("client start %s", version.APP_VERSION)
        self.settings = load_settings()
        self.ui = CascadeUI(root, self)
        apply_window_icon(root)
        if store.LOAD_WARNING:
            self.ui.info(store.LOAD_WARNING)
        self.process = None
        self._busy = False
        self._stopping = False
        self._run_id = 0
        self._after_disconnect = None
        self._ui_queue: queue.Queue = queue.Queue()
        self.link = ConnectionMachine()
        self._drop_reason = ""
        self._detail_key = ""
        self._detail_kind = ""
        self._recovery_key = ""
        self._watch_host = ""
        self._watch_port = 0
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
        self._tray_added = False
        self._tray_hwnd = 0
        self._tray_hicon = None
        self._tray_wndproc_ref = None
        self._old_tray_wndproc = None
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
        self._api_lost_streak = 0
        self._reconnect_delay_sec = None
        self._tray_tip_text = APP_NAME
        self._show_msg = 0
        self._tray_poll_armed = False
        self._connect_lock_until = 0.0
        self._quitting = False
        self._hold_t0 = 0.0
        self._hold_show_job = None
        self._hold_tick_job = None
        self._hold_abort_job = None
        self._hold_fired = False
        self._tray_flyout = None
        self._tray_flyout_shadow = None
        root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        root.bind("<Unmap>", self._on_root_unmap, add="+")
        root.bind("<Map>", self._on_root_map, add="+")
        self._ensure_always_tray()
        root.after(30, self._drain_ui)
        root.after(int(PROBE_INTERVAL_SEC * 1000), self._tick_probe)
        skip_autoconnect = "--after-update" in sys.argv
        if (
            self.settings.get("autoconnect")
            and active_profile(self.settings)
            and not skip_autoconnect
        ):
            root.after(400, self.autoconnect)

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
        self._ui_queue.put(callback)

    def _drain_ui(self) -> None:
        while True:
            try:
                callback = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                gui_logger().exception("ui callback")
        try:
            self.root.after(30, self._drain_ui)
        except tk.TclError:
            return

    def _window_visible(self) -> bool:
        if self._in_tray or self._quitting or self._taskbar_min:
            return False
        try:
            state = str(self.root.state())
        except tk.TclError:
            return False
        if state in {"iconic", "withdrawn", "icon"}:
            return False
        try:
            return bool(self.root.winfo_viewable())
        except tk.TclError:
            return False

    def _schedule_probe(self) -> None:
        try:
            self.root.after(int(PROBE_INTERVAL_SEC * 1000), self._tick_probe)
        except tk.TclError:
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

        def work() -> None:
            kind = probe_server_kind(host, port)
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
        try:
            profile = parse_profile_text(raw)
        except ProfileError as exc:
            self.ui.error(str(exc))
            return
        add_profile(self.settings, profile.remark, raw.strip())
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
                    self.root.after_cancel(job)
                except (tk.TclError, ValueError):
                    pass
            setattr(self, attr, None)

    def on_connect_press(self, _event=None) -> None:
        self._cancel_hold_jobs()
        self._hold_fired = False
        self._hold_t0 = time.monotonic()
        try:
            self._hold_show_job = self.root.after(
                int(CONNECT_HOLD_SHOW_SEC * 1000), self._hold_show_ring
            )
            self._hold_abort_job = self.root.after(
                int(CONNECT_HOLD_TOTAL_SEC * 1000), self._hold_force_abort
            )
            self._hold_tick_job = self.root.after(40, self._hold_tick_ring)
        except tk.TclError:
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
            self._hold_tick_job = self.root.after(40, self._hold_tick_ring)
        except tk.TclError:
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
            self.root.after_idle(run)

        self._post_ui(later)
        done.wait()
        return box[0] if box else None

    def _watch_gui(self) -> None:
        helper_call({"op": "watch", "pid": os.getpid()}, timeout=3.0, retry=False)

    def _ensure_helper(self) -> None:
        if helper_is_current():
            recover_stale_path()
            self._watch_gui()
            return
        retire_other_helper()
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
        self._request_and_start(automatic=True)

    def _request_and_start(self, *, automatic: bool) -> None:
        if self._stopping:
            self._show_stop_busy()
            return
        if self._busy or self.process is not None:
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
        return helper_call(
            {
                "op": "start",
                "host": profile.host,
                "port": int(profile.port),
                "uuid": profile.uuid,
                "bypass": list(bypass_names),
                "lan_direct": bool(lan_direct),
                "bypass_domains": bypass_domains,
                "bypass_cidrs": bypass_cidrs,
            },
            timeout=40.0,
        )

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
            names = process_names(bypass)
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
        self._post_ui(lambda rid=run_id, h=host, p=port: self._connect_ok(rid, h, p))

    def _connect_ok(self, run_id: int, host: str = "", port: int = 0) -> None:
        if run_id != self._run_id:
            return
        self.link.connect_succeeded(time.monotonic())
        self.process = True
        self._busy = False
        self._stopping = False
        self._connect_lock_until = 0.0
        self._watch_host = host
        self._watch_port = int(port)
        self._api_lost_streak = 0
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
        teardown_vpn_session(timeout=20.0)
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
            self.autoconnect()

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
        if key == "reconnect_wait":
            self._push_tray_tip(text)
        else:
            self._push_tray_tip(APP_NAME)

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
        lang = get_language()
        self.ui.set_traffic(format_speed_line(0, 0, lang), format_session_line(0, 0, 0, lang))

    def _show_current_stats(self) -> None:
        if self.link.phase is not Phase.CONNECTED:
            self._show_idle_stats()
            return
        lang = get_language()
        seconds = self.link.session_seconds(time.monotonic())
        self.ui.set_traffic(
            format_speed_line(self.link.down_bps, self.link.up_bps, lang),
            format_session_line(self.link.session_down, self.link.session_up, seconds, lang),
        )

    def repaint_connection(self) -> None:
        if self._detail_key:
            kind = self._detail_kind if self._detail_key == "reconnect_wait" else (self._detail_kind or "error")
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
        self.root.after(int(STATS_INTERVAL_SEC * 1000), lambda rid=run_id: self._stats_tick(rid))
        self.root.after(int(STATUS_INTERVAL_SEC * 1000), lambda rid=run_id: self._status_tick(rid))
        self.root.after(int(HEALTH_INTERVAL_SEC * 1000), lambda rid=run_id: self._health_tick(rid))

    def _stats_tick(self, run_id: int) -> None:
        if not self._connected_watch(run_id):
            return

        def work() -> None:
            reply = helper_call({"op": "stats"}, timeout=4.0, retry=False)
            self._post_ui(lambda: self._apply_stats(run_id, reply))

        threading.Thread(target=work, daemon=True).start()
        try:
            self.root.after(int(STATS_INTERVAL_SEC * 1000), lambda rid=run_id: self._stats_tick(rid))
        except tk.TclError:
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
        else:
            self.link.session_down = int(reply.get("download_total") or 0)
            self.link.session_up = int(reply.get("upload_total") or 0)
            if reply.get("speed_known"):
                self.link.down_bps = int(reply.get("down_bps") or 0)
                self.link.up_bps = int(reply.get("up_bps") or 0)
        self._show_current_stats()

    def _status_tick(self, run_id: int) -> None:
        if not self._connected_watch(run_id):
            return
        host, port = self._watch_host, self._watch_port

        def work() -> None:
            reply = helper_call({"op": "status"}, timeout=2.5, retry=False)
            reached = bool(reply.get("ok")) and "running" in reply
            running = bool(reply.get("running")) if reached else None
            kind = "up"
            if host:
                kind = probe_server_kind(host, port, timeout=2.0, uplink=True)
            self._post_ui(lambda: self._apply_status(run_id, reached, running, kind))

        threading.Thread(target=work, daemon=True).start()
        try:
            self.root.after(int(STATUS_INTERVAL_SEC * 1000), lambda rid=run_id: self._status_tick(rid))
        except tk.TclError:
            return

    def _apply_status(self, run_id: int, reached: bool, running: bool | None, kind: str) -> None:
        if not self._connected_watch(run_id):
            return
        if self.link.status_sample(reached=reached, engine_running=running) == "error":
            self._stop_after_loss(self.link.detail_key)
            return
        self._probe_up = kind == "up"
        if self.link.note_probe(kind, now=time.monotonic()) == "error":
            self._stop_after_loss(self.link.detail_key)

    def _health_tick(self, run_id: int) -> None:
        if not self._connected_watch(run_id):
            return

        def work() -> None:
            reply = helper_call({"op": "health"}, timeout=3.0, retry=False)
            self._post_ui(lambda: self._apply_health(run_id, reply))

        threading.Thread(target=work, daemon=True).start()
        try:
            self.root.after(int(HEALTH_INTERVAL_SEC * 1000), lambda rid=run_id: self._health_tick(rid))
        except tk.TclError:
            return

    def _apply_health(self, run_id: int, reply: dict) -> None:
        if not self._connected_watch(run_id):
            return
        if not reply.get("ok"):
            return
        if reply.get("healthy"):
            self._api_lost_streak = 0
            engine_alive, api_ok, adapter = True, True, True
        else:
            reason = str(reply.get("reason") or "")
            if reason not in {"health_engine_dead", "health_api_lost", "health_adapter_gone"}:
                reason = "health_engine_dead"
            if reason == "health_api_lost":
                self._api_lost_streak += 1
                if self._api_lost_streak < HEALTH_API_LOST_LIMIT:
                    return
            else:
                self._api_lost_streak = 0
            engine_alive = reason != "health_engine_dead"
            api_ok = reason != "health_api_lost"
            adapter = reason != "health_adapter_gone"
        if self.link.health_check(
            engine_alive=engine_alive,
            api_ok=api_ok,
            adapter_present=adapter,
        ) == "error":
            self._stop_after_loss(self.link.detail_key)

    def _stop_after_loss(self, reason_key: str) -> None:
        self._drop_reason = reason_key or "health_engine_dead"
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
        except tk.TclError:
            self._taskbar_min = False

    def _on_root_unmap(self, event) -> None:
        if event.widget is not self.root:
            return
        if self._in_tray or self._quitting:
            return
        # System minimize stays on the taskbar. X uses WM_DELETE_WINDOW → tray.

    def _on_root_map(self, event) -> None:
        if event.widget is not self.root:
            return
        self._taskbar_min = False

    def _shutdown_helper_and_tunnel(self) -> None:
        teardown_vpn_session(timeout=20.0)
        stop_helper_process(timeout=12.0)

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
        self._dismiss_tray_flyout()
        self._remove_tray()
        self._destroy_tray_hwnd()
        try:
            pending = self.root.tk.splitlist(self.root.tk.call("after", "info"))
            for item in pending:
                try:
                    self.root.after_cancel(item)
                except tk.TclError:
                    pass
            self.root.destroy()
        except tk.TclError:
            return

    def _ensure_always_tray(self) -> None:
        if self._quitting:
            return
        self._add_tray()
        self._arm_tray_poll()

    def _go_to_tray(self) -> None:
        if self._in_tray:
            return
        self._ensure_always_tray()
        self._in_tray = True
        try:
            self.root.withdraw()
        except tk.TclError:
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
        except tk.TclError:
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

    def _tray_menu_spec(self) -> list[tuple[str, object]]:
        lang = get_language()
        if self._tunnel_up() or self._busy:
            conn = (t("tray_disconnect", lang), self._tray_toggle_connection)
        else:
            conn = (t("tray_connect", lang), self._tray_toggle_connection)
        return [
            (t("tray_open", lang), self._show_from_tray),
            ("", None),
            conn,
            ("", None),
            (t("close_quit", lang), self._quit_from_tray),
        ]

    def _dismiss_tray_flyout(self) -> None:
        for attr in ("_tray_flyout", "_tray_flyout_shadow"):
            win = getattr(self, attr, None)
            setattr(self, attr, None)
            if win is None:
                continue
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass

    def _round_tray_flyout(self, win: tk.Toplevel, width: int, height: int) -> None:
        if sys.platform != "win32":
            return
        try:
            win.update_idletasks()
            hwnd = int(win.winfo_id())
            region = ctypes.windll.gdi32.CreateRoundRectRgn(
                0, 0, int(width) + 1, int(height) + 1, TRAY_MENU_RADIUS_PX, TRAY_MENU_RADIUS_PX
            )
            if region:
                ctypes.windll.user32.SetWindowRgn(hwnd, region, True)
        except (tk.TclError, OSError, ValueError):
            return

    def _tray_menu(self) -> None:
        self._dismiss_tray_flyout()
        spec = self._tray_menu_spec()
        try:
            px = int(self.root.winfo_pointerx())
            py = int(self.root.winfo_pointery())
        except tk.TclError:
            px, py = 80, 80
        work = monitor_work_area(px, py)
        rows = sum(1 for label, _cmd in spec if label)
        seps = sum(1 for label, _cmd in spec if not label)
        height = TRAY_MENU_PAD_PX * 2 + rows * TRAY_MENU_ROW_PX + seps * 9
        flyout = tk.Toplevel(self.root)
        flyout.overrideredirect(True)
        flyout.configure(bg=TRAY_MENU_BG)
        try:
            flyout.attributes("-topmost", True)
        except tk.TclError:
            pass
        inner = tk.Frame(flyout, bg=TRAY_MENU_BG, padx=TRAY_MENU_PAD_PX, pady=TRAY_MENU_PAD_PX)
        inner.pack(fill="both", expand=True)
        font = ("Segoe UI", 11)
        max_label = max((label for label, _cmd in spec if label), key=len, default="Выключить")
        measure = tk.Label(inner, text=max_label, font=font)
        measure.update_idletasks()
        text_w = int(measure.winfo_reqwidth())
        measure.destroy()
        width = max(188, text_w + 28)
        for label, command in spec:
            if not label:
                sep_wrap = tk.Frame(inner, bg=TRAY_MENU_BG, height=9)
                sep_wrap.pack(fill="x")
                sep_wrap.pack_propagate(False)
                tk.Frame(sep_wrap, bg=TRAY_MENU_SEP, height=1).pack(
                    fill="x", pady=4, padx=4
                )
                continue
            row = tk.Frame(inner, bg=TRAY_MENU_BG, height=TRAY_MENU_ROW_PX)
            row.pack(fill="x")
            row.pack_propagate(False)
            item = tk.Label(
                row,
                text=label,
                anchor="w",
                padx=10,
                font=font,
                bg=TRAY_MENU_BG,
                fg=TRAY_MENU_FG,
            )
            item.pack(fill="both", expand=True)

            def on_enter(_event, r=row, i=item) -> None:
                r.configure(bg=TRAY_MENU_HOVER)
                i.configure(bg=TRAY_MENU_HOVER)

            def on_leave(_event, r=row, i=item) -> None:
                r.configure(bg=TRAY_MENU_BG)
                i.configure(bg=TRAY_MENU_BG)

            def on_click(_event, cmd=command) -> None:
                self._dismiss_tray_flyout()
                if cmd is not None:
                    cmd()

            for widget in (row, item):
                widget.bind("<Enter>", on_enter)
                widget.bind("<Leave>", on_leave)
                widget.bind("<Button-1>", on_click)
        x, y = place_tray_menu(px, py, width, height, work)
        shadow = tk.Toplevel(self.root)
        shadow.overrideredirect(True)
        shadow.configure(bg=TRAY_MENU_SHADOW)
        try:
            shadow.attributes("-topmost", True)
        except tk.TclError:
            pass
        shadow.geometry(f"{width}x{height}+{x + 3}+{y + 3}")
        flyout.geometry(f"{width}x{height}+{x}+{y}")
        self._tray_flyout_shadow = shadow
        self._tray_flyout = flyout
        self._round_tray_flyout(shadow, width, height)
        self._round_tray_flyout(flyout, width, height)
        hwnd = int(self._tray_hwnd or 0)
        if hwnd:
            try:
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except OSError:
                pass
        try:
            flyout.lift()
            flyout.focus_force()
        except tk.TclError:
            pass
        flyout.bind("<Escape>", lambda _e: self._dismiss_tray_flyout())
        flyout.after(
            120,
            lambda: flyout.bind("<FocusOut>", lambda _e: self._dismiss_tray_flyout()),
        )

    def _note_tray_cmd(self, cmd: str) -> None:
        self._tray_cmd = cmd

    def _dispatch_tray_cmd(self) -> None:
        cmd = self._tray_cmd
        self._tray_cmd = ""
        if cmd == "show":
            self._show_from_tray()
        elif cmd == "menu":
            self._tray_menu()

    def _arm_tray_poll(self) -> None:
        if self._tray_poll_armed:
            return
        self._tray_poll_armed = True
        try:
            self.root.after(50, self._poll_tray_cmd)
        except tk.TclError:
            self._tray_poll_armed = False

    def _poll_tray_cmd(self) -> None:
        try:
            if not self._quitting:
                self._drain_power_resume()
                self._poll_link_retry()
            self._dispatch_tray_cmd()
            if self._tray_added and not self._quitting:
                self.root.after(50, self._poll_tray_cmd)
            else:
                self._tray_poll_armed = False
        except tk.TclError:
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
                if msg == _WM_TRAY:
                    notify = int(lparam) & 0xFFFF
                    if notify in {_WM_LBUTTONUP, _WM_LBUTTONDBLCLK}:
                        self._note_tray_cmd("show")
                    elif notify == _WM_RBUTTONUP:
                        self._note_tray_cmd("menu")
                    return 0
            except Exception:
                pass
            return self._def_window_proc(h, msg, wparam, lparam)

        self._tray_wndproc_ref = _WNDPROC(wndproc)
        wndclass = _WNDCLASSW()
        wndclass.lpfnWndProc = self._tray_wndproc_ref
        wndclass.hInstance = hinst
        wndclass.lpszClassName = _TRAY_CLASS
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
                _TRAY_CLASS,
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
        self._old_tray_wndproc = None
        self._tray_wndproc_ref = None
        self._tray_wndclass = None

    def _load_tray_icon(self) -> int:
        if self._tray_hicon:
            return int(self._tray_hicon)
        path = icon_path()
        handle = 0
        if path is not None:
            handle = int(
                ctypes.windll.user32.LoadImageW(
                    None, str(path), _IMAGE_ICON, 0, 0, _LR_LOADFROMFILE | _LR_DEFAULTSIZE
                )
                or 0
            )
        if not handle:
            handle = int(ctypes.windll.shell32.ExtractIconW(None, sys.executable, 0) or 0)
        self._tray_hicon = handle
        return handle

    def _notify_icon(self, action: int) -> bool:
        hwnd = self._ensure_tray_hwnd()
        if not hwnd:
            return False
        data = _NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        data.hWnd = hwnd
        data.uID = 1
        data.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
        data.uCallbackMessage = _WM_TRAY
        data.hIcon = self._load_tray_icon()
        data.szTip = self._tray_tip_text[:127]
        return bool(ctypes.windll.shell32.Shell_NotifyIconW(action, ctypes.byref(data)))

    def _push_tray_tip(self, tip: str) -> None:
        shown = (tip or APP_NAME)[:127]
        if shown == self._tray_tip_text:
            return
        self._tray_tip_text = shown
        if self._tray_added:
            self._notify_icon(_NIM_MODIFY)

    def _add_tray(self) -> bool:
        if self._tray_added:
            return True
        if not self._notify_icon(_NIM_ADD):
            return False
        self._tray_added = True
        return True

    def _remove_tray(self) -> None:
        if not self._tray_added:
            return
        try:
            self._notify_icon(_NIM_DELETE)
        except (tk.TclError, OSError):
            pass
        self._tray_added = False
        if self._tray_hicon:
            try:
                ctypes.windll.user32.DestroyIcon(self._tray_hicon)
            except OSError:
                pass
            self._tray_hicon = None


def run_selftest() -> int:
    enable_taskbar_icon()
    fake = (
        "vless://00000000-0000-0000-0000-000000000000@127.0.0.1:443"
        "?encryption=none&security=none&type=tcp#selftest"
    )
    parse_profile_text(fake)
    os.environ["CASCADE_SKIP_TUN"] = "1"
    root = tk.Tk()
    app = Controller(root)
    root.update_idletasks()
    root.update()
    expected_title = f"{APP_NAME}  ver. {version.APP_VERSION}"
    if root.title() != expected_title:
        root.destroy()
        print("selftest window mismatch")
        return 1
    probe = "vless://paste-selftest-not-a-real-link"
    root.clipboard_clear()
    root.clipboard_append(probe)
    box = tk.Text(root)
    paste_into_text(box)
    pasted = box.get("1.0", "end").strip()
    box.destroy()
    root.clipboard_clear()
    if pasted != probe:
        root.destroy()
        print("selftest paste mismatch")
        return 1
    app.ui.autostart_var.set(False)
    app.on_autostart()
    app.ui.autostart_var.set(True)
    app.on_autostart()
    app.ui.autoconnect_var.set(False)
    app.on_autoconnect()
    app.ui.autoconnect_var.set(True)
    app.on_autoconnect()
    if not autostart_is_registered() or not autostart_is_approved():
        root.destroy()
        print("selftest autostart not registered")
        return 1
    if autostart_run_command() != launch_command():
        root.destroy()
        print("selftest autostart command mismatch")
        return 1
    if hasattr(app, "_hook_shell_wndproc") or hasattr(app, "_quit_app"):
        root.destroy()
        print("selftest shell wndproc hook still present")
        return 1
    hide_label = t("hide_to_tray", get_language())

    def widget_has_hide_label(widget) -> bool:
        try:
            text = str(widget.cget("text"))
        except tk.TclError:
            text = ""
        if text == hide_label:
            return True
        for child in widget.winfo_children():
            if widget_has_hide_label(child):
                return True
        return False

    if widget_has_hide_label(root):
        root.destroy()
        print("selftest custom minimize button still present")
        return 1
    if not app._tray_added or not app._tray_hwnd:
        root.destroy()
        print("selftest tray icon missing while window is open")
        return 1
    app.hide_to_tray()
    root.update_idletasks()
    root.update()
    if not app._in_tray or not app._tray_hwnd or app._tray_wndproc_ref is None:
        root.destroy()
        print("selftest tray hide failed")
        return 1
    app._tray_wndproc_ref(app._tray_hwnd, _WM_TRAY, 1, _WM_LBUTTONUP)
    app._dispatch_tray_cmd()
    root.update_idletasks()
    root.update()
    if app._in_tray:
        root.destroy()
        print("selftest tray restore from callback failed")
        return 1
    if not app._tray_added or not app._tray_hwnd:
        root.destroy()
        print("selftest tray icon dropped after restore")
        return 1
    app.hide_to_tray()
    root.update_idletasks()
    root.update()
    app._tray_wndproc_ref(app._tray_hwnd, _WM_TRAY, 1, _WM_LBUTTONDBLCLK)
    app._dispatch_tray_cmd()
    root.update_idletasks()
    root.update()
    if app._in_tray:
        root.destroy()
        print("selftest tray restore from double-click failed")
        return 1
    if not app._tray_added:
        root.destroy()
        print("selftest tray icon dropped after double-click restore")
        return 1
    if hasattr(app.ui, "minimize_on_close_var") or hasattr(app, "on_minimize_on_close"):
        root.destroy()
        print("selftest minimize_on_close still present")
        return 1
    app.settings["minimize_on_close"] = True
    tray_hits: list[int] = []
    real_go = app._go_to_tray

    def trap_go() -> None:
        tray_hits.append(1)
        real_go()

    app._go_to_tray = trap_go  # type: ignore[method-assign]
    app._minimize_to_taskbar()
    root.update_idletasks()
    root.update()
    app._go_to_tray = real_go  # type: ignore[method-assign]
    if tray_hits:
        root.destroy()
        print("selftest minimize hid to tray")
        return 1
    if app.root.state() not in {"iconic", "icon"}:
        root.destroy()
        print("selftest minimize failed")
        return 1
    if not app._tray_added:
        root.destroy()
        print("selftest tray icon missing while minimized")
        return 1
    app.root.deiconify()
    root.update_idletasks()
    root.update()
    app.root.iconify()
    root.update_idletasks()
    root.update()
    if app._in_tray:
        root.destroy()
        print("selftest system minimize went to tray")
        return 1
    if app.root.state() not in {"iconic", "icon"}:
        root.destroy()
        print("selftest system minimize left the taskbar")
        return 1
    app.root.deiconify()
    root.update_idletasks()
    root.update()
    app.hide_to_tray()
    root.update_idletasks()
    root.update()
    if not app._in_tray:
        root.destroy()
        print("selftest X did not hide to tray")
        return 1
    lang = get_language()
    open_lbl = t("tray_open", lang)
    quit_lbl = t("close_quit", lang)
    app.process = True
    disc = [label for label, _cmd in app._tray_menu_spec()]
    app.process = None
    conn = [label for label, _cmd in app._tray_menu_spec()]
    if disc[0] != open_lbl or conn[0] != open_lbl:
        root.destroy()
        print("selftest tray menu missing open")
        return 1
    if t("tray_disconnect", lang) not in disc or t("tray_connect", lang) not in conn:
        root.destroy()
        print("selftest tray menu missing connect/disconnect")
        return 1
    if disc[-1] != quit_lbl or conn[-1] != quit_lbl:
        root.destroy()
        print("selftest tray menu order")
        return 1
    if disc.count("") < 2:
        root.destroy()
        print("selftest tray menu missing separators")
        return 1
    stop_hits: list[str] = []
    app._request_stop_and_destroy = lambda: stop_hits.append("stop")  # type: ignore[method-assign]
    app._quit_from_tray()
    if stop_hits != ["stop"]:
        root.destroy()
        print("selftest full quit did not disconnect")
        return 1
    app._quitting = False
    app._connect_lock_until = time.monotonic() + CONNECT_CANCEL_LOCK_SEC
    app._busy = True
    if not app.connect_lock_active():
        root.destroy()
        print("selftest connect lock inactive")
        return 1
    app.on_connect_click()
    if not app._busy:
        root.destroy()
        print("selftest lockout allowed cancel")
        return 1
    before = app._run_id
    app._connect_lock_until = 0.0
    app.on_connect_click()
    if app._run_id <= before:
        root.destroy()
        print("selftest cancel did not bump run")
        return 1
    app._busy = False
    ensure_engine()
    if icon_path() is None:
        root.destroy()
        print("selftest icon missing")
        return 1
    sample = VlessProfile(
        host="127.0.0.1",
        port=443,
        uuid="00000000-0000-0000-0000-000000000000",
        remark="selftest",
    )
    if process_names([r"D:\Games\dota2.exe", r"D:\Games\DOTA2.EXE", "readme.txt"]) != ["dota2.exe"]:
        root.destroy()
        print("selftest process name")
        return 1
    plain = build_singbox_config(sample, [])
    if any("process_name" in rule for rule in plain["route"]["rules"]):
        root.destroy()
        print("selftest empty bypass added a process rule")
        return 1
    routed = build_singbox_config(sample, [r"D:\Games\dota2.exe"])
    matched = [
        rule
        for rule in routed["route"]["rules"]
        if rule.get("process_name") == ["dota2.exe"] and rule.get("outbound") == "direct"
    ]
    if len(matched) != 1 or routed["route"]["final"] != "proxy":
        root.destroy()
        print("selftest bypass rule missing")
        return 1
    with TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "run.json"
        write_runtime_config(sample, cfg)
        check_config(cfg)
        bypass_cfg = Path(tmp) / "bypass.json"
        write_runtime_config(sample, bypass_cfg, [r"D:\Games\dota2.exe"])
        check_config(bypass_cfg)
    root.destroy()
    print("selftest ok")
    return 0


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--apply-payload":
        from updater import main as apply_main

        return apply_main(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "--apply-extracted":
        from updater import main as apply_main

        return apply_main(["--apply-extracted", *sys.argv[2:]])
    if "--engine-helper" in sys.argv:
        return serve_engine_helper()
    if "--stop-helper" in sys.argv:
        teardown_vpn_session(timeout=20.0)
        stop_helper_process(timeout=12.0)
        return 0
    if "--install-helper" in sys.argv:
        return install_helper_elevated()
    if "--selftest" in sys.argv:
        return run_selftest()
    if any(arg.startswith("--apply-") for arg in sys.argv):
        return 2
    try:
        owned = claim_gui_mutex(after_update="--after-update" in sys.argv)
    except OSError:
        return 1
    if not owned:
        return 0
    enable_taskbar_icon()
    root = tk.Tk()
    Controller(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
