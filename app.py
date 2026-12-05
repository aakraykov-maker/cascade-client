"""Personal Windows client for this cascade. Looks like Amnezia; speaks plain VLESS."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path

import tkinter as tk

import version
from engine import (
    ProfileError,
    check_config,
    ensure_engine,
    icon_path,
    parse_profile_text,
    start_engine,
    write_runtime_config,
)
from i18n import t
from store import (
    active_profile,
    add_bypass_exe,
    add_profile,
    apply_autostart,
    autostart_is_registered,
    get_language,
    load_settings,
    remove_bypass_exe,
    runtime_config_path,
    save_settings,
)
from ui import CascadeUI, paste_into_text


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def relaunch_as_admin() -> None:
    if getattr(sys, "frozen", False):
        params = " ".join(f'"{a}"' for a in sys.argv[1:])
        ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
        return
    script = str(Path(__file__).resolve())
    ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f'"{script}"', None, 1)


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
        self.ui.autostart_var.set(bool(self.settings.get("autostart", True)))
        self.ui.autoconnect_var.set(bool(self.settings.get("autoconnect", True)))
        if bool(self.settings.get("autostart", True)) != autostart_is_registered():
            apply_autostart(bool(self.settings.get("autostart", True)))
        self.refresh_list()
        self.refresh_bypass()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if self.settings.get("autoconnect") and active_profile(self.settings):
            root.after(400, self.connect)

    def refresh_list(self) -> None:
        self.ui.render_profiles(self.settings.get("profiles") or [], self.settings.get("active_id") or "")

    def refresh_bypass(self) -> None:
        self.ui.render_bypass(self.settings.get("bypass_exes") or [])

    def on_autostart(self) -> None:
        enabled = bool(self.ui.autostart_var.get())
        self.settings["autostart"] = enabled
        save_settings(self.settings)
        apply_autostart(enabled)

    def on_autoconnect(self) -> None:
        self.settings["autoconnect"] = bool(self.ui.autoconnect_var.get())
        save_settings(self.settings)

    def select_profile(self, pid: str) -> None:
        self.settings["active_id"] = pid
        save_settings(self.settings)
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
        self.disconnect()
        self.connect()

    def toggle_connection(self) -> None:
        if self.process is not None:
            self.disconnect()
            return
        self.connect()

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
        if not is_admin():
            if self.ui.ask_yes(t("tun_admin", get_language())):
                relaunch_as_admin()
                self.root.destroy()
            return
        self._busy = True
        bypass = list(self.settings.get("bypass_exes") or [])
        threading.Thread(target=self._connect_worker, args=(item, bypass), daemon=True).start()

    def _connect_worker(self, item: dict, bypass: list[str]) -> None:
        try:
            profile = parse_profile_text(str(item.get("body") or ""))
            ensure_engine()
            cfg = runtime_config_path()
            write_runtime_config(profile, cfg, bypass)
            check_config(cfg)
            proc = start_engine(cfg)
        except Exception as exc:
            self.root.after(0, lambda: self._connect_failed(exc))
            return
        self.process = proc
        self.root.after(0, lambda: self.ui.draw_connect(True))
        self._busy = False
        threading.Thread(target=self._watch, args=(proc,), daemon=True).start()

    def _connect_failed(self, exc: Exception) -> None:
        self._busy = False
        self.process = None
        self.ui.draw_connect(False)
        self.ui.error(str(exc)[:400])

    def _watch(self, proc) -> None:
        proc.wait()
        self.root.after(0, self._engine_stopped)

    def _engine_stopped(self) -> None:
        if self.process is None:
            return
        self.process = None
        self.ui.draw_connect(False)

    def disconnect(self) -> None:
        proc = self.process
        self.process = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        cfg = runtime_config_path()
        if cfg.is_file():
            try:
                cfg.unlink()
            except OSError:
                pass
        self.ui.draw_connect(False)

    def on_close(self) -> None:
        self.disconnect()
        self.root.destroy()


def run_selftest() -> int:
    enable_taskbar_icon()
    fake = (
        "vless://11111111-2222-3333-4444-555555555555@5.128.193.178:41821"
        "?encryption=none&security=none&type=tcp#selftest"
    )
    parse_profile_text(fake)
    try:
        parse_profile_text(
            "vless://11111111-2222-3333-4444-555555555555@192.168.1.45:41821"
            "?encryption=none&security=none&type=tcp#lan"
        )
        print("selftest failed: lan host accepted")
        return 1
    except ProfileError:
        pass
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
        host="5.128.193.178",
        port=41821,
        uuid="11111111-2222-3333-4444-555555555555",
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
    if "--selftest" in sys.argv:
        return run_selftest()
    enable_taskbar_icon()
    root = tk.Tk()
    Controller(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
