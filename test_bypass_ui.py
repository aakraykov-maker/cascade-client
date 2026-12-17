"""Exceptions paste and the one reject message. Fake controller, no tunnel."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import app as appmod
import i18n
import store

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
    with TemporaryDirectory(prefix="cascade-bypass-ui-") as raw:
        test_batch(Path(raw))
    print("bypass ui tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
