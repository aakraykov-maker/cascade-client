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
    probe_server,
    write_runtime_config,
)
from engine_helper import (
    helper_call,
    install_helper_elevated,
    ping_helper,
    request_install_helper,
    serve as serve_engine_helper,
    try_run_existing_task,
    wait_for_helper,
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
    remove_profile,
    runtime_config_path,
    save_settings,
)
from ui import CascadeUI, paste_into_text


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
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(500, self._tick_probe)
        if self.settings.get("autoconnect") and active_profile(self.settings):
            root.after(400, self.connect)

    def refresh_list(self) -> None:
        self.ui.render_profiles(self.settings.get("profiles") or [], self.settings.get("active_id") or "")

    def refresh_bypass(self) -> None:
        self.ui.render_bypass(self.settings.get("bypass_exes") or [])

    def _tick_probe(self) -> None:
        self._probe_token += 1
        token = self._probe_token
        if self._busy or self.process is not None:
            self.root.after(4000, self._tick_probe)
            return
        item = active_profile(self.settings)
        if item is None:
            self.ui.set_reach_lamp(False)
            self.root.after(4000, self._tick_probe)
            return
        try:
            profile = parse_profile_text(str(item.get("body") or ""))
        except Exception:
            self.ui.set_reach_lamp(False)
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
        self.ui.set_reach_lamp(ok)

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

    def _ensure_helper(self) -> None:
        if ping_helper():
            return
        if try_run_existing_task():
            return
        accepted = self._ask_on_main(lambda: self.ui.ask_yes(t("tun_admin", get_language())))
        if not accepted:
            raise ConnectCancelled()
        request_install_helper()
        if not wait_for_helper():
            raise RuntimeError(t("tun_helper_failed", get_language()))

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
        bypass = list(self.settings.get("bypass_exes") or [])
        lan_direct = bool(self.settings.get("lan_direct", False))
        threading.Thread(
            target=self._connect_worker,
            args=(item, bypass, lan_direct, run_id),
            daemon=True,
        ).start()

    def _connect_worker(
        self, item: dict, bypass: list[str], lan_direct: bool, run_id: int
    ) -> None:
        try:
            self._ensure_helper()
            if run_id != self._run_id:
                return
            profile = parse_profile_text(str(item.get("body") or ""))
            ensure_engine()
            cfg = runtime_config_path()
            write_runtime_config(
                profile, cfg, bypass, steal_default=False, lan_direct=lan_direct
            )
            check_config(cfg)
            reply = helper_call({"op": "start", "config": str(cfg)})
            if not reply.get("ok"):
                raise RuntimeError(str(reply.get("error") or "helper start failed"))
        except ConnectCancelled:
            helper_call({"op": "stop"}, timeout=8.0, retry=False)
            self.root.after(0, lambda rid=run_id: self._connect_failed(None, rid))
            return
        except Exception as exc:
            helper_call({"op": "stop"}, timeout=8.0, retry=False)
            self.root.after(0, lambda e=exc, rid=run_id: self._connect_failed(e, rid))
            return
        if run_id != self._run_id:
            helper_call({"op": "stop"}, timeout=8.0, retry=False)
            return
        self.root.after(0, lambda rid=run_id: self._connect_ok(rid))

    def _connect_ok(self, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self.process = True
        self._busy = False
        self.ui.draw_connect("on")

    def _connect_failed(self, exc: Exception | None, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self._busy = False
        self.process = None
        self.ui.draw_connect("off")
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
        follow = self._after_disconnect
        self._after_disconnect = None
        if follow is not None:
            follow()

    def on_close(self) -> None:
        self._probe_token += 1
        self._run_id += 1
        helper_call({"op": "stop"}, timeout=2.0, retry=False)
        cfg = runtime_config_path()
        if cfg.is_file():
            try:
                cfg.unlink()
            except OSError:
                pass
        self.root.destroy()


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
