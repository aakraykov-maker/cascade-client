"""Amnezia-like dark UI for this cascade. Russian labels. No key dump."""

from __future__ import annotations

import ctypes
import math
import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import update as update_mod
import version
from client_log import gui_logger, write_report_zip
from connection import format_session_line, format_speed_line
from i18n import t as i18n_t
from store import APP_NAME, active_profile, allows_test_update, get_language, set_language


def t(key: str) -> str:
    return i18n_t(key, get_language())


def version_text() -> str:
    return f"ver. {version.APP_VERSION}"


def hide_connect_spinner(*, lock_active: bool, hovering: bool) -> bool:
    """During the connect lock, hover shows only the lock; leave restores the spinner."""
    return bool(lock_active) and bool(hovering)

BG = "#0c1016"
VK_V = 86
VK_APPS = 93
CONTROL_MASK = 0x4
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010


def disable_always_on_top(window: tk.Misc) -> None:
    try:
        window.attributes("-topmost", False)
    except tk.TclError:
        pass
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        frame = window.wm_frame()
        hwnd = int(frame, 16) if frame else int(window.winfo_id())
    except (tk.TclError, ValueError, TypeError):
        return
    ctypes.windll.user32.SetWindowPos(
        hwnd,
        HWND_NOTOPMOST,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )


def read_clipboard(widget: tk.Misc) -> str:
    try:
        text = widget.clipboard_get()
        if text:
            return text
    except tk.TclError:
        pass
    try:
        text = widget.selection_get(selection="CLIPBOARD")
        if text:
            return text
    except tk.TclError:
        pass
    if sys.platform == "win32":
        return _win_clipboard_text()
    return ""


def _win_clipboard_text() -> str:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    cf_unicode = 13
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(cf_unicode)
        if not handle:
            return ""
        locked = kernel32.GlobalLock(handle)
        if not locked:
            return ""
        try:
            return ctypes.wstring_at(locked)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def paste_into_text(widget: tk.Text, _event: tk.Event | None = None) -> str:
    data = read_clipboard(widget)
    if data:
        if widget.tag_ranges("sel"):
            widget.delete("sel.first", "sel.last")
        widget.insert("insert", data)
        widget.see("insert")
    return "break"


