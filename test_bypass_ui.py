"""Exceptions paste and the one reject message. Fake controller, no tunnel."""

from __future__ import annotations

import sys
from tempfile import TemporaryDirectory
from pathlib import Path

import tkinter as tk

import app as appmod
import i18n
import store
from ui import CONTROL_MASK, Switch, VK_V, read_clipboard

REASON_CODES = (
    "bad_label",
    "bad_cidr",
    "default_route",
    "empty",
    "idna",
    "ip_literal",
    "localhost",
    "overlap_tun",
    "prefix_too_wide",
    "special_address",
    "too_long",
    "too_many",
)


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


class _Event:
    def __init__(self, keycode: int = 0, state: int = 0) -> None:
        self.keycode = keycode
        self.state = state
        self.x_root = 0
        self.y_root = 0


class _FakeController:
    def __init__(self) -> None:
        self.batches: list[tuple[str, str]] = []

    def connect_lock_active(self) -> bool:
        return False

    def on_connect_press(self, _event=None) -> None:
        return None

    def on_connect_release(self, _event=None) -> None:
        return None

    def import_link(self) -> None:
        return None

    def add_bypass(self) -> None:
        return None

    def remove_bypass(self) -> None:
        return None

    def on_lan_direct(self) -> None:
        return None

    def on_autostart(self) -> None:
        return None

    def on_autoconnect(self) -> None:
        return None

    def refresh_list(self) -> None:
        return None

    def refresh_bypass(self) -> None:
        return None

    def repaint_connection(self) -> None:
        return None

    def add_bypass_batch(self, kind: str, text: str) -> bool:
        self.batches.append((kind, text))
        return True

    def remove_bypass_domain(self) -> None:
        return None

    def remove_bypass_cidr(self) -> None:
        return None


def _walk(widget: tk.Misc):
    yield widget
    for child in widget.winfo_children():
        yield from _walk(child)


def _flush(root: tk.Tk) -> None:
    root.update_idletasks()


def test_screen(root: tk.Tk) -> None:
    saved_argv = sys.argv[:]
    sys.argv = [*saved_argv, "--selftest"]
    try:
        ui = appmod.CascadeUI(root, _FakeController())
    finally:
        sys.argv = saved_argv
    ui._show_settings_section("exceptions")
    expect(ui._settings_section == "exceptions", "exceptions section id")
    expect(ui.add_program_btn.cget("text"), "add program button")
    expect(ui.bypass_seg_programs.cget("text") == i18n.t("bypass_programs", store.get_language()), "programs segment")
    expect(ui.bypass_seg_sites.cget("text") == i18n.t("bypass_sites", store.get_language()), "sites segment")
    expect(ui.bypass_seg_ips.cget("text") == i18n.t("bypass_ips", store.get_language()), "ip segment")
    lan_switches = [item for item in _walk(ui.settings_exceptions) if isinstance(item, Switch)]
    other_switches = [item for item in _walk(ui.settings_other) if isinstance(item, Switch)]
    expect(len(lan_switches) == 1, "one switch on exceptions")
    expect(lan_switches[0].variable is ui.lan_direct_var, "lan var on exceptions")
    expect(lan_switches[0].command == ui.controller.on_lan_direct, "lan command")
    expect(all(item.variable is not ui.lan_direct_var for item in other_switches), "lan left other")
    expect(root.bind("<KeyPress>") == "", "paste not on toplevel key")
    expect(root.bind("<Control-v>") == "", "paste not on toplevel control-v")
    expect(root.bind("<Control-V>") == "", "paste not on toplevel control-V")
    expect(root.bind("<Shift-Insert>") == "", "paste not on toplevel shift-insert")
    expect(bool(ui.bypass_entry.bind("<KeyPress>")), "paste bound on entry")
    expect(bool(ui.bypass_entry.bind("<Shift-Insert>")), "shift-insert bound on entry")
    expect(
        ui.bypass_entry._bypass_paste_menu.entrycget(0, "label") == i18n.t("paste", store.get_language()),
        "paste menu label",
    )
    ui.lan_direct_var.set(True)
    ui._show_bypass_segment("sites")
    ui.rebuild()
    expect(bool(ui.lan_direct_var.get()), "rebuild keeps lan")
    expect(ui._bypass_segment == "sites", "rebuild keeps segment")
    typed = "typed.example"
    ui.bypass_entry.insert(0, typed)
    ui.bypass_entry._bypass_on_key(_Event(VK_V, 0))
    _flush(root)
    expect(ui.controller.batches == [], "keycode without control does not add")
    expect(ui.bypass_entry.get() == typed, "rejected key leaves the entry")
    ui.bypass_entry._bypass_on_key(_Event(VK_V, CONTROL_MASK))
    ui.bypass_entry._bypass_on_shift_insert(_Event())
    _flush(root)
    expect(len(ui.controller.batches) == 1, "one add for the paste burst")
    expect(ui.controller.batches[0][0] == "sites", "paste uses the sites segment")
    expect(ui.bypass_entry.get() == typed, "paste does not replace typed text")
    ui.bypass_entry._bypass_on_shift_insert(_Event())
    _flush(root)
    expect(len(ui.controller.batches) == 2, "shift-insert adds once")
    ui.bypass_entry._bypass_paste_menu.invoke(0)
    _flush(root)
    expect(len(ui.controller.batches) == 3, "menu paste adds once")
    ui._show_bypass_segment("ips")
    ui.bypass_add_btn.invoke()
    expect(ui.controller.batches[-1] == ("ips", typed), "add button sends the entry text")
    expect(ui.bypass_entry.get() == "", "accepted entry text is cleared")


