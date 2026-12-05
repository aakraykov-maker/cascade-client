"""Amnezia-like dark UI for this cascade. Russian labels. No key dump."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

from store import APP_NAME

BG = "#12131a"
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
    menu = tk.Menu(widget, tearoff=0)
    menu.add_command(label="Вставить", command=lambda: paste_into_text(widget))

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


CARD = "#1c1d26"
LINE = "#2a2b36"
TEXT = "#f5f5f6"
MUTED = "#8e90a0"
LIME = "#d7fe51"
LIME_DIM = "#9fb83a"
OFF = "#3a3b46"
KNOB = "#ffffff"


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
        fill = LIME if on else OFF
        self.create_oval(2, 2, 28, 28, fill=fill, outline="")
        self.create_oval(24, 2, 50, 28, fill=fill, outline="")
        self.create_rectangle(15, 2, 37, 28, fill=fill, outline="")
        cx = 37 if on else 15
        self.create_oval(cx - 11, 4, cx + 11, 26, fill=KNOB, outline="")


class CascadeUI:
    def __init__(self, root: tk.Tk, controller) -> None:
        self.root = root
        self.controller = controller
        self.page = "home"
        root.title(APP_NAME)
        root.geometry("420x760")
        root.configure(bg=BG)
        root.resizable(False, False)
        disable_always_on_top(root)
        root.bind("<Map>", lambda _event: disable_always_on_top(root))
        self._build()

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
        self.subtitle = tk.Label(
            self.header,
            text="личный каскад",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
        )
        self.subtitle.pack()

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=20, pady=8)

        self.home = tk.Frame(self.body, bg=BG)
        self.settings = tk.Frame(self.body, bg=BG)
        self._build_home()
        self._build_settings()

        nav = tk.Frame(self.root, bg=CARD, height=64)
        nav.pack(fill="x", side="bottom")
        nav.pack_propagate(False)
        self.nav_home = tk.Button(
            nav,
            text="Главная",
            command=lambda: self.show("home"),
            bg=CARD,
            fg=TEXT,
            bd=0,
            font=("Segoe UI", 11),
            activebackground=CARD,
            activeforeground=LIME,
            cursor="hand2",
        )
        self.nav_settings = tk.Button(
            nav,
            text="Настройки",
            command=lambda: self.show("settings"),
            bg=CARD,
            fg=MUTED,
            bd=0,
            font=("Segoe UI", 11),
            activebackground=CARD,
            activeforeground=LIME,
            cursor="hand2",
        )
        self.nav_home.pack(side="left", expand=True, fill="both")
        self.nav_settings.pack(side="left", expand=True, fill="both")
        self.show("home")

    def _build_home(self) -> None:
        self.connect_canvas = tk.Canvas(
            self.home, width=168, height=168, bg=BG, highlightthickness=0, cursor="hand2"
        )
        self.connect_canvas.pack(pady=(18, 8))
        self.connect_canvas.bind("<Button-1>", lambda _e: self.controller.toggle_connection())
        self.status_var = tk.StringVar(value="Отключено")
        tk.Label(
            self.home,
            textvariable=self.status_var,
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 16),
        ).pack()
        self.config_name = tk.StringVar(value="Нет конфигурации")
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
            text="Конфигурации",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).pack(side="left")
        tk.Button(
            head,
            text="+",
            command=self.controller.import_link,
            bg=CARD,
            fg=LIME,
            bd=0,
            font=("Segoe UI Semibold", 16),
            width=2,
            activebackground=LINE,
            activeforeground=LIME,
            cursor="hand2",
        ).pack(side="right")
        list_wrap = tk.Frame(self.home, bg=CARD)
        list_wrap.pack(fill="both", expand=True, pady=(8, 12))
        self.list_box = tk.Frame(list_wrap, bg=CARD)
        self.list_box.pack(fill="both", expand=True, padx=8, pady=8)
        self.draw_connect(False)

    def _ghost_button(self, master, text, command) -> tk.Button:
        return tk.Button(
            master,
            text=text,
            command=command,
            bg=CARD,
            fg=TEXT,
            bd=0,
            font=("Segoe UI", 11),
            padx=12,
            pady=10,
            activebackground=LINE,
            activeforeground=TEXT,
            cursor="hand2",
        )

    def _build_settings(self) -> None:
        card = tk.Frame(self.settings, bg=CARD)
        card.pack(fill="x", pady=(24, 8))
        row1 = tk.Frame(card, bg=CARD)
        row1.pack(fill="x", padx=16, pady=(16, 8))
        texts1 = tk.Frame(row1, bg=CARD)
        texts1.pack(side="left", fill="x", expand=True)
        tk.Label(texts1, text="Автозапуск", bg=CARD, fg=TEXT, font=("Segoe UI Semibold", 12), anchor="w").pack(
            fill="x"
        )
        tk.Label(
            texts1,
            text="Открывать Каскад вместе с Windows",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=280,
            justify="left",
        ).pack(fill="x")
        self.autostart_var = tk.BooleanVar(value=True)
        Switch(row1, self.autostart_var, command=self.controller.on_autostart).pack(side="right")

        tk.Frame(card, bg=LINE, height=1).pack(fill="x", padx=16)

        row2 = tk.Frame(card, bg=CARD)
        row2.pack(fill="x", padx=16, pady=(8, 16))
        texts2 = tk.Frame(row2, bg=CARD)
        texts2.pack(side="left", fill="x", expand=True)
        tk.Label(
            texts2, text="Автоподключение", bg=CARD, fg=TEXT, font=("Segoe UI Semibold", 12), anchor="w"
        ).pack(fill="x")
        tk.Label(
            texts2,
            text="Подключаться к каскаду при запуске программы",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=280,
            justify="left",
        ).pack(fill="x")
        self.autoconnect_var = tk.BooleanVar(value=True)
        Switch(row2, self.autoconnect_var, command=self.controller.on_autoconnect).pack(side="right")

        tk.Label(
            self.settings,
            text="DNS в Windows менять не нужно. Каскад идёт через Tun и смотрит имя сайта сам.",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            wraplength=360,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(16, 8))

        tk.Label(
            self.settings,
            text="Напрямую, без каскада",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).pack(fill="x", pady=(12, 4))
        tk.Label(
            self.settings,
            text=(
                "Программы из списка выходят в интернет напрямую, "
                "через обычное подключение компьютера. "
                "Весь остальной трафик идёт через каскад."
            ),
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
            wraplength=360,
            justify="left",
            anchor="w",
        ).pack(fill="x")

        self._bypass_paths: list[str] = []
        self.bypass_host = tk.Frame(self.settings, bg=CARD)
        self.bypass_host.pack(fill="x", pady=(8, 8))
        self.bypass_empty = tk.Label(
            self.bypass_host,
            text="Список пуст — всё идёт через каскад.",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 10),
            anchor="w",
            justify="left",
            wraplength=340,
        )
        self.bypass_list = tk.Listbox(
            self.bypass_host,
            height=4,
            bg=CARD,
            fg=TEXT,
            bd=0,
            highlightthickness=0,
            selectbackground=LINE,
            selectforeground=TEXT,
            activestyle="none",
            font=("Segoe UI", 10),
            exportselection=False,
        )
        actions = tk.Frame(self.settings, bg=BG)
        actions.pack(fill="x")
        self._ghost_button(actions, "Добавить программу", self.controller.add_bypass).pack(
            side="left", expand=True, fill="x", padx=(0, 6)
        )
        self._ghost_button(actions, "Убрать", self.controller.remove_bypass).pack(
            side="left", expand=True, fill="x", padx=(6, 0)
        )
        self.render_bypass([])

    def show(self, page: str) -> None:
        self.page = page
        self.home.pack_forget()
        self.settings.pack_forget()
        if page == "home":
            self.home.pack(fill="both", expand=True)
            self.nav_home.configure(fg=LIME)
            self.nav_settings.configure(fg=MUTED)
        else:
            self.settings.pack(fill="both", expand=True)
            self.nav_home.configure(fg=MUTED)
            self.nav_settings.configure(fg=LIME)

    def draw_connect(self, connected: bool) -> None:
        c = self.connect_canvas
        c.delete("all")
        ring = LIME if connected else LINE
        fill = "#1a2410" if connected else CARD
        c.create_oval(8, 8, 160, 160, outline=ring, width=6, fill=fill)
        c.create_oval(54, 40, 114, 88, outline=LIME if connected else MUTED, width=5)
        c.create_line(84, 36, 84, 78, fill=LIME if connected else MUTED, width=6, capstyle=tk.ROUND)
        self.status_var.set("Подключено" if connected else "Отключено")

    def render_profiles(self, profiles: list[dict], active_id: str) -> None:
        for child in self.list_box.winfo_children():
            child.destroy()
        if not profiles:
            tk.Label(
                self.list_box,
                text="Нажмите + и вставьте ссылку vless://, которую вам выдали.",
                bg=CARD,
                fg=MUTED,
                font=("Segoe UI", 10),
                wraplength=320,
                justify="left",
            ).pack(anchor="w", pady=8)
            self.config_name.set("Нет конфигурации")
            return
        for item in profiles:
            pid = item.get("id") or ""
            name = item.get("name") or "Каскад"
            selected = pid == active_id
            row = tk.Frame(self.list_box, bg="#23242e" if selected else CARD, cursor="hand2")
            row.pack(fill="x", pady=4)
            mark = tk.Frame(row, bg=LIME if selected else CARD, width=4)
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
            for widget in (row, label, mark):
                widget.bind("<Button-1>", lambda _e, i=pid: self.controller.select_profile(i))
        active = next((p for p in profiles if p.get("id") == active_id), profiles[0])
        self.config_name.set(active.get("name") or "Каскад")

    def ask_link(self) -> str | None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Добавить сервер")
        dialog.configure(bg=BG)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()
        disable_always_on_top(dialog)
        dialog.bind("<Map>", lambda _event: disable_always_on_top(dialog))
        tk.Label(
            dialog,
            text="Вставьте ссылку vless://",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 11),
            anchor="w",
        ).pack(fill="x", padx=16, pady=(16, 8))
        box = tk.Text(
            dialog,
            height=5,
            width=42,
            bg=CARD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=("Consolas", 10),
            wrap="word",
        )
        box.pack(fill="x", padx=16)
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
            text="Отмена",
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
            text="Добавить",
            command=accept,
            bg=LIME,
            fg="#1a1a1a",
            bd=0,
            font=("Segoe UI Semibold", 11),
            padx=12,
            pady=8,
            activebackground=LIME_DIM,
            activeforeground="#1a1a1a",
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
            title="Программа вне каскада",
            filetypes=[("Программа", "*.exe")],
        )

    def render_bypass(self, paths: list[str]) -> None:
        self._bypass_paths = [str(path) for path in paths]
        self.bypass_list.delete(0, "end")
        self.bypass_empty.pack_forget()
        self.bypass_list.pack_forget()
        if not self._bypass_paths:
            self.bypass_empty.pack(fill="x", padx=12, pady=12)
            return
        for path in self._bypass_paths:
            self.bypass_list.insert("end", Path(path).name)
        self.bypass_list.pack(fill="x", padx=8, pady=8)

    def selected_bypass(self) -> str:
        if not self._bypass_paths:
            return ""
        selected = self.bypass_list.curselection()
        if not selected:
            return ""
        index = int(selected[0])
        if index < 0 or index >= len(self._bypass_paths):
            return ""
        return self._bypass_paths[index]

    def error(self, text: str) -> None:
        disable_always_on_top(self.root)
        messagebox.showerror(APP_NAME, text, parent=self.root)

    def info(self, text: str) -> None:
        disable_always_on_top(self.root)
        messagebox.showinfo(APP_NAME, text, parent=self.root)

    def ask_yes(self, text: str) -> bool:
        disable_always_on_top(self.root)
        return messagebox.askyesno(APP_NAME, text, parent=self.root)
