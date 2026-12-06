"""Personal Windows client for this cascade. Looks like Amnezia; speaks plain VLESS."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from ctypes import wintypes
from pathlib import Path

import tkinter as tk

import version
from engine import (
    ProfileError,
    check_config,
    ensure_engine,
    icon_path,
    parse_profile_text,
    probe_server,
    write_runtime_config,
)
from engine_helper import (
    helper_call,
    helper_task_exists,
    install_helper_elevated,
    ping_helper,
    request_install_helper,
    serve as serve_engine_helper,
    try_run_existing_task,
    wait_for_helper,
)
from i18n import t
from store import (
    APP_NAME,
    active_profile,
    add_bypass_exe,
    add_profile,
    apply_autostart,
    autostart_is_registered,
    get_language,
    load_settings,
    remove_bypass_exe,
    remove_profile,
    runtime_config_path,
    save_settings,
)
from ui import CascadeUI, paste_into_text

_NIM_ADD = 0
_NIM_DELETE = 2
_NIF_MESSAGE = 1
_NIF_ICON = 2
_NIF_TIP = 4
_WM_TRAY = 0x8001
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_LR_DEFAULTSIZE = 0x0040
_GWL_WNDPROC = -4
_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(
    _LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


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
        self.settings = load_settings()
        self.ui = CascadeUI(root, self)
        apply_window_icon(root)
        self.process = None
        self._busy = False
        self._run_id = 0
        self._after_disconnect = None
        self.ui.autostart_var.set(bool(self.settings.get("autostart", True)))
        self.ui.autoconnect_var.set(bool(self.settings.get("autoconnect", True)))
        self.ui.lan_direct_var.set(bool(self.settings.get("lan_direct", False)))
        if bool(self.settings.get("autostart", True)) != autostart_is_registered():
            apply_autostart(bool(self.settings.get("autostart", True)))
        self.refresh_list()
        self.refresh_bypass()
        self._probe_token = 0
        self._tray_added = False
        self._tray_hooked = False
        self._tray_hicon = None
        self._old_wndproc = None
        self._wndproc_ref = None
        self._in_tray = False
        if hasattr(self.ui, "minimize_on_close_var"):
            self.ui.minimize_on_close_var.set(bool(self.settings.get("minimize_on_close", False)))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(500, self._tick_probe)
        if self.settings.get("autoconnect") and active_profile(self.settings):
            root.after(400, self.connect)

    def on_minimize_on_close(self) -> None:
        self.settings["minimize_on_close"] = bool(self.ui.minimize_on_close_var.get())
        save_settings(self.settings)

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
        if self._busy or self.process is not None:
            self.root.after(4000, self._tick_probe)
            return
        item = active_profile(self.settings)
        if item is None:
            self.ui.set_reach_lamp(False, connecting=False)
            self.root.after(4000, self._tick_probe)
            return
        try:
            profile = parse_profile_text(str(item.get("body") or ""))
        except Exception:
            self.ui.set_reach_lamp(False, connecting=False)
            self.root.after(4000, self._tick_probe)
            return
        host, port = profile.host, profile.port

        def work() -> None:
            ok = probe_server(host, port)
            self.root.after(0, lambda: self._probe_done(token, ok))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(4000, self._tick_probe)

    def _probe_done(self, token: int, ok: bool) -> None:
        if token != self._probe_token:
            return
        if self._busy or self.process is not None:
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
        self.settings["active_id"] = pid
        save_settings(self.settings)
        self.refresh_list()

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

    def _reapply_if_connected(self) -> None:
        if self.process is None or self._busy:
            return
        self._after_disconnect = self.connect
        self.disconnect()

    def toggle_connection(self) -> None:
        if self._busy:
            return
        if self.process is not None:
            self.disconnect()
            return
        self.connect()

    def _ask_on_main(self, fn):
        box: list = []
        done = threading.Event()

        def run() -> None:
            try:
                box.append(fn())
            finally:
                done.set()

        self.root.after(0, run)
        done.wait()
        return box[0] if box else None

    def _scheduled_task_present(self) -> bool:
        return helper_task_exists()

    def _watch_gui(self) -> None:
        helper_call({"op": "watch", "pid": os.getpid()}, timeout=3.0, retry=False)

    def _ensure_helper(self) -> None:
        if ping_helper():
            self._watch_gui()
            return
        if try_run_existing_task():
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
        self._watch_gui()

    def _lamp_busy(self) -> None:
        self.ui.set_reach_lamp(False, connecting=True)

    def connect(self) -> None:
        if self._busy or self.process is not None:
            return
        item = active_profile(self.settings)
        if item is None:
            self.ui.info(t("add_config_first", get_language()))
            return
        if skip_live_tun():
            self.ui.info(t("skip_tun", get_language()))
            return
        self._busy = True
        self._run_id += 1
        run_id = self._run_id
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
        if state in {"starting", "dead", "unreachable"}:
            return state
        return "dead"

    def _notify_retry(self) -> None:
        self.root.after(0, self.ui.show_retry_notice)

    def _start_engine(self, cfg: Path) -> dict:
        return helper_call({"op": "start", "config": str(cfg)})

    def _wait_engine(self) -> dict:
        return helper_call({"op": "wait"}, timeout=45.0)

    def _stop_engine(self) -> None:
        helper_call({"op": "stop"}, timeout=8.0, retry=False)

    def _fresh_start(self, cfg: Path, run_id: int) -> dict:
        self._stop_engine()
        if run_id != self._run_id:
            return {"ok": False, "error": "cancelled"}
        reply = self._start_engine(cfg)
        state = self._reply_state(reply)
        if state == "ready":
            self._watch_gui()
            return reply
        if state == "starting":
            self._notify_retry()
            waited = self._wait_engine()
            if self._reply_state(waited) == "ready":
                self._watch_gui()
                return waited
            self._stop_engine()
            return waited
        self._stop_engine()
        return reply

    def _connect_start(self, cfg: Path, run_id: int) -> dict:
        reply = self._start_engine(cfg)
        state = self._reply_state(reply)
        if state == "ready":
            self._watch_gui()
            return reply
        if state == "unreachable":
            self._stop_engine()
            return reply
        if state == "starting":
            self._notify_retry()
            waited = self._wait_engine()
            if self._reply_state(waited) == "ready":
                self._watch_gui()
                return waited
            return self._fresh_start(cfg, run_id)
        return self._fresh_start(cfg, run_id)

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
            reply = self._connect_start(cfg, run_id)
            if run_id != self._run_id:
                self._stop_engine()
                return
            if self._reply_state(reply) != "ready":
                raise RuntimeError(str(reply.get("error") or "helper start failed"))
        except ConnectCancelled:
            engine_thread.join()
            self._stop_engine()
            self.root.after(0, lambda rid=run_id: self._connect_failed(None, rid))
            return
        except Exception as exc:
            engine_thread.join()
            self._stop_engine()
            self.root.after(0, lambda e=exc, rid=run_id: self._connect_failed(e, rid))
            return
        if run_id != self._run_id:
            self._stop_engine()
            return
        self.root.after(0, lambda rid=run_id: self._connect_ok(rid))

    def _connect_ok(self, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self.process = True
        self._busy = False
        self.ui.draw_connect("on")
        self.ui.set_reach_lamp(True, connecting=False)

    def _connect_failed(self, exc: Exception | None, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self._busy = False
        self.process = None
        self.ui.draw_connect("off")
        self.ui.set_reach_lamp(False, connecting=False)
        if exc is not None:
            self.ui.error(str(exc)[:400])

    def disconnect(self) -> None:
        self._run_id += 1
        run_id = self._run_id
        self.process = None
        self._busy = True
        if self._after_disconnect is None:
            self.ui.draw_connect("off")
        threading.Thread(target=self._disconnect_worker, args=(run_id,), daemon=True).start()

    def _disconnect_worker(self, run_id: int) -> None:
        helper_call({"op": "stop"}, timeout=15.0, retry=False)
        cfg = runtime_config_path()
        if cfg.is_file():
            try:
                cfg.unlink()
            except OSError:
                pass
        self.root.after(0, lambda rid=run_id: self._disconnect_done(rid))

    def _disconnect_done(self, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self.process = None
        self._busy = False
        self.ui.draw_connect("off")
        self.ui.set_reach_lamp(False, connecting=False)
        follow = self._after_disconnect
        self._after_disconnect = None
        if follow is not None:
            follow()

    def _tunnel_up(self) -> bool:
        return self.process is not None

    def on_close(self) -> None:
        if bool(self.settings.get("minimize_on_close", False)):
            self._go_to_tray()
            return
        choice = self.ui.ask_close_choice()
        if choice == "cancel":
            return
        if choice == "tray":
            self._go_to_tray()
            return
        if choice == "quit":
            self._quit_app()

    def _quit_app(self) -> None:
        if self._tunnel_up():
            if not self.ui.confirm_vpn_off():
                return
        self._request_stop_and_destroy()

    def _request_stop_and_destroy(self) -> None:
        self._probe_token += 1
        self._run_id += 1
        self.process = None
        threading.Thread(target=self._stop_engine, daemon=True).start()
        cfg = runtime_config_path()
        if cfg.is_file():
            try:
                cfg.unlink()
            except OSError:
                pass
        self._remove_tray()
        self._restore_wndproc()
        self.root.destroy()

    def _go_to_tray(self) -> None:
        if not self._add_tray():
            return
        self._in_tray = True
        self.root.withdraw()

    def _show_from_tray(self) -> None:
        self._in_tray = False
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._remove_tray()

    def _tray_menu(self) -> None:
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=t("nav_home", get_language()), command=self._show_from_tray)
        menu.add_command(label=t("close_quit", get_language()), command=self._quit_app)
        try:
            x = int(self.root.winfo_pointerx())
            y = int(self.root.winfo_pointery())
        except tk.TclError:
            x, y = 0, 0
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _toplevel_hwnd(self) -> int:
        self.root.update_idletasks()
        frame = self.root.wm_frame()
        if frame:
            return int(frame, 16)
        return int(self.root.winfo_id())

    def _set_window_long_ptr(self, hwnd: int, index: int, value: int) -> int:
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            fn = ctypes.windll.user32.SetWindowLongPtrW
        else:
            fn = ctypes.windll.user32.SetWindowLongW
        fn.restype = ctypes.c_void_p
        fn.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        return int(fn(hwnd, index, value) or 0)

    def _hook_tray_wndproc(self, hwnd: int) -> bool:
        if self._tray_hooked:
            return True

        def wndproc(h, msg, wparam, lparam):
            if msg == _WM_TRAY:
                notify = int(lparam) & 0xFFFF
                if notify in {_WM_LBUTTONUP, _WM_LBUTTONDBLCLK}:
                    self.root.after(0, self._show_from_tray)
                elif notify == _WM_RBUTTONUP:
                    self.root.after(0, self._tray_menu)
            call = ctypes.windll.user32.CallWindowProcW
            call.restype = _LRESULT
            call.argtypes = [
                ctypes.c_void_p,
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            ]
            return call(self._old_wndproc, h, msg, wparam, lparam)

        self._wndproc_ref = _WNDPROC(wndproc)
        previous = self._set_window_long_ptr(hwnd, _GWL_WNDPROC, ctypes.cast(self._wndproc_ref, ctypes.c_void_p).value)
        if not previous:
            self._wndproc_ref = None
            return False
        self._old_wndproc = previous
        self._tray_hooked = True
        return True

    def _restore_wndproc(self) -> None:
        if not self._tray_hooked or not self._old_wndproc:
            return
        try:
            hwnd = self._toplevel_hwnd()
            self._set_window_long_ptr(hwnd, _GWL_WNDPROC, self._old_wndproc)
        except (tk.TclError, OSError, ValueError):
            pass
        self._tray_hooked = False
        self._old_wndproc = None
        self._wndproc_ref = None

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
        hwnd = self._toplevel_hwnd()
        if action == _NIM_ADD and not self._hook_tray_wndproc(hwnd):
            return False
        data = _NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        data.hWnd = hwnd
        data.uID = 1
        data.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
        data.uCallbackMessage = _WM_TRAY
        data.hIcon = self._load_tray_icon()
        tip = APP_NAME
        data.szTip = tip[:127]
        ok = bool(ctypes.windll.shell32.Shell_NotifyIconW(action, ctypes.byref(data)))
        return ok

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
    expected_title = f"DarkM cascade-client  ver. {version.APP_VERSION}"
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
    if not autostart_is_registered():
        root.destroy()
        print("selftest autostart not registered")
        return 1
    ensure_engine()
    if icon_path() is None:
        root.destroy()
        print("selftest icon missing")
        return 1
    from tempfile import TemporaryDirectory

    from engine import VlessProfile, build_singbox_config, process_names, write_runtime_config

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
    if "--engine-helper" in sys.argv:
        return serve_engine_helper()
    if "--install-helper" in sys.argv:
        return install_helper_elevated()
    if "--selftest" in sys.argv:
        return run_selftest()
    enable_taskbar_icon()
    root = tk.Tk()
    Controller(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