class _FakeUI:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.infos: list[str] = []
        self.domains: list[str] = []
        self.cidrs: list[str] = []
        self._domain = ""
        self._cidr = ""

    def error(self, text: str) -> None:
        self.errors.append(text)

    def info(self, text: str) -> None:
        self.infos.append(text)

    def render_bypass_domains(self, items: list[str]) -> None:
        self.domains = list(items)

    def render_bypass_cidrs(self, items: list[str]) -> None:
        self.cidrs = list(items)

    def selected_bypass_domain(self) -> str:
        return self._domain

    def selected_bypass_cidr(self) -> str:
        return self._cidr


def _message_ok(text: str) -> bool:
    if text not in {i18n.t("bypass_not_added", "ru"), i18n.t("bypass_not_added", "en")}:
        return False
    lowered = text.lower()
    return all(code not in lowered for code in REASON_CODES)


def test_batch(root_dir: Path) -> None:
    saved_data = store.data_dir
    saved_path = store.settings_path
    saved_lang = store._language_cache
    store.data_dir = lambda: root_dir  # type: ignore[method-assign]
    store.settings_path = lambda: root_dir / "settings.json"  # type: ignore[method-assign]
    try:
        ui = _FakeUI()
        ctrl = appmod.Controller.__new__(appmod.Controller)
        ctrl.settings = store.default_settings()
        ctrl.ui = ui
        ctrl.reapplies = 0

        def reapply() -> None:
            ctrl.reapplies += 1

        ctrl._reapply_if_connected = reapply  # type: ignore[method-assign]
        ok = ctrl.add_bypass_batch("sites", "example.com, news.example\nnot a domain")
        expect(ok is False, "mixed paste is rejected")
        expect(ctrl.reapplies == 1, "mixed paste reapplies once")
        expect(ctrl.settings["bypass_domains"] == ["example.com", "news.example"], "good domains stored")
        expect(len(ui.errors) == 1 and _message_ok(ui.errors[0]), "one reject message")
        before = ctrl.reapplies
        ok = ctrl.add_bypass_batch("sites", "???, :::")
        expect(ok is False, "bad paste rejected")
        expect(ctrl.reapplies == before, "bad paste does not reapply")
        expect(len(ui.errors) == 2 and _message_ok(ui.errors[1]), "second reject is the same message")
        before = ctrl.reapplies
        ok = ctrl.add_bypass_batch("sites", "example.com, news.example")
        expect(ok is True, "duplicates are not a reject")
        expect(ctrl.reapplies == before, "duplicates do not reapply")
        ok = ctrl.add_bypass_batch("ips", "203.0.113.8, 127.0.0.1")
        expect(ok is False, "bad address rejected")
        expect(ctrl.reapplies == before + 1, "address paste reapplies once")
        expect(ctrl.settings["bypass_cidrs"] == ["203.0.113.8/32"], "bare address stored")
        expect(len(ui.errors) == 3 and _message_ok(ui.errors[2]), "address reject uses the same message")
        ui._domain = ""
        ctrl.remove_bypass_domain()
        expect(ctrl.reapplies == before + 1, "empty remove does not reapply")
        expect(len(ui.infos) == 1, "empty remove asks for a row")
        ui._domain = "example.com"
        ctrl.remove_bypass_domain()
        expect(ctrl.settings["bypass_domains"] == ["news.example"], "domain removed")
        expect(ctrl.reapplies == before + 2, "remove reapplies once")
        ui._cidr = "203.0.113.8/32"
        ctrl.remove_bypass_cidr()
        expect(ctrl.settings["bypass_cidrs"] == [], "cidr removed")
        expect(ctrl.reapplies == before + 3, "cidr remove reapplies once")
    finally:
        store.data_dir = saved_data
        store.settings_path = saved_path
        store._language_cache = saved_lang


def main() -> int:
    expect(i18n.t("bypass_not_added", "ru") == "Эти строки не добавлены.", "ru reject")
    expect(i18n.t("bypass_not_added", "en") == "Those lines were not added.", "en reject")
    expect(i18n.t("paste", "ru") == "Вставить", "ru paste")
    root = tk.Tk()
    root.withdraw()
    previous = ""
    try:
        previous = read_clipboard(root)
        root.clipboard_clear()
        root.clipboard_append("example.com, news.example")
        root.update_idletasks()
        test_screen(root)
    finally:
        try:
            root.clipboard_clear()
            if previous:
                root.clipboard_append(previous)
                root.update_idletasks()
        except tk.TclError:
            pass
        root.destroy()
    with TemporaryDirectory(prefix="cascade-bypass-ui-") as raw:
        test_batch(Path(raw))
    print("bypass ui tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
