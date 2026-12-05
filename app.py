"""Personal Windows client for this cascade. Looks like Amnezia; speaks plain VLESS."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path

import tkinter as tk

from engine import (
    ProfileError,
    check_config,
    ensure_engine,
    parse_profile_file,
    parse_profile_text,
    start_engine,
    write_runtime_config,
)
from store import (
    add_profile,
    apply_autostart,
    autostart_is_registered,
    load_settings,
    runtime_config_path,
    save_settings,
    active_profile,
)
from ui import CascadeUI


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


class Controller:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.settings = load_settings()
        self.ui = CascadeUI(root, self)
        self.process = None
        self._busy = False
        self.ui.autostart_var.set(bool(self.settings.get("autostart", True)))
        self.ui.autoconnect_var.set(bool(self.settings.get("autoconnect", True)))
        if bool(self.settings.get("autostart", True)) != autostart_is_registered():
            apply_autostart(bool(self.settings.get("autostart", True)))
        self.refresh_list()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if self.settings.get("autoconnect") and active_profile(self.settings):
            root.after(400, self.connect)

    def refresh_list(self) -> None:
        self.ui.render_profiles(self.settings.get("profiles") or [], self.settings.get("active_id") or "")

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

    def import_file(self) -> None:
        path = self.ui.ask_file()
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8")
            profile = parse_profile_text(text)
        except (OSError, ProfileError) as exc:
            self.ui.error(str(exc))
            return
        add_profile(self.settings, profile.remark, text.strip())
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
            self.ui.info("Сначала добавьте конфигурацию.")
            return
        if skip_live_tun():
            self.ui.info("Подключение Tun на этом запуске пропущено.")
            return
        if not is_admin():
            if self.ui.ask_yes("Для Tun нужны права администратора. Перезапустить Каскад?"):
                relaunch_as_admin()
                self.root.destroy()
            return
        self._busy = True
        threading.Thread(target=self._connect_worker, args=(item,), daemon=True).start()

    def _connect_worker(self, item: dict) -> None:
        try:
            profile = parse_profile_text(str(item.get("body") or ""))
            ensure_engine()
            cfg = runtime_config_path()
            write_runtime_config(profile, cfg)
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
    if root.title() != "Каскад":
        root.destroy()
        print("selftest window mismatch")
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
    from tempfile import TemporaryDirectory

    from engine import VlessProfile, write_runtime_config

    with TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "run.json"
        write_runtime_config(
            VlessProfile(
                host="5.128.193.178",
                port=41821,
                uuid="11111111-2222-3333-4444-555555555555",
                remark="selftest",
            ),
            cfg,
        )
        check_config(cfg)
    root.destroy()
    print("selftest ok")
    return 0


def main() -> int:
    if "--selftest" in sys.argv:
        return run_selftest()
    root = tk.Tk()
    Controller(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
