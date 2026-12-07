"""GUI selftest. Run: py -3 app.py --selftest  or  py -3 selftest.py"""

from __future__ import annotations

import os
import sys
import time
import tkinter as tk
import winreg
from pathlib import Path
from tempfile import TemporaryDirectory

_SELFTEST_KEEP: TemporaryDirectory | None = None
_AUTOSTART_MEM = {"cmd": "", "approved": None}


def _is_selftest_run() -> bool:
    if "--selftest" in sys.argv:
        return True
    argv0 = Path(sys.argv[0]).name.casefold() if sys.argv else ""
    return argv0 == "selftest.py"


def _real_settings_path() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(root) / "CascadeClient" / "settings.json"


def _run_key_snapshot() -> tuple[object, int] | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            value, kind = winreg.QueryValueEx(key, "CascadeClient")
    except OSError:
        return None
    return (value, int(kind))


def _settings_mtime() -> float | None:
    path = _real_settings_path()
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _stub_apply_autostart(enabled: bool) -> None:
    if enabled:
        store_mod = sys.modules["store"]
        _AUTOSTART_MEM["cmd"] = store_mod.launch_command()
        _AUTOSTART_MEM["approved"] = 0x02
        return
    _AUTOSTART_MEM["cmd"] = ""
    _AUTOSTART_MEM["approved"] = None


def _stub_set_run_command(command: str) -> None:
    _AUTOSTART_MEM["cmd"] = command


def _install_autostart_stubs() -> None:
    import store as store_mod

    store_mod.apply_autostart = _stub_apply_autostart
    store_mod.set_autostart_run_command = _stub_set_run_command
    store_mod.autostart_is_registered = lambda: bool(_AUTOSTART_MEM["cmd"])
    store_mod.autostart_is_approved = lambda: _AUTOSTART_MEM["approved"] == 0x02
    store_mod.autostart_approved_first_byte = lambda: _AUTOSTART_MEM["approved"]
    store_mod.autostart_run_command = lambda: str(_AUTOSTART_MEM["cmd"] or "")
    targets = [store_mod, sys.modules.get("app"), sys.modules.get(__name__)]
    names = (
        "apply_autostart",
        "set_autostart_run_command",
        "autostart_is_registered",
        "autostart_is_approved",
        "autostart_approved_first_byte",
        "autostart_run_command",
    )
    for mod in targets:
        if mod is None:
            continue
        for name in names:
            if hasattr(mod, name):
                setattr(mod, name, getattr(store_mod, name))


def _prepare_selftest_isolation() -> None:
    global _SELFTEST_KEEP
    os.environ["CASCADE_SKIP_TUN"] = "1"
    if not os.environ.get("CASCADE_DATA_DIR", "").strip():
        _SELFTEST_KEEP = TemporaryDirectory(prefix="cascade-selftest-")
        os.environ["CASCADE_DATA_DIR"] = _SELFTEST_KEEP.name
    _install_autostart_stubs()


if _is_selftest_run():
    _prepare_selftest_isolation()

from connection import ConnState
from engine import (
    VlessProfile,
    build_singbox_config,
    check_config,
    ensure_engine,
    icon_path,
    parse_profile_text,
    process_names,
    write_runtime_config,
)
from i18n import t
from store import (
    APP_NAME,
    autostart_is_approved,
    autostart_is_registered,
    autostart_run_command,
    get_language,
    launch_command,
)
from ui import paste_into_text
import version
from app import (
    CONNECT_CANCEL_LOCK_SEC,
    Controller,
    _WM_LBUTTONDBLCLK,
    _WM_LBUTTONUP,
    _WM_TRAY,
    enable_taskbar_icon,
)


def run_selftest() -> int:
    _prepare_selftest_isolation()
    settings_mtime_before = _settings_mtime()
    run_before = _run_key_snapshot()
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
    app.conn = ConnState.CONNECTED
    disc = [label for label, _cmd in app._tray_menu_spec()]
    app.process = None
    app.conn = ConnState.DISCONNECTED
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
    if _settings_mtime() != settings_mtime_before:
        print("selftest touched real settings")
        return 1
    if _run_key_snapshot() != run_before:
        print("selftest touched HKCU Run")
        return 1
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_selftest())
