"""Personal Windows client for this cascade. Looks like Amnezia; speaks plain VLESS."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory

if "--selftest" in sys.argv:
    os.environ["CASCADE_SKIP_TUN"] = "1"
    _SELFTEST_DATA = TemporaryDirectory(prefix="cascade-selftest-")
    os.environ["CASCADE_DATA_DIR"] = _SELFTEST_DATA.name

import tkinter as tk
from tkinter import filedialog

import version
from client_log import gui_logger, write_report_zip
from connection import (
    ConnState,
    apply_status_poll,
    health_lost,
    profile_change_while_connected,
    tray_disconnect_action,
)
from engine import (
    ProfileError,
    check_config,
    ensure_engine,
    icon_path,
    parse_profile_text,
    process_names,
    probe_server,
    write_runtime_config,
)
from engine_helper import (
    helper_call,
    helper_task_exists,
    install_helper_elevated,
    ping_helper,
    recover_stale_path,
    request_install_helper,
    serve as serve_engine_helper,
    stop_helper_process,
    teardown_vpn_session,
    try_run_existing_task,
    wait_for_helper,
)
from engine_service import service_main
from helper_protocol import proto_is_current
from i18n import t
from store import (
    APP_NAME,
    active_profile,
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
    remove_bypass_exe,
    remove_profile,
    runtime_config_path,
    save_settings,
)
from ui import CascadeUI
from ui_dispatch import ASK_ON_MAIN_TIMEOUT_SEC, UiPump
from winutil import enable_taskbar_icon

_NIM_ADD = 0
_NIM_DELETE = 2
_NIF_MESSAGE = 1
_NIF_ICON = 2
_NIF_TIP = 4
_WM_TRAY = 0x8001
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205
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
        self.settings = load_settings()
        self.ui = CascadeUI(root, self)
        apply_window_icon(root)
        self.conn = ConnState.DISCONNECTED
        self.process = None
        self._busy = False
        self._run_id = 0
        self._after_disconnect = None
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
        self._tray_cmd = ""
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
        self.pump = UiPump(root, idle=self._dispatch_tray_cmd)
        self.pump.start()
        root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        root.bind("<Unmap>", self._on_root_unmap, add="+")
        root.bind("<Map>", self._on_root_map, add="+")
        self._ensure_always_tray()
        root.after(500, self._tick_probe)
        skip_autoconnect = "--after-update" in sys.argv
        if (
            self.settings.get("autoconnect")
            and active_profile(self.settings)
            and not skip_autoconnect
        ):
            root.after(400, self.connect)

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

    def _tick_probe(self) -> None:
        self._probe_token += 1
        token = self._probe_token
        if self._busy or self._tunnel_up():
            self.root.after(45000, self._tick_probe)
            return
        try:
            visible = bool(self.root.winfo_viewable()) and not self._in_tray
        except tk.TclError:
            visible = False
        if not visible:
            self.root.after(45000, self._tick_probe)
            return
        item = active_profile(self.settings)
        if item is None:
            self.ui.set_reach_lamp(False, connecting=False)
            self.root.after(45000, self._tick_probe)
            return
        try:
            profile = parse_profile_text(str(item.get("body") or ""))
        except Exception:
            self.ui.set_reach_lamp(False, connecting=False)
            self.root.after(45000, self._tick_probe)
            return
        host, port = profile.host, profile.port

        def work() -> None:
            ok = probe_server(host, port)
            self.pump.post(lambda: self._probe_done(token, ok))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(45000, self._tick_probe)

    def _probe_done(self, token: int, ok: bool) -> None:
        if token != self._probe_token:
            return
        if self._busy or self._tunnel_up():
            return
        self.ui.set_reach_lamp(ok, connecting=False)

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
        previous = str(self.settings.get("active_id") or "")
        self.settings["active_id"] = pid
        save_settings(self.settings)
        self.refresh_list()
        if previous != pid and profile_change_while_connected(connected=self._tunnel_up()) == "reconnect":
            self._after_disconnect = self.connect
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
        if self._tunnel_up() and str(self.settings.get("active_id") or "") == pid:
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
        if profile_change_while_connected(connected=self._tunnel_up()) == "reconnect":
            self._after_disconnect = self.connect
            self.disconnect()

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

    def _reapply_if_connected(self) -> None:
        if not self._tunnel_up() or self._busy:
            return
        self._after_disconnect = self.connect
        self.disconnect()

    def connect_lock_active(self) -> bool:
        return (
            self._busy
            and self.conn is not ConnState.CONNECTED
            and time.monotonic() < self._connect_lock_until
        )

    def on_connect_click(self) -> None:
        if self._busy and not self._tunnel_up():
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
        if self._busy:
            self.cancel_connect()
            return
        if self._tunnel_up():
            self.disconnect()
            return
        self.connect()

    def cancel_connect(self) -> None:
        self._after_disconnect = None
        if not self._busy or self._tunnel_up():
            return
        self._run_id += 1
        run_id = self._run_id
        self._connect_lock_until = 0.0
        threading.Thread(target=self._cancel_connect_worker, args=(run_id,), daemon=True).start()

    def _cancel_connect_worker(self, run_id: int) -> None:
        self._stop_engine()
        self.pump.post(lambda rid=run_id: self._connect_failed(None, rid))

    def _ask_on_main(self, fn, timeout: float = ASK_ON_MAIN_TIMEOUT_SEC):
        box: list = []
        done = threading.Event()

        def run() -> None:
            try:
                box.append(fn())
            finally:
                done.set()

        self.pump.post(run)
        if not done.wait(timeout):
            gui_logger().error("ask on main timed out")
            raise ConnectCancelled()
        return box[0] if box else None

    def _scheduled_task_present(self) -> bool:
        return helper_task_exists()

    def _watch_gui(self) -> None:
        helper_call({"op": "watch", "pid": os.getpid()}, timeout=3.0, retry=False)

    def _ensure_helper(self) -> None:
        if ping_helper():
            recover_stale_path()
            self._watch_gui()
            return
        if try_run_existing_task():
            recover_stale_path()
            self._watch_gui()
            return
        if self._scheduled_task_present():
            raise RuntimeError(t("tun_helper_failed", get_language()))
        accepted = self._ask_on_main(lambda: self.ui.ask_yes(t("tun_admin", get_language())))
        if not accepted:
            raise ConnectCancelled()
        request_install_helper()
        if not wait_for_helper():
            raise RuntimeError(t("tun_helper_failed", get_language()))
        recover_stale_path()
        self._watch_gui()

    def _lamp_busy(self) -> None:
        self.ui.set_reach_lamp(False, connecting=True)

    def connect(self) -> None:
        if self._busy or self._tunnel_up():
            return
        item = active_profile(self.settings)
        if item is None:
            self.ui.info(t("add_config_first", get_language()))
            return
        if skip_live_tun():
            return
        self._busy = True
        self.conn = ConnState.CONNECTING
        self._run_id += 1
        run_id = self._run_id
        self._connect_lock_until = time.monotonic() + CONNECT_CANCEL_LOCK_SEC
        self.ui.draw_connect("connecting")
        self._lamp_busy()
        bypass = list(self.settings.get("bypass_exes") or [])
        lan_direct = bool(self.settings.get("lan_direct", False))
        threading.Thread(
            target=self._connect_worker,
            args=(item, bypass, lan_direct, run_id),
            daemon=True,
        ).start()

    def _reply_state(self, reply: dict) -> str:
        if reply.get("ok"):
            return "ready"
        state = str(reply.get("state") or "")
        if state in {"timeout", "engine_exited", "unreachable", "dead"}:
            return state
        return "dead"

    def _start_error_text(self, reply: dict) -> str:
        lang = get_language()
        state = self._reply_state(reply)
        if state == "unreachable":
            return t("conn_unreachable", lang)
        if state == "timeout":
            return t("conn_timeout", lang)
        if state == "engine_exited":
            return t("conn_engine_exited", lang)
        return str(reply.get("error") or t("conn_engine_exited", lang))[:400]

    def _start_engine(self, profile, bypass: list, lan_direct: bool) -> dict:
        return helper_call(
            {
                "op": "start",
                "host": profile.host,
                "port": int(profile.port),
                "uuid": profile.uuid,
                "bypass": process_names(bypass),
                "lan_direct": bool(lan_direct),
            }
        )

    def _stop_engine(self) -> None:
        teardown_vpn_session(timeout=20.0)

    def _connect_start(self, profile, bypass: list, lan_direct: bool, run_id: int) -> dict:
        reply = self._start_engine(profile, bypass, lan_direct)
        state = self._reply_state(reply)
        if state == "ready":
            self._watch_gui()
            return reply
        self._stop_engine()
        return reply

    def _connect_worker(
        self, item: dict, bypass: list[str], lan_direct: bool, run_id: int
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
            cfg = runtime_config_path()
            write_runtime_config(
                profile, cfg, bypass, steal_default=False, lan_direct=lan_direct
            )
            check_config(cfg)
            reply = self._connect_start(profile, bypass, lan_direct, run_id)
            if run_id != self._run_id:
                self._stop_engine()
                return
            if self._reply_state(reply) != "ready":
                raise RuntimeError(self._start_error_text(reply))
        except ConnectCancelled:
            engine_thread.join()
            self._stop_engine()
            self.pump.post(lambda rid=run_id: self._connect_failed(None, rid))
            return
        except Exception as exc:
            engine_thread.join()
            self._stop_engine()
            gui_logger().exception("connect failed")
            self.pump.post(lambda e=exc, rid=run_id: self._connect_failed(e, rid))
            return
        if run_id != self._run_id:
            self._stop_engine()
            return
        self.pump.post(lambda rid=run_id: self._connect_ok(rid))

    def _connect_ok(self, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self.conn = ConnState.CONNECTED
        self.process = True
        self._busy = False
        self._connect_lock_until = 0.0
        self.ui.draw_connect("on")
        self.ui.set_reach_lamp(True, connecting=False)
        self._arm_conn_monitors()

    def _connect_failed(self, exc: Exception | None, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self._busy = False
        self.conn = ConnState.ERROR if exc is not None else ConnState.DISCONNECTED
        self.process = None
        self._connect_lock_until = 0.0
        self._cancel_conn_monitors()
        self.ui.draw_connect("off")
        self.ui.set_reach_lamp(False, connecting=False)
        if exc is not None:
            self.ui.error(str(exc)[:400])

    def disconnect(self) -> None:
        self._run_id += 1
        run_id = self._run_id
        self._cancel_conn_monitors()
        self.conn = ConnState.DISCONNECTED
        self.process = None
        self._busy = True
        if self._after_disconnect is None:
            self.ui.draw_connect("off")
        threading.Thread(target=self._disconnect_worker, args=(run_id,), daemon=True).start()

    def _disconnect_worker(self, run_id: int) -> None:
        teardown_vpn_session(timeout=20.0)
        cfg = runtime_config_path()
        if cfg.is_file():
            try:
                cfg.unlink()
            except OSError:
                gui_logger().exception("runtime config unlink")
        self.pump.post(lambda rid=run_id: self._disconnect_done(rid))

    def _disconnect_done(self, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self.conn = ConnState.DISCONNECTED
        self.process = None
        self._busy = False
        self.ui.draw_connect("off")
        self.ui.set_reach_lamp(False, connecting=False)
        follow = self._after_disconnect
        self._after_disconnect = None
        if follow is not None:
            follow()

    def _tunnel_up(self) -> bool:
        return self.conn is ConnState.CONNECTED

    def _arm_conn_monitors(self) -> None:
        self._cancel_conn_monitors()
        self._status_job = self.root.after(5000, self._poll_helper_status)
        self._health_job = self.root.after(60000, self._poll_health)

    def _cancel_conn_monitors(self) -> None:
        for attr in ("_status_job", "_health_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except (tk.TclError, ValueError):
                    pass
            setattr(self, attr, None)

    def _enter_conn_error(self, reason_key: str) -> None:
        self.conn = ConnState.ERROR
        self.process = None
        self._busy = False
        self._cancel_conn_monitors()
        self.ui.draw_connect("off")
        self.ui.set_reach_lamp(False, connecting=False)
        self.ui.error(t(reason_key, get_language()))
        threading.Thread(target=self._stop_engine, daemon=True).start()

    def _poll_helper_status(self) -> None:
        self._status_job = None
        if self.conn is not ConnState.CONNECTED:
            return

        def work() -> None:
            try:
                reply = helper_call({"op": "status"}, timeout=3.0, retry=False)
            except Exception:
                gui_logger().exception("status poll failed")
                self.pump.post(lambda: self._enter_conn_error("conn_engine_exited"))
                return
            helper_state = str(reply.get("state") or "")
            nxt = apply_status_poll(self.conn, helper_state)
            if nxt is ConnState.ERROR:
                self.pump.post(lambda: self._enter_conn_error("conn_engine_exited"))
                return
            if nxt is not ConnState.CONNECTED:
                self.pump.post(lambda: self._enter_conn_error("conn_engine_exited"))
                return
            self.pump.post(self._arm_conn_monitors_status_only)

        threading.Thread(target=work, daemon=True).start()

    def _arm_conn_monitors_status_only(self) -> None:
        if self.conn is not ConnState.CONNECTED:
            return
        self._status_job = self.root.after(5000, self._poll_helper_status)

    def _poll_health(self) -> None:
        self._health_job = None
        if self.conn is not ConnState.CONNECTED:
            return
        item = active_profile(self.settings)
        if item is None:
            self._enter_conn_error("conn_health_lost")
            return
        try:
            profile = parse_profile_text(str(item.get("body") or ""))
        except Exception:
            self._enter_conn_error("conn_health_lost")
            return
        host, port = profile.host, profile.port

        def work() -> None:
            ok = probe_server(host, port)
            if not ok and health_lost(self.conn) is ConnState.ERROR:
                self.pump.post(lambda: self._enter_conn_error("conn_health_lost"))
                return
            self.pump.post(self._rearm_health)

        threading.Thread(target=work, daemon=True).start()

    def _rearm_health(self) -> None:
        if self.conn is not ConnState.CONNECTED:
            return
        self._health_job = self.root.after(60000, self._poll_health)

    def save_report(self) -> None:
        dest = filedialog.asksaveasfilename(
            defaultextension=".zip",
            filetypes=[("ZIP", "*.zip")],
        )
        if not dest:
            return
        try:
            write_report_zip(Path(dest))
        except OSError:
            gui_logger().exception("save report failed")
            self.ui.error(t("update_check_failed", get_language()))

    def hide_to_tray(self) -> None:
        self._go_to_tray()

    def _minimize_to_taskbar(self) -> None:
        if self._in_tray or self._quitting:
            return
        try:
            self.root.iconify()
        except tk.TclError:
            return

    def _on_root_unmap(self, event) -> None:
        if event.widget is not self.root:
            return
        if self._in_tray or self._quitting:
            return
        # System minimize stays on the taskbar. X uses WM_DELETE_WINDOW → tray.

    def _on_root_map(self, event) -> None:
        if event.widget is not self.root:
            return

    def _shutdown_helper_and_tunnel(self) -> None:
        teardown_vpn_session(timeout=20.0)
        stop_helper_process(timeout=12.0)

    def _request_stop_and_destroy(self) -> None:
        if getattr(self, "_stop_requested", False):
            return
        self._stop_requested = True
        self._probe_token += 1
        self._run_id += 1
        self._cancel_conn_monitors()
        self.conn = ConnState.DISCONNECTED
        self.process = None
        try:
            self.ui._show_update_progress("restart", 0, 0)
        except tk.TclError:
            gui_logger().exception("quit overlay")

        def work() -> None:
            self._shutdown_helper_and_tunnel()
            cfg = runtime_config_path()
            if cfg.is_file():
                try:
                    cfg.unlink()
                except OSError:
                    gui_logger().exception("runtime config unlink")
            self.pump.post(self._finish_destroy)

        threading.Thread(target=work, daemon=True).start()

    def _finish_destroy(self) -> None:
        self._dismiss_tray_flyout()
        self._remove_tray()
        self._destroy_tray_hwnd()
        self.root.destroy()

    def _ensure_always_tray(self) -> None:
        if self._quitting:
            return
        self._add_tray()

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
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.update_idletasks()
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            self._in_tray = True
            return
        self._in_tray = False
        self._tick_probe()

    def _tray_toggle_connection(self) -> None:
        self.toggle_connection()

    def _quit_from_tray(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._request_stop_and_destroy()

    def _tray_menu_spec(self) -> list[tuple[str, object]]:
        lang = get_language()
        action = tray_disconnect_action(connecting=self._busy, connected=self._tunnel_up())
        if action in {"cancel", "disconnect"}:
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

        def wndproc(h, msg, wparam, lparam):
            try:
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
        data.szTip = APP_NAME[:127]
        return bool(ctypes.windll.shell32.Shell_NotifyIconW(action, ctypes.byref(data)))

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


import selftest


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--apply-payload":
        from updater import main as apply_main

        return apply_main(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "--apply-extracted":
        from updater import main as apply_main

        return apply_main(["--apply-extracted", *sys.argv[2:]])
    if "--engine-helper" in sys.argv or "--engine-service" in sys.argv:
        if "--engine-service" in sys.argv:
            return service_main()
        return serve_engine_helper()
    if "--stop-helper" in sys.argv:
        teardown_vpn_session(timeout=20.0)
        stop_helper_process(timeout=12.0)
        return 0
    if "--install-helper" in sys.argv:
        return install_helper_elevated()
    if "--selftest" in sys.argv:
        return selftest.run_selftest()
    from qt_window import run_client

    return run_client()


if __name__ == "__main__":
    raise SystemExit(main())