def enable_text_paste(widget: tk.Text) -> None:
    menu = tk.Menu(widget, tearoff=0, bg=CARD, fg=TEXT, activebackground="#1a3344", activeforeground=CYAN)
    menu.add_command(label=t("paste"), command=lambda: paste_into_text(widget))

    def on_paste(_event: tk.Event | None = None) -> str:
        return paste_into_text(widget, _event)

    def post_menu(event: tk.Event) -> str:
        widget.focus_set()
        x = int(getattr(event, "x_root", 0) or 0)
        y = int(getattr(event, "y_root", 0) or 0)
        if x <= 0 and y <= 0:
            x = widget.winfo_rootx() + max(8, widget.winfo_width() // 4)
            y = widget.winfo_rooty() + max(8, widget.winfo_height() // 2)
        top = widget.winfo_toplevel()
        grab_holder = top.grab_current()
        restore_id: str | None = None

        def restore(_event: tk.Event | None = None) -> None:
            nonlocal restore_id
            if restore_id is not None:
                try:
                    menu.unbind("<Unmap>", restore_id)
                except tk.TclError:
                    pass
                restore_id = None
            if grab_holder is not None:
                try:
                    grab_holder.grab_set()
                except tk.TclError:
                    pass

        if grab_holder is not None:
            try:
                grab_holder.grab_release()
            except tk.TclError:
                pass
        restore_id = menu.bind("<Unmap>", restore)
        menu.post(x, y)
        return "break"

    def on_key(event: tk.Event) -> str | None:
        state = int(getattr(event, "state", 0) or 0)
        keycode = int(getattr(event, "keycode", 0) or 0)
        if keycode == VK_APPS:
            return post_menu(event)
        if keycode == VK_V and state & CONTROL_MASK:
            return paste_into_text(widget, event)
        return None

    widget.bind("<<Paste>>", on_paste)
    widget.bind("<Control-v>", on_paste)
    widget.bind("<Control-V>", on_paste)
    widget.bind("<Shift-Insert>", on_paste)
    widget.bind("<KeyPress>", on_key)
    widget.bind("<Button-3>", post_menu)
    widget.bind("<App>", post_menu)
    widget.bind("<Menu>", post_menu)
    top = widget.winfo_toplevel()

    def on_top_key(event: tk.Event) -> str | None:
        return on_key(event)

    def on_top_button3(event: tk.Event) -> str | None:
        try:
            hit = widget.winfo_containing(event.x_root, event.y_root)
        except tk.TclError:
            hit = None
        if hit is widget:
            return post_menu(event)
        return None

    top.bind("<KeyPress>", on_top_key)
    top.bind("<Control-v>", on_paste)
    top.bind("<Control-V>", on_paste)
    top.bind("<Shift-Insert>", on_paste)
    top.bind("<Button-3>", on_top_button3)
    top.bind("<App>", post_menu)
    top.bind("<Menu>", post_menu)


def bind_bypass_entry_paste(widget: tk.Entry, on_paste) -> None:
    """Add pasted text from this Entry only. Do not bind the toplevel."""
    menu = tk.Menu(
        widget, tearoff=0, bg=CARD, fg=TEXT, activebackground="#1a3344", activeforeground=CYAN
    )

    def perform(_event: tk.Event | None = None) -> str:
        if getattr(widget, "_bypass_paste_seen", False):
            return "break"
        widget._bypass_paste_seen = True

        def finish() -> None:
            try:
                on_paste()
            finally:
                widget._bypass_paste_seen = False

        try:
            widget.after_idle(finish)
        except tk.TclError:
            widget._bypass_paste_seen = False
        return "break"

    menu.add_command(label=t("paste"), command=lambda: perform(None))

    def post_menu(event: tk.Event) -> str:
        widget.focus_set()
        x = int(getattr(event, "x_root", 0) or 0)
        y = int(getattr(event, "y_root", 0) or 0)
        if x <= 0 and y <= 0:
            x = widget.winfo_rootx() + 8
            y = widget.winfo_rooty() + max(8, widget.winfo_height())
        try:
            menu.post(x, y)
        except tk.TclError:
            pass
        return "break"

    def on_key(event: tk.Event) -> str | None:
        state = int(getattr(event, "state", 0) or 0)
        keycode = int(getattr(event, "keycode", 0) or 0)
        if keycode == VK_APPS:
            return post_menu(event)
        if keycode == VK_V and state & CONTROL_MASK:
            return perform(event)
        return None

    def on_shift_insert(event: tk.Event) -> str:
        return perform(event)

    widget.bind("<KeyPress>", on_key)
    widget.bind("<Shift-Insert>", on_shift_insert)
    widget.bind("<<Paste>>", perform)
    widget.bind("<Control-v>", perform)
    widget.bind("<Control-V>", perform)
    widget.bind("<Button-3>", post_menu)
    widget.bind("<App>", post_menu)
    widget.bind("<Menu>", post_menu)
    widget._bypass_paste_menu = menu
    widget._bypass_on_key = on_key
    widget._bypass_on_shift_insert = on_shift_insert


CARD = "#141a22"
LINE = "#1e2a38"
TEXT = "#e8eef6"
MUTED = "#7b8aa0"
CYAN = "#00e5ff"
CYAN_DIM = "#1494b8"
BLUE = "#3d8bfd"
LAMP_OK = "#3ecf8e"
LAMP_BAD = "#e05c5c"
LAMP_WAIT = "#c9a227"
OFF = "#2a3440"
KNOB = "#f4fbff"
ACCENT_FG = "#061018"
RADIUS = 14
CARD_LINE = "#1a3344"
UPDATE_FULL_WINDOW_MARK = "cascade-update-full-window"


class Switch(tk.Canvas):
    def __init__(self, master, variable: tk.BooleanVar, command=None, **kwargs) -> None:
        super().__init__(master, width=52, height=30, bg=CARD, highlightthickness=0, **kwargs)
        self.variable = variable
        self.command = command
        self.bind("<Button-1>", self._toggle)
        variable.trace_add("write", lambda *_: self.redraw())
        self.redraw()

    def _toggle(self, _event=None) -> None:
        self.variable.set(not self.variable.get())
        if self.command:
            self.command()

    def redraw(self) -> None:
        self.delete("all")
        on = bool(self.variable.get())
        fill = CYAN if on else OFF
        self.create_oval(2, 2, 28, 28, fill=fill, outline="")
        self.create_oval(24, 2, 50, 28, fill=fill, outline="")
        self.create_rectangle(15, 2, 37, 28, fill=fill, outline="")
        cx = 37 if on else 15
        self.create_oval(cx - 11, 4, cx + 11, 26, fill=KNOB, outline="")


def _poly_round(canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, r: int, **kwargs):
    points = (
        x1 + r,
        y1,
        x2 - r,
        y1,
        x2,
        y1,
        x2,
        y1 + r,
        x2,
        y2 - r,
        x2,
        y2,
        x2 - r,
        y2,
        x1 + r,
        y2,
        x1,
        y2,
        x1,
        y2 - r,
        x1,
        y1 + r,
        x1,
        y1,
        x1 + r,
        y1,
    )
    return canvas.create_polygon(points, smooth=True, splinesteps=12, **kwargs)


class SoftCard(tk.Frame):
    def __init__(
        self,
        master,
        radius: int = RADIUS,
        fill: str = CARD,
        outline: str = CARD_LINE,
        **kwargs,
    ) -> None:
        outer = str(kwargs.pop("bg", master.cget("bg") if isinstance(master, tk.Misc) else BG))
        super().__init__(master, bg=outer, highlightthickness=0, bd=0, **kwargs)
        self._radius = radius
        self._fill = fill
        self._outline = outline
        self._canvas = tk.Canvas(self, bg=outer, highlightthickness=0, bd=0)
        self._canvas.place(x=0, y=0, relwidth=1, relheight=1)
        pad = max(8, radius // 2)
        self.inner = tk.Frame(self, bg=fill, highlightthickness=0, bd=0)
        self.inner.pack(fill="both", expand=True, padx=pad, pady=pad)
        self.bind("<Configure>", self._redraw)

    def _redraw(self, _event=None) -> None:
        width = max(self.winfo_width(), 2)
        height = max(self.winfo_height(), 2)
        self._canvas.delete("all")
        _poly_round(
            self._canvas,
            1,
            1,
            width - 2,
            height - 2,
            self._radius,
            fill=self._fill,
            outline=self._outline,
        )


class CascadeUI:
    def __init__(self, root: tk.Tk, controller) -> None:
        self.root = root
        self.controller = controller
        self.page = "home"
        self._settings_section = "home"
        self._connected = False
        self._connect_state = "off"
        self._connect_pulse = 0
        self._connect_anim = 0
        self._connect_hover = False
        self._update_checked = False
        self._update_progress_anim = 0
        self._lamp_ok = False
        root.title(f"{APP_NAME}  {version_text()}")
        root.geometry("420x800")
        root.configure(bg=BG)
        root.resizable(False, False)
        disable_always_on_top(root)
        root.bind("<Map>", lambda _event: disable_always_on_top(root))
        self._build()
        if "--selftest" not in sys.argv:
            root.after(2500, self._check_update_on_startup)

    def _build(self) -> None:
        self.header = tk.Frame(self.root, bg=BG)
        self.header.pack(fill="x", pady=(18, 0))
        tk.Label(
            self.header,
            text=APP_NAME,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 20),
        ).pack()
        accent = tk.Canvas(self.header, width=56, height=4, bg=BG, highlightthickness=0)
        accent.pack(pady=(6, 4))
        accent.create_rectangle(0, 0, 56, 4, fill=CYAN, outline="")
        self.subtitle = tk.Label(
            self.header,
            text=t("subtitle"),
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
        )
        self.subtitle.pack()
        self.version_lbl = tk.Label(
            self.header,
            text=version_text(),
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        )
        self.version_lbl.pack(pady=(2, 0))

        nav_wrap = tk.Frame(self.root, bg=LINE)
        nav_wrap.pack(fill="x", side="bottom")
        tk.Frame(nav_wrap, bg=CYAN_DIM, height=1).pack(fill="x")
        nav = tk.Frame(nav_wrap, bg=CARD, height=64)
        nav.pack(fill="x")
        nav.pack_propagate(False)
        self.nav_home = tk.Button(
            nav,
            text=t("nav_home"),
            command=lambda: self.show("home"),
            bg=CARD,
            fg=TEXT,
            bd=0,
            font=("Segoe UI", 11),
            activebackground=CARD,
            activeforeground=CYAN,
            cursor="hand2",
        )
        self.nav_settings = tk.Button(
            nav,
            text=t("nav_settings"),
            command=self._open_settings,
            bg=CARD,
            fg=MUTED,
            bd=0,
            font=("Segoe UI", 11),
            activebackground=CARD,
            activeforeground=CYAN,
            cursor="hand2",
        )
        self.nav_home.pack(side="left", expand=True, fill="both")
        self.nav_settings.pack(side="left", expand=True, fill="both")

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=20, pady=8)
        self.home = tk.Frame(self.body, bg=BG)
        self.settings = tk.Frame(self.body, bg=BG)
        self._build_home()
        self._build_settings()
        self.show("home")

    def _on_language(self) -> None:
        set_language("en" if bool(self.english_var.get()) else "ru")
        self.rebuild()

    def _install_dir(self) -> Path:
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve().parent
        root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
        return root / "Programs" / "Cascade"

    def _check_update_on_startup(self) -> None:
        if self._update_checked:
            return
        self._run_update_check(manual=False)

    def _on_check_updates(self) -> None:
        self._run_update_check(manual=True)

    def _on_save_report(self) -> None:
        chosen = filedialog.asksaveasfilename(
            parent=self.root,
            title=t("save_report"),
            defaultextension=".zip",
            filetypes=[("ZIP", "*.zip")],
            initialfile="cascade-report.zip",
        )
        if not chosen:
            return
        try:
            write_report_zip(Path(chosen))
        except OSError:
            gui_logger().exception("save report failed")
            self.info(t("save_report_failed"))
            return
        self.info(t("save_report_done"))

    def _post(self, callback) -> None:
        post = getattr(self.controller, "_post_ui", None)
        if post is not None:
            post(callback)
            return
        self.root.after(0, callback)

    def set_detail(self, text: str, *, kind: str = "") -> None:
        label = getattr(self, "detail_label", None)
        if label is None:
            return
        self.detail_var.set(text)
        if kind == "error":
            color = LAMP_BAD
        elif kind == "ok":
            color = LAMP_OK
        else:
            color = MUTED
        label.configure(fg=color)

    def set_traffic(self, speed: str, session: str) -> None:
        if getattr(self, "speed_var", None) is None:
            return
        self.speed_var.set(speed)
        self.session_var.set(session)

    def _run_update_check(self, manual: bool) -> None:
        def work() -> None:
            offer = None
            failed = False
            try:
                settings = getattr(self.controller, "settings", None)
                profile = active_profile(settings) if isinstance(settings, dict) else None
                status = update_mod.check_for_update_status(
                    version.APP_VERSION,
                    allow_test=allows_test_update(profile),
                )
                offer = status.offer
                failed = bool(status.failed)
            except Exception:
                gui_logger().exception("update check failed")
                failed = True
            self._post(lambda o=offer, f=failed, m=manual: self._finish_update_check(o, f, m))

        threading.Thread(target=work, daemon=True).start()

    def _finish_update_check(self, offer: object, failed: bool, manual: bool) -> None:
        if offer is None:
            if not manual:
                self._update_checked = True
                return
            if failed:
                self.info(t("update_check_failed"))
            else:
                self.info(t("update_none"))
            return
        try:
            accepted = self._ask_update_offer(offer)
        except tk.TclError:
            if not manual:
                self.root.after(800, self._check_update_on_startup)
            return
        if not manual:
            self._update_checked = True
        if not accepted:
            return
        self._begin_update_apply(offer, manual)

    def _begin_update_apply(self, offer: object, manual: bool) -> None:
        self._show_update_progress("download", 0, 0)

        def work() -> None:
            try:
                def on_stage(name: str, done: int, total: int) -> None:
                    def tick(n=name, d=done, t=total) -> None:
                        self._show_update_progress(n, d, t)
                        if n == "restart":
                            self._update_apply_takeover()

                    self._post(tick)

                settings = getattr(self.controller, "settings", None)
                profile = active_profile(settings) if isinstance(settings, dict) else None
                update_mod.apply_update(
                    offer,
                    self._install_dir(),
                    on_stage=on_stage,
                    allow_test=allows_test_update(profile),
                )
            except Exception:
                gui_logger().exception("update apply failed")
                self._post(lambda: self._update_apply_failed(manual))

        threading.Thread(target=work, daemon=True).start()

    def _update_apply_failed(self, manual: bool) -> None:
        self._hide_update_progress()
        if manual:
            self.info(t("update_check_failed"))

    def _update_apply_takeover(self) -> None:
        self._show_update_progress("restart", 0, 0)
        if hasattr(self.controller, "_request_stop_and_destroy"):
            self.controller._request_stop_and_destroy()

    def _show_update_progress(self, stage: str, done: int, total: int) -> None:
        labels = {
            "download": t("update_stage_download"),
            "verify": t("update_stage_verify"),
            "install": t("update_stage_install"),
            "restart": t("update_stage_restart"),
        }
        text = labels.get(stage, t("update_stage_download"))
        overlay = getattr(self, "_update_overlay", None)
        if overlay is None or not overlay.winfo_exists():
            overlay = tk.Frame(self.root, bg=BG, name="update_full_window")
            overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
            overlay.lift()
            inner = tk.Frame(overlay, bg=BG)
            inner.pack(fill="both", expand=True, padx=28, pady=40)
            tk.Label(
                inner,
                text=t("update_title"),
                bg=BG,
                fg=TEXT,
                font=("Segoe UI Semibold", 20),
            ).pack(anchor="w", pady=(8, 4))
            tk.Label(
                inner,
                text=UPDATE_FULL_WINDOW_MARK,
                bg=BG,
                fg=BG,
                font=("Segoe UI", 1),
            ).pack()
            self._update_stage_var = tk.StringVar(value=text)
            tk.Label(
                inner,
                textvariable=self._update_stage_var,
                bg=BG,
                fg=CYAN,
                font=("Segoe UI Semibold", 15),
                wraplength=360,
                justify="left",
                anchor="w",
            ).pack(fill="x", pady=(28, 16))
            bar = tk.Canvas(inner, height=16, bg=BG, highlightthickness=0)
            bar.pack(fill="x", pady=(0, 28))
            steps = tk.Frame(inner, bg=BG)
            steps.pack(fill="x")
            self._update_step_labels = {}
            for key in ("download", "verify", "install", "restart"):
                lbl = tk.Label(
                    steps,
                    text=labels[key],
                    bg=BG,
                    fg=MUTED,
                    font=("Segoe UI", 10),
                    wraplength=80,
                    justify="left",
                    anchor="w",
                )
                lbl.pack(side="left", expand=True, fill="x")
                self._update_step_labels[key] = lbl
            self._update_overlay = overlay
            self._update_bar = bar
            self._update_progress_anim += 1
            token = self._update_progress_anim
            self.root.after(40, lambda: self._tick_update_bar(token))
        self._update_stage_var.set(text)
        self._update_stage = stage
        self._update_done = max(0, int(done))
        self._update_total = max(0, int(total))
        for key, lbl in getattr(self, "_update_step_labels", {}).items():
            lbl.configure(fg=CYAN if key == stage else MUTED)
        self._paint_update_bar()

    def _hide_update_progress(self) -> None:
        self._update_progress_anim += 1
        overlay = getattr(self, "_update_overlay", None)
        self._update_overlay = None
        self._update_bar = None
        if overlay is not None:
            try:
                overlay.destroy()
            except tk.TclError:
                pass

    def _tick_update_bar(self, token: int) -> None:
        if token != self._update_progress_anim:
            return
        if getattr(self, "_update_overlay", None) is None:
            return
        self._update_pulse = getattr(self, "_update_pulse", 0) + 1
        self._paint_update_bar()
        self.root.after(40, lambda: self._tick_update_bar(token))

    def _paint_update_bar(self) -> None:
        bar = getattr(self, "_update_bar", None)
        if bar is None:
            return
        bar.delete("all")
        width = max(int(bar.winfo_width()), 360)
        height = 16
        _poly_round(bar, 0, 0, width - 1, height - 1, 7, fill=OFF, outline=OFF)
        total = int(getattr(self, "_update_total", 0) or 0)
        done = int(getattr(self, "_update_done", 0) or 0)
        if total > 0:
            frac = min(1.0, done / total)
        else:
            pulse = getattr(self, "_update_pulse", 0)
            frac = 0.15 + 0.2 * (0.5 + 0.5 * math.sin(pulse * math.pi / 14))
        fill_w = max(18, int((width - 2) * frac))
        _poly_round(bar, 1, 1, fill_w, height - 2, 6, fill=CYAN, outline=CYAN)

    def _ask_update_offer(self, offer: object) -> bool:
        lang = get_language()
        title = i18n_t("update_title", lang)
        body = i18n_t("update_body", lang)
        yes_l = i18n_t("update_yes", lang)
        no_l = i18n_t("update_no", lang)
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        try:
            dialog.grab_set()
        except tk.TclError as exc:
            dialog.destroy()
            raise exc
        disable_always_on_top(dialog)
        tk.Label(
            dialog,
            text=body,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 11),
            wraplength=360,
            justify="left",
        ).pack(fill="x", padx=16, pady=(16, 8))
        result = {"yes": False}

        def accept() -> None:
            result["yes"] = True
            dialog.destroy()

        def cancel() -> None:
            dialog.destroy()

        row = tk.Frame(dialog, bg=BG)
        row.pack(fill="x", padx=16, pady=16)
        tk.Button(
            row,
            text=no_l,
            command=cancel,
            bg=CARD,
            fg=TEXT,
            bd=0,
            font=("Segoe UI", 11),
            padx=14,
            pady=8,
            highlightthickness=0,
            relief="flat",
            cursor="hand2",
        ).pack(side="right")
        tk.Button(
            row,
            text=yes_l,
            command=accept,
            bg=CYAN,
            fg=ACCENT_FG,
            bd=0,
            font=("Segoe UI Semibold", 11),
            padx=12,
            pady=8,
            cursor="hand2",
        ).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        disable_always_on_top(dialog)
        self.root.wait_window(dialog)
        return bool(result["yes"])

    def rebuild(self) -> None:
        connected = getattr(self, "_connect_state", "off")
        auto = bool(self.autostart_var.get()) if hasattr(self, "autostart_var") else True
        ac = bool(self.autoconnect_var.get()) if hasattr(self, "autoconnect_var") else True
        lan = bool(self.lan_direct_var.get()) if hasattr(self, "lan_direct_var") else False
        page = self.page
        section = getattr(self, "_settings_section", "home")
        for child in self.root.winfo_children():
            child.destroy()
        self._build()
        self.autostart_var.set(auto)
        self.autoconnect_var.set(ac)
        self.lan_direct_var.set(lan)
        self.english_var.set(get_language() == "en")
        self.draw_connect(connected)
        self.show(page)
        if page != "home":
            self._show_settings_section(section)
        if hasattr(self.controller, "refresh_list"):
            self.controller.refresh_list()
        if hasattr(self.controller, "refresh_bypass"):
            self.controller.refresh_bypass()
        if hasattr(self.controller, "repaint_connection"):
            self.controller.repaint_connection()

    def _build_home(self) -> None:
        power = tk.Frame(self.home, bg=BG, width=196, height=196)
        power.pack(pady=(10, 4))
        power.pack_propagate(False)
        self.connect_canvas = tk.Canvas(
            power, width=196, height=196, bg=BG, highlightthickness=0, cursor="hand2"
        )
        self.connect_canvas.pack()
        self.connect_canvas.bind("<ButtonPress-1>", self.controller.on_connect_press)
        self.connect_canvas.bind("<ButtonRelease-1>", self.controller.on_connect_release)
        self.connect_canvas.bind("<Enter>", lambda _e: self._set_connect_hover(True))
        self.connect_canvas.bind("<Leave>", lambda _e: self._set_connect_hover(False))
        self.lamp_canvas = tk.Canvas(power, width=16, height=16, bg=BG, highlightthickness=0)
        self.lamp_canvas.place(relx=1.0, x=-6, y=22, anchor="ne")
        self.set_reach_lamp(self._lamp_ok)
        self.status_var = tk.StringVar(value=t("status_off"))
        self._stop_noted = False
        self.status_label = tk.Label(
            self.home,
            textvariable=self.status_var,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 16),
        )
        self.status_label.pack()
        self.detail_var = tk.StringVar(value="")
        self.detail_label = tk.Label(
            self.home,
            textvariable=self.detail_var,
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
            wraplength=360,
            justify="center",
        )
        self.detail_label.pack(pady=(2, 0))
        lang = get_language()
        self.speed_var = tk.StringVar(value=format_speed_line(0, 0, lang))
        self.speed_label = tk.Label(
            self.home,
            textvariable=self.speed_var,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 12),
        )
        self.speed_label.pack(pady=(6, 0))
        self.session_var = tk.StringVar(value=format_session_line(0, 0, 0, lang))
        self.session_label = tk.Label(
            self.home,
            textvariable=self.session_var,
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
        )
        self.session_label.pack(pady=(2, 8))
        self.config_name = tk.StringVar(value=t("no_config"))
        tk.Label(
            self.home,
            textvariable=self.config_name,
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 11),
            wraplength=360,
        ).pack(pady=(4, 16))

        head = tk.Frame(self.home, bg=BG)
        head.pack(fill="x")
        tk.Label(
            head,
            text=t("configs"),
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).pack(side="left")
        plus = tk.Canvas(head, width=32, height=32, bg=BG, highlightthickness=0, cursor="hand2")
        plus.pack(side="right")
        plus.create_oval(2, 2, 30, 30, fill=CARD, outline=CYAN, width=1)
        plus.create_line(10, 16, 22, 16, fill=CYAN, width=2, capstyle=tk.ROUND)
        plus.create_line(16, 10, 16, 22, fill=CYAN, width=2, capstyle=tk.ROUND)
        plus.bind("<Button-1>", lambda _e: self.controller.import_link())
        list_wrap = SoftCard(self.home)
        list_wrap.pack(fill="both", expand=True, pady=(8, 12))
        self.list_box = tk.Frame(list_wrap.inner, bg=CARD)
        self.list_box.pack(fill="both", expand=True)
        self.draw_connect(False)

    def set_reach_lamp(self, ok: bool, connecting: bool | None = None) -> None:
        self._lamp_ok = bool(ok)
        if connecting is None:
            connecting = self._connect_state == "connecting"
        self._paint_lamp(bool(connecting))

    def _paint_lamp(self, connecting: bool | None = None) -> None:
        lamp = getattr(self, "lamp_canvas", None)
        if lamp is None:
            return
        if connecting is None:
            connecting = self._connect_state == "connecting"
        lamp.delete("all")
        if connecting:
            color = LAMP_WAIT
        else:
            color = LAMP_OK if self._lamp_ok else LAMP_BAD
        lamp.create_oval(2, 2, 14, 14, fill=color, outline=color)

    def _bypass_segment_button(self, parent: tk.Misc, name: str, text: str) -> tk.Button:
        button = tk.Button(
            parent,
            text=text,
            command=lambda n=name: self._show_bypass_segment(n),
            bg=BG,
            fg=MUTED,
            bd=0,
            font=("Segoe UI", 10),
            padx=4,
            pady=8,
            highlightthickness=0,
            relief="flat",
            activebackground=CARD,
            activeforeground=CYAN,
            cursor="hand2",
        )
        button.pack(side="left", expand=True, fill="x", padx=1, pady=1)
        return button

    def _ghost_button(self, master, text, command) -> tk.Button:
        return tk.Button(
            master,
            text=text,
            command=command,
            bg=CARD,
            fg=TEXT,
            bd=0,
            font=("Segoe UI", 11),
            padx=14,
            pady=10,
            highlightthickness=0,
            relief="flat",
            activebackground=LINE,
            activeforeground=CYAN,
            cursor="hand2",
        )

    def _settings_section_row(self, parent: tk.Misc, title: str, command) -> None:
        card = SoftCard(parent)
        card.pack(fill="x", pady=(0, 8))
        row = tk.Frame(card.inner, bg=CARD, cursor="hand2")
        row.pack(fill="x", padx=8, pady=6)
        label = tk.Label(
            row,
            text=title,
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI Semibold", 12),
            anchor="w",
            cursor="hand2",
        )
        label.pack(side="left", fill="x", expand=True)
        chevron = tk.Label(row, text="›", bg=CARD, fg=MUTED, font=("Segoe UI", 16), cursor="hand2")
        chevron.pack(side="right")
        for widget in (card, row, label, chevron):
            widget.bind("<Button-1>", lambda _e, fn=command: fn())

    def _setting_switch_row(
        self,
        parent: tk.Misc,
        title: str,
        hint: str,
        variable: tk.BooleanVar,
        command,
        wraplength: int = 280,
        first: bool = False,
        last: bool = False,
    ) -> None:
        if not first:
            tk.Frame(parent, bg=LINE, height=1).pack(fill="x", padx=16)
        row = tk.Frame(parent, bg=CARD)
        top = 16 if first else 8
        bottom = 16 if last else 8
        row.pack(fill="x", padx=16, pady=(top, bottom))
        texts = tk.Frame(row, bg=CARD)
        texts.pack(side="left", fill="x", expand=True)
        tk.Label(texts, text=title, bg=CARD, fg=TEXT, font=("Segoe UI Semibold", 12), anchor="w").pack(
            fill="x"
        )
        if hint:
            tk.Label(
                texts,
                text=hint,
                bg=CARD,
                fg=MUTED,
                font=("Segoe UI", 9),
                anchor="w",
                wraplength=wraplength,
                justify="left",
            ).pack(fill="x")
        Switch(row, variable, command=command).pack(side="right")

    def _open_settings(self) -> None:
        self._settings_section = "home"
        self.show("settings")

    def _show_settings_section(self, name: str) -> None:
        if name not in {"home", "exceptions", "application", "other"}:
            name = "home"
        self._settings_section = name
        for frame in (
            self.settings_nav,
            self.settings_home,
            self.settings_exceptions,
            self.settings_application,
            self.settings_other,
        ):
            frame.pack_forget()
        if name != "home":
            self.settings_nav.pack(fill="x", pady=(8, 0))
        target = {
            "home": self.settings_home,
            "exceptions": self.settings_exceptions,
            "application": self.settings_application,
            "other": self.settings_other,
        }[name]
        target.pack(fill="both", expand=True)

    def _build_settings(self) -> None:
        self._settings_section = "home"
        self.settings_nav = tk.Frame(self.settings, bg=BG)
        self._ghost_button(
            self.settings_nav, t("settings_back"), lambda: self._show_settings_section("home")
        ).pack(fill="x")

        self.settings_home = tk.Frame(self.settings, bg=BG)
        self.settings_exceptions = tk.Frame(self.settings, bg=BG)
        self.settings_application = tk.Frame(self.settings, bg=BG)
        self.settings_other = tk.Frame(self.settings, bg=BG)

        self._settings_section_row(
            self.settings_home,
            t("settings_exceptions"),
            lambda: self._show_settings_section("exceptions"),
        )
        self._settings_section_row(
            self.settings_home,
            t("settings_application"),
            lambda: self._show_settings_section("application"),
        )
        self._settings_section_row(
            self.settings_home,
            t("settings_other"),
            lambda: self._show_settings_section("other"),
        )

        tk.Label(
            self.settings_exceptions,
            text=t("bypass_title"),
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).pack(fill="x", pady=(12, 4))
        if getattr(self, "_bypass_segment", None) not in {"programs", "sites", "ips"}:
            self._bypass_segment = "programs"
        self.bypass_segment_bar = tk.Frame(self.settings_exceptions, bg=LINE)
        self.bypass_segment_bar.pack(fill="x", pady=(4, 4))
        self.bypass_seg_programs = self._bypass_segment_button(
            self.bypass_segment_bar, "programs", t("bypass_programs")
        )
        self.bypass_seg_sites = self._bypass_segment_button(
            self.bypass_segment_bar, "sites", t("bypass_sites")
        )
        self.bypass_seg_ips = self._bypass_segment_button(
            self.bypass_segment_bar, "ips", t("bypass_ips")
        )
        self.bypass_hint_label = tk.Label(
            self.settings_exceptions,
            text=t("bypass_hint"),
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            wraplength=360,
            justify="left",
            anchor="w",
        )
        self.bypass_hint_label.pack(fill="x")
        self.bypass_actions_host = tk.Frame(self.settings_exceptions, bg=BG)
        self.bypass_actions_host.pack(fill="x", pady=(8, 4))
        self.program_actions = tk.Frame(self.bypass_actions_host, bg=BG)
        self.program_actions.pack(fill="x")
        self.add_program_btn = self._ghost_button(
            self.program_actions, t("add_program"), self.controller.add_bypass
        )
        self.add_program_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self._ghost_button(self.program_actions, t("remove"), self.controller.remove_bypass).pack(
            side="left", expand=True, fill="x", padx=(6, 0)
        )
        self.bypass_entry_row = tk.Frame(self.bypass_actions_host, bg=BG)
        self.bypass_entry = tk.Entry(
            self.bypass_entry_row,
            bg=CARD,
            fg=TEXT,
            insertbackground=CYAN,
            bd=0,
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=CYAN,
            relief="flat",
            font=("Segoe UI", 11),
        )
        self.bypass_entry.pack(fill="x", ipady=6, pady=(0, 6))
        self.bypass_entry.bind("<Return>", self._on_bypass_entry_return)
        bind_bypass_entry_paste(self.bypass_entry, self._paste_bypass_entries)
        entry_buttons = tk.Frame(self.bypass_entry_row, bg=BG)
        entry_buttons.pack(fill="x")
        self.bypass_add_btn = self._ghost_button(
            entry_buttons, t("add"), self._add_bypass_from_entry
        )
        self.bypass_add_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.bypass_remove_btn = self._ghost_button(
            entry_buttons, t("remove"), self._remove_bypass_entry
        )
        self.bypass_remove_btn.pack(side="left", expand=True, fill="x", padx=(6, 0))
        self._bypass_paths: list[str] = []
        self._bypass_domains: list[str] = []
        self._bypass_cidrs: list[str] = []
        bypass_card = SoftCard(self.settings_exceptions)
        bypass_card.pack(fill="both", expand=True, pady=(4, 8))
        self.bypass_host = bypass_card.inner
        self.bypass_empty = tk.Label(
            self.bypass_host,
            text=t("bypass_empty"),
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 10),
            anchor="w",
            justify="left",
            wraplength=340,
        )
        self.bypass_list = tk.Listbox(
            self.bypass_host,
            height=8,
            bg=CARD,
            fg=TEXT,
            bd=0,
            highlightthickness=0,
            selectbackground="#1a3344",
            selectforeground=CYAN,
            activestyle="none",
            font=("Segoe UI", 10),
            exportselection=False,
        )
        lan_wrap = SoftCard(self.settings_exceptions)
        lan_wrap.pack(fill="x", pady=(0, 8))
        lan_inner = tk.Frame(lan_wrap.inner, bg=CARD)
        lan_inner.pack(fill="x", padx=8, pady=4)
        lan_texts = tk.Frame(lan_inner, bg=CARD)
        lan_texts.pack(side="left", fill="x", expand=True)
        tk.Label(
            lan_texts, text=t("lan_direct"), bg=CARD, fg=TEXT, font=("Segoe UI Semibold", 12), anchor="w"
        ).pack(fill="x")
        tk.Label(
            lan_texts,
            text=t("lan_direct_hint"),
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=260,
            justify="left",
        ).pack(fill="x")
        self.lan_direct_var = tk.BooleanVar(value=False)
        Switch(lan_inner, self.lan_direct_var, command=self.controller.on_lan_direct).pack(side="right")
        self._show_bypass_segment(self._bypass_segment)

        app_wrap = SoftCard(self.settings_application)
        app_wrap.pack(fill="x", pady=(12, 8))
        app_card = app_wrap.inner
        self.autostart_var = tk.BooleanVar(value=True)
        self._setting_switch_row(
            app_card,
            t("autostart"),
            t("autostart_hint"),
            self.autostart_var,
            self.controller.on_autostart,
            first=True,
        )
        self.autoconnect_var = tk.BooleanVar(value=True)
        self._setting_switch_row(
            app_card,
            t("autoconnect"),
            t("autoconnect_hint"),
            self.autoconnect_var,
            self.controller.on_autoconnect,
            last=True,
        )

        other_wrap = SoftCard(self.settings_other)
        other_wrap.pack(fill="x", pady=(12, 8))
        other_card = other_wrap.inner
        self.english_var = tk.BooleanVar(value=get_language() == "en")
        self._setting_switch_row(
            other_card,
            t("language_label"),
            t("language_hint"),
            self.english_var,
            self._on_language,
            first=True,
        )
        tk.Frame(other_card, bg=LINE, height=1).pack(fill="x", padx=16)
        row4 = tk.Frame(other_card, bg=CARD)
        row4.pack(fill="x", padx=16, pady=(8, 16))
        self.check_updates_btn = self._ghost_button(
            row4, t("check_updates"), self._on_check_updates
        )
        self.check_updates_btn.pack(fill="x")
        self.save_report_btn = self._ghost_button(
            row4, t("save_report"), self._on_save_report
        )
        self.save_report_btn.pack(fill="x", pady=(8, 0))
        self._show_settings_section("home")

    def show(self, page: str) -> None:
        self.page = page if page == "home" else "settings"
        self.home.pack_forget()
        self.settings.pack_forget()
        if self.page == "home":
            self.home.pack(fill="both", expand=True)
            self.nav_home.configure(fg=CYAN)
            self.nav_settings.configure(fg=MUTED)
        else:
            self.settings.pack(fill="both", expand=True)
            self.nav_home.configure(fg=MUTED)
            self.nav_settings.configure(fg=CYAN)
            self._show_settings_section(getattr(self, "_settings_section", "home"))

    def draw_connect(self, connected: bool | str) -> None:
        if isinstance(connected, bool):
            state = "on" if connected else "off"
        else:
            state = connected
        if state not in {"on", "off", "connecting", "stopping", "switching"}:
            state = "off"
        if state != "stopping":
            self._stop_noted = False
        self._connect_state = state
        self._connected = state == "on"
        self._paint_lamp(state in {"connecting", "switching"})
        if state in {"connecting", "stopping", "switching"}:
            self._connect_pulse = 0
            self._connect_anim += 1
            token = self._connect_anim
            self._paint_connect()
            self.root.after(40, lambda: self._tick_connect(token))
            return
        self._connect_anim += 1
        self._paint_connect()

    def _tick_connect(self, token: int) -> None:
        if token != self._connect_anim or self._connect_state not in {"connecting", "stopping", "switching"}:
            return
        self._connect_pulse = (self._connect_pulse + 1) % 360
        self._paint_connect()
        self.root.after(40, lambda: self._tick_connect(token))

    def _paint_connect(self) -> None:
        state = self._connect_state
        c = self.connect_canvas
        c.delete("all")
        cx, cy, r = 98, 98, 62
        if state == "on":
            halos = (("#07222e", 92), ("#0a3348", 80), ("#0e4a66", 70))
            ring = CYAN
            fill = "#071820"
            icon = CYAN
            status = t("status_on")
            status_fg = CYAN
            ring_width = 3
        elif state == "connecting":
            wave = 0.5 + 0.5 * math.sin(self._connect_pulse * math.pi / 18)
            outer = 82 + int(10 * wave)
            mid = 72 + int(6 * wave)
            halos = (("#101820", outer), ("#0a3348", mid))
            ring = CYAN if wave > 0.45 else CYAN_DIM
            fill = CARD
            icon = CYAN if wave > 0.45 else CYAN_DIM
            status = t("status_connecting")
            status_fg = CYAN
            ring_width = 3 + int(2 * wave)
        elif state == "switching":
            wave = 0.5 + 0.5 * math.sin(self._connect_pulse * math.pi / 18)
            outer = 82 + int(10 * wave)
            mid = 72 + int(6 * wave)
            halos = (("#101820", outer), ("#0a3348", mid))
            ring = CYAN if wave > 0.45 else CYAN_DIM
            fill = CARD
            icon = CYAN if wave > 0.45 else CYAN_DIM
            status = t("status_switching")
            status_fg = CYAN
            ring_width = 3 + int(2 * wave)
        elif state == "stopping":
            wave = 0.5 + 0.5 * math.sin(self._connect_pulse * math.pi / 18)
            outer = 82 + int(10 * wave)
            mid = 72 + int(6 * wave)
            halos = (("#101820", outer), ("#0a3348", mid))
            ring = CYAN if wave > 0.45 else CYAN_DIM
            fill = CARD
            icon = CYAN if wave > 0.45 else CYAN_DIM
            status = t("stop_in_progress") if self._stop_noted else t("status_stopping")
            status_fg = CYAN
            ring_width = 3 + int(2 * wave)
        else:
            halos = (("#101820", 88), ("#15202c", 76))
            ring = "#2a4d66"
            fill = CARD
            icon = BLUE
            status = t("status_off")
            status_fg = TEXT
            ring_width = 3
        for color, radius in halos:
            c.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, fill=color, outline="")
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=ring, width=ring_width, fill=fill)
        lock_on = state == "connecting" and self.controller.connect_lock_active()
        if not hide_connect_spinner(lock_active=lock_on, hovering=self._connect_hover):
            sweep = 280
            start = 230
            if state in {"connecting", "switching", "stopping"}:
                start = (230 + self._connect_pulse * 8) % 360
                sweep = 220
            c.create_arc(
                cx - 28,
                cy - 24,
                cx + 28,
                cy + 32,
                start=start,
                extent=sweep,
                style=tk.ARC,
                outline=icon,
                width=6,
            )
            c.create_line(cx, cy - 36, cx, cy + 2, fill=icon, width=6, capstyle=tk.ROUND)
        if lock_on:
            self._paint_connect_lock(c, cx, cy, icon, fill)
        self.status_var.set(status)
        self.status_label.configure(fg=status_fg)

    def show_stop_in_progress(self, *, clicked: bool) -> None:
        self._stop_noted = bool(clicked)
        if self._connect_state != "stopping":
            self.draw_connect("stopping")
            return
        self._paint_connect()

    def _set_connect_hover(self, hovering: bool) -> None:
        self._connect_hover = bool(hovering)
        if self._connect_state in {"connecting", "stopping", "switching"}:
            self._paint_connect()

    def _paint_connect_lock(self, canvas: tk.Canvas, cx: int, cy: int, color: str, fill: str) -> None:
        body_w, body_h, shackle = 44, 32, 18
        x1 = cx - body_w // 2
        y1 = cy - 2
        x2 = cx + body_w // 2
        y2 = y1 + body_h
        _poly_round(canvas, x1, y1, x2, y2, 8, fill=fill, outline=color, width=4)
        canvas.create_arc(
            cx - shackle,
            y1 - 26,
            cx + shackle,
            y1 + 12,
            start=0,
            extent=180,
            style=tk.ARC,
            outline=color,
            width=4,
        )

    def show_connect_hold_ring(self, progress: float) -> None:
        size = 72
        win = getattr(self, "_hold_win", None)
        cv = getattr(self, "_hold_cv", None)
        if win is None or not win.winfo_exists():
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            try:
                win.attributes("-transparentcolor", BG)
            except tk.TclError:
                pass
            win.configure(bg=BG)
            cv = tk.Canvas(win, width=size, height=size, bg=BG, highlightthickness=0)
            cv.pack()
            self._hold_win = win
            self._hold_cv = cv
        try:
            x = int(self.root.winfo_pointerx()) - size // 2
            y = int(self.root.winfo_pointery()) - size // 2
        except tk.TclError:
            x, y = 80, 80
        win.geometry(f"{size}x{size}+{x}+{y}")
        cv.delete("all")
        pad = 8
        cv.create_oval(pad, pad, size - pad, size - pad, outline=MUTED, width=3)
        extent = max(1.0, 359.9 * max(0.0, min(1.0, float(progress))))
        cv.create_arc(
            pad,
            pad,
            size - pad,
            size - pad,
            start=90,
            extent=-extent,
            style=tk.ARC,
            outline=CYAN,
            width=4,
        )

    def hide_connect_hold_ring(self) -> None:
        win = getattr(self, "_hold_win", None)
        self._hold_win = None
        self._hold_cv = None
        if win is None:
            return
        try:
            if win.winfo_exists():
                win.destroy()
        except tk.TclError:
            pass

    def render_profiles(self, profiles: list[dict], active_id: str) -> None:
        for child in self.list_box.winfo_children():
            child.destroy()
        if not profiles:
            tk.Label(
                self.list_box,
                text=t("empty_profiles"),
                bg=CARD,
                fg=MUTED,
                font=("Segoe UI", 10),
                wraplength=320,
                justify="left",
            ).pack(anchor="w", pady=8)
            self.config_name.set(t("no_config"))
            return
        for item in profiles:
            pid = item.get("id") or ""
            name = item.get("name") or t("default_name")
            selected = pid == active_id
            row = tk.Frame(self.list_box, bg="#182430" if selected else CARD, cursor="hand2")
            row.pack(fill="x", pady=4)
            mark = tk.Frame(row, bg=CYAN if selected else CARD, width=3)
            mark.pack(side="left", fill="y")
            label = tk.Label(
                row,
                text=name,
                bg=row["bg"],
                fg=TEXT,
                font=("Segoe UI", 11),
                anchor="w",
            )
            label.pack(side="left", fill="x", expand=True, padx=10, pady=10)
            delete_btn = tk.Button(
                row,
                text=t("delete_config"),
                command=lambda i=pid: self.controller.delete_profile(i),
                bg=row["bg"],
                fg=MUTED,
                bd=0,
                font=("Segoe UI", 10),
                padx=8,
                pady=6,
                activebackground=LINE,
                activeforeground=CYAN,
                cursor="hand2",
            )
            delete_btn.pack(side="right", padx=(0, 8))
            for widget in (row, label, mark):
                widget.bind("<Button-1>", lambda _e, i=pid: self.controller.select_profile(i))
        active = next((p for p in profiles if p.get("id") == active_id), profiles[0])
        self.config_name.set(active.get("name") or t("default_name"))

    def ask_link(self) -> str | None:
        dialog = tk.Toplevel(self.root)
        dialog.title(t("add_server"))
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()
        disable_always_on_top(dialog)
        dialog.bind("<Map>", lambda _event: disable_always_on_top(dialog))
        tk.Label(
            dialog,
            text=t("paste_link"),
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 11),
            anchor="w",
        ).pack(fill="x", padx=16, pady=(16, 8))
        box_card = SoftCard(dialog)
        box_card.pack(fill="x", padx=16)
        box = tk.Text(
            box_card.inner,
            height=5,
            width=42,
            bg=CARD,
            fg=TEXT,
            insertbackground=CYAN,
            relief="flat",
            highlightthickness=0,
            bd=0,
            font=("Consolas", 10),
            wrap="word",
        )
        box.pack(fill="x")
        enable_text_paste(box)
        box.focus_set()
        result: dict[str, str | None] = {"value": None}

        def accept() -> None:
            result["value"] = box.get("1.0", "end").strip()
            dialog.destroy()

        def cancel() -> None:
            dialog.destroy()

        row = tk.Frame(dialog, bg=BG)
        row.pack(fill="x", padx=16, pady=16)
        tk.Button(
            row,
            text=t("cancel"),
            command=cancel,
            bg=CARD,
            fg=TEXT,
            bd=0,
            font=("Segoe UI", 11),
            padx=12,
            pady=8,
            activebackground=LINE,
            activeforeground=TEXT,
            cursor="hand2",
        ).pack(side="right")
        tk.Button(
            row,
            text=t("add"),
            command=accept,
            bg=CYAN,
            fg=ACCENT_FG,
            bd=0,
            font=("Segoe UI Semibold", 11),
            padx=12,
            pady=8,
            activebackground=CYAN_DIM,
            activeforeground=ACCENT_FG,
            cursor="hand2",
        ).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.update_idletasks()
        width = dialog.winfo_width()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - width) // 2)
        y = self.root.winfo_rooty() + 80
        dialog.geometry(f"+{x}+{y}")
        disable_always_on_top(dialog)
        self.root.wait_window(dialog)
        raw = result["value"]
        if not raw:
            return None
        for line in raw.splitlines():
            text = line.strip().strip('"').strip("'")
            if text.lower().startswith("vless://"):
                return text
        return raw

    def ask_exe(self) -> str:
        return filedialog.askopenfilename(
            parent=self.root,
            title=t("exe_dialog"),
            filetypes=[(t("exe_filter"), "*.exe")],
        )

    def _paint_bypass_list(self, labels: list[str], empty_text: str) -> None:
        self.bypass_list.delete(0, "end")
        self.bypass_empty.configure(text=empty_text)
        self.bypass_empty.pack_forget()
        self.bypass_list.pack_forget()
        if not labels:
            self.bypass_empty.pack(fill="both", expand=True, padx=12, pady=12)
            return
        for label in labels:
            self.bypass_list.insert("end", label)
        self.bypass_list.pack(fill="both", expand=True, padx=8, pady=8)

    def _show_bypass_segment(self, name: str) -> None:
        if name not in {"programs", "sites", "ips"}:
            name = "programs"
        self._bypass_segment = name
        buttons = {
            "programs": self.bypass_seg_programs,
            "sites": self.bypass_seg_sites,
            "ips": self.bypass_seg_ips,
        }
        for key, button in buttons.items():
            selected = key == name
            button.configure(
                bg=CARD if selected else BG,
                fg=CYAN if selected else MUTED,
                activebackground=CARD,
                activeforeground=CYAN,
            )
        if name == "programs":
            self.bypass_entry_row.pack_forget()
            self.program_actions.pack(fill="x")
            self.bypass_hint_label.configure(text=t("bypass_hint"))
            labels = [Path(path).name for path in self._bypass_paths]
            self._paint_bypass_list(labels, t("bypass_empty"))
            return
        self.program_actions.pack_forget()
        self.bypass_entry_row.pack(fill="x")
        if name == "sites":
            self.bypass_hint_label.configure(text=t("bypass_sites_hint"))
            self._paint_bypass_list(list(self._bypass_domains), t("bypass_empty_rules"))
        else:
            self.bypass_hint_label.configure(text=t("bypass_ips_hint"))
            self._paint_bypass_list(list(self._bypass_cidrs), t("bypass_empty_rules"))
        self.bypass_entry.focus_set()

    def _on_bypass_entry_return(self, _event: tk.Event) -> str:
        self._add_bypass_from_entry()
        return "break"

    def _bypass_kind(self) -> str:
        if self._bypass_segment == "ips":
            return "ips"
        return "sites"

    def _add_bypass_from_entry(self) -> None:
        if self._bypass_segment not in {"sites", "ips"}:
            return
        text = self.bypass_entry.get()
        if not text.strip():
            return
        if self.controller.add_bypass_batch(self._bypass_kind(), text):
            self.bypass_entry.delete(0, "end")

    def _paste_bypass_entries(self) -> None:
        if self._bypass_segment not in {"sites", "ips"}:
            return
        text = read_clipboard(self.bypass_entry)
        self.controller.add_bypass_batch(self._bypass_kind(), text)

    def _remove_bypass_entry(self) -> None:
        if self._bypass_segment == "ips":
            self.controller.remove_bypass_cidr()
            return
        if self._bypass_segment == "sites":
            self.controller.remove_bypass_domain()

    def render_bypass(self, paths: list[str]) -> None:
        self._bypass_paths = [str(path) for path in paths]
        if getattr(self, "_bypass_segment", "programs") != "programs":
            return
        labels = [Path(path).name for path in self._bypass_paths]
        self._paint_bypass_list(labels, t("bypass_empty"))

    def render_bypass_domains(self, items: list[str]) -> None:
        self._bypass_domains = [str(item) for item in items if str(item).strip()]
        if getattr(self, "_bypass_segment", "programs") != "sites":
            return
        self._paint_bypass_list(list(self._bypass_domains), t("bypass_empty_rules"))

    def render_bypass_cidrs(self, items: list[str]) -> None:
        self._bypass_cidrs = [str(item) for item in items if str(item).strip()]
        if getattr(self, "_bypass_segment", "programs") != "ips":
            return
        self._paint_bypass_list(list(self._bypass_cidrs), t("bypass_empty_rules"))

    def _selected_row(self, items: list[str], segment: str) -> str:
        if getattr(self, "_bypass_segment", "programs") != segment or not items:
            return ""
        selected = self.bypass_list.curselection()
        if not selected:
            return ""
        index = int(selected[0])
        if index < 0 or index >= len(items):
            return ""
        return items[index]

    def selected_bypass(self) -> str:
        return self._selected_row(self._bypass_paths, "programs")

    def selected_bypass_domain(self) -> str:
        return self._selected_row(self._bypass_domains, "sites")

    def selected_bypass_cidr(self) -> str:
        return self._selected_row(self._bypass_cidrs, "ips")

    def _place_dialog(self, dialog: tk.Toplevel) -> None:
        dialog.update_idletasks()
        width = dialog.winfo_width()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - width) // 2)
        y = self.root.winfo_rooty() + 80
        dialog.geometry(f"+{x}+{y}")
        disable_always_on_top(dialog)

    def _make_dialog(self, title: str, grab: bool) -> tk.Toplevel:
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        if grab:
            dialog.grab_set()
        disable_always_on_top(dialog)
        dialog.bind("<Map>", lambda _event: disable_always_on_top(dialog))
        return dialog

    def _dialog_label(self, dialog: tk.Toplevel, text: str) -> None:
        tk.Label(
            dialog,
            text=text,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 11),
            wraplength=360,
            justify="left",
        ).pack(fill="x", padx=16, pady=(16, 8))

    def _dialog_button(self, parent: tk.Misc, text: str, command, accent: bool = False) -> tk.Button:
        if accent:
            return tk.Button(
                parent,
                text=text,
                command=command,
                bg=CYAN,
                fg=ACCENT_FG,
                bd=0,
                font=("Segoe UI Semibold", 11),
                padx=12,
                pady=8,
                activebackground=CYAN_DIM,
                activeforeground=ACCENT_FG,
                cursor="hand2",
            )
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=CARD,
            fg=TEXT,
            bd=0,
            font=("Segoe UI", 11),
            padx=12,
            pady=8,
            activebackground=LINE,
            activeforeground=TEXT,
            cursor="hand2",
        )

    def ask_close_choice(self) -> str:
        dialog = self._make_dialog(APP_NAME, grab=True)
        self._dialog_label(dialog, t("close_choice"))
        result = {"value": "cancel"}

        def choose(value: str) -> None:
            result["value"] = value
            dialog.destroy()

        def dismiss() -> None:
            result["value"] = "cancel"
            dialog.destroy()

        row = tk.Frame(dialog, bg=BG)
        row.pack(fill="x", padx=16, pady=16)
        self._dialog_button(row, t("close_quit"), lambda: choose("quit"), accent=True).pack(side="right")
        self._dialog_button(row, t("close_tray"), lambda: choose("tray")).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda _event: dismiss())
        dialog.protocol("WM_DELETE_WINDOW", dismiss)
        self._place_dialog(dialog)
        self.root.wait_window(dialog)
        return str(result["value"])

    def confirm_vpn_off(self) -> bool:
        dialog = self._make_dialog(APP_NAME, grab=True)
        self._dialog_label(dialog, t("vpn_off_confirm"))
        result = {"yes": False}

        def accept() -> None:
            result["yes"] = True
            dialog.destroy()

        def cancel() -> None:
            dialog.destroy()

        row = tk.Frame(dialog, bg=BG)
        row.pack(fill="x", padx=16, pady=16)
        self._dialog_button(row, t("cancel"), cancel).pack(side="right")
        self._dialog_button(row, t("close_quit"), accept, accent=True).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        self._place_dialog(dialog)
        self.root.wait_window(dialog)
        return bool(result["yes"])

    def error(self, text: str) -> None:
        disable_always_on_top(self.root)
        messagebox.showerror(APP_NAME, text, parent=self.root)

    def info(self, text: str) -> None:
        disable_always_on_top(self.root)
        messagebox.showinfo(APP_NAME, text, parent=self.root)

    def ask_yes(self, text: str) -> bool:
        disable_always_on_top(self.root)
        return messagebox.askyesno(APP_NAME, text, parent=self.root)
