"""Amnezia-like dark UI for this cascade. Russian labels. No key dump."""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

from store import APP_NAME

BG = "#12131a"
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
        root.geometry("420x680")
        root.configure(bg=BG)
        root.resizable(False, False)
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

        tk.Label(
            self.home,
            text="Конфигурации",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).pack(fill="x")
        list_wrap = tk.Frame(self.home, bg=CARD)
        list_wrap.pack(fill="both", expand=True, pady=(8, 8))
        self.list_box = tk.Frame(list_wrap, bg=CARD)
        self.list_box.pack(fill="both", expand=True, padx=8, pady=8)

        actions = tk.Frame(self.home, bg=BG)
        actions.pack(fill="x", pady=(0, 8))
        self._ghost_button(actions, "Файл", self.controller.import_file).pack(
            side="left", expand=True, fill="x", padx=(0, 6)
        )
        self._ghost_button(actions, "Ссылка", self.controller.import_link).pack(
            side="left", expand=True, fill="x", padx=(6, 0)
        )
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
        ).pack(fill="x", pady=16)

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
                text="Добавьте файл или ссылку, которую вам выдали.",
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
        return simpledialog.askstring(APP_NAME, "Вставьте ссылку vless://")

    def ask_file(self) -> str:
        return filedialog.askopenfilename(
            title="Профиль VLESS",
            filetypes=[("JSON или текст", "*.json *.txt *"), ("Все файлы", "*.*")],
        )

    def error(self, text: str) -> None:
        messagebox.showerror(APP_NAME, text)

    def info(self, text: str) -> None:
        messagebox.showinfo(APP_NAME, text)

    def ask_yes(self, text: str) -> bool:
        return messagebox.askyesno(APP_NAME, text)
