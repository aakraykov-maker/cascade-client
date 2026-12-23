"""Bypass domain and CIDR lists in settings.json. Temp dir only."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import store


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    with TemporaryDirectory(prefix="cascade-bypass-store-") as raw:
        root = Path(raw)
        store.data_dir = lambda: root  # type: ignore[method-assign]
        store.settings_path = lambda: root / "settings.json"  # type: ignore[method-assign]
        store._language_cache = None
        store.LOAD_WARNING = ""
        path = store.settings_path()

        dirty = store.default_settings()
        dirty["bypass_domains"] = ["*.Example.RU", "not a domain", "neighbor.test"]
        dirty["bypass_cidrs"] = ["999.999.999.999", "203.0.113.0/24"]
        dirty["bypass_exes"] = [r"C:\Games\old.exe", "notes.txt"]
        dirty["lan_direct"] = True
        path.write_text(json.dumps(dirty), encoding="utf-8")
        store._language_cache = None
        loaded = store.load_settings()
        expect(
            loaded["bypass_domains"] == ["example.ru", "neighbor.test"],
            "load normalizes wildcard and drops invalid neighbor",
        )
        expect(loaded["bypass_cidrs"] == ["203.0.113.0/24"], "load drops invalid cidr")
        expect(
            loaded["bypass_exes"] == [{"path": r"C:\Games\old.exe", "children": False}],
            "bypass_exes still load",
        )
        expect(loaded["lan_direct"] is True, "lan_direct kept")

        data = store.default_settings()
        data["bypass_domains"] = ["*.Example.RU"]
        store.save_settings(data)
        saved = json.loads(path.read_text(encoding="utf-8"))
        expect(saved["bypass_domains"] == ["example.ru"], "save stores normalized domain")
        store._language_cache = None
        reloaded = store.load_settings()
        expect(reloaded["bypass_domains"] == ["example.ru"], "saved wildcard reloads as example.ru")

        fresh = store.load_settings()
        expect(store.add_bypass_domain(fresh, "example.ru") is None, "duplicate domain is no-op")
        expect(fresh["bypass_domains"] == ["example.ru"], "duplicate did not grow")
        store.remove_bypass_domain(fresh, "*.EXAMPLE.RU")
        expect(fresh["bypass_domains"] == [], "remove normalized domain")
        store.remove_bypass_domain(fresh, "missing.example")
        expect(fresh["bypass_domains"] == [], "missing domain remove is no-op")

        many = [f"n{index}.example" for index in range(512)]
        capped = store.default_settings()
        capped["bypass_domains"] = list(many)
        store.save_settings(capped)
        store._language_cache = None
        capped = store.load_settings()
        expect(capped["bypass_domains"] == many, "512 domains kept")
        reason = store.add_bypass_domain(capped, "overflow.example")
        expect(reason == "too_many", "513th domain")
        expect(capped["bypass_domains"] == many, "513th did not grow memory")
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        expect(on_disk["bypass_domains"] == many, "513th did not grow disk")

        expect(store.add_bypass_cidr(capped, "198.51.100.10") is None, "add bare ipv4")
        expect(capped["bypass_cidrs"] == ["198.51.100.10/32"], "bare ipv4 stores /32")
        store._language_cache = None
        nets = store.load_settings()
        expect(nets["bypass_cidrs"] == ["198.51.100.10/32"], "bare ipv4 reloads with /32")
        reason = store.add_bypass_cidr(nets, "127.0.0.1")
        expect(reason == "special_address", "loopback rejected")
        expect(nets["bypass_cidrs"] == ["198.51.100.10/32"], "loopback not stored")
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        expect(on_disk["bypass_cidrs"] == ["198.51.100.10/32"], "loopback not on disk")
        expect(store.add_bypass_cidr(nets, "198.51.100.10") is None, "duplicate cidr is no-op")
        expect(nets["bypass_cidrs"] == ["198.51.100.10/32"], "duplicate cidr did not grow")
        store.remove_bypass_cidr(nets, "198.51.100.10")
        expect(nets["bypass_cidrs"] == [], "remove bare ipv4")

        path.write_text(
            json.dumps(
                {
                    "autostart": True,
                    "autoconnect": False,
                    "active_id": "keep",
                    "profiles": [{"id": "keep", "name": "keep", "body": "keep-body"}],
                    "bypass_exes": [r"D:\Tools\game.exe"],
                    "language": "en",
                    "lan_direct": True,
                }
            ),
            encoding="utf-8",
        )
        store._language_cache = None
        old = store.load_settings()
        expect(old["bypass_domains"] == [], "missing domains key loads empty")
        expect(old["bypass_cidrs"] == [], "missing cidrs key loads empty")
        expect(old["lan_direct"] is True, "old lan_direct kept")
        expect(
            old["bypass_exes"] == [{"path": r"D:\Tools\game.exe", "children": False}],
            "old bypass_exes",
        )
        expect(old["active_id"] == "keep", "old profile kept")
        expect([item["id"] for item in old["profiles"]] == ["keep"], "old profiles kept")
        store.add_bypass_exe(old, r"C:\Windows\notepad.exe")
        names = [Path(item["path"]).name.lower() for item in old["bypass_exes"]]
        expect(names == ["game.exe", "notepad.exe"], "bypass_exes add still works")

        twins = store.default_settings()
        store.save_settings(twins)
        store.add_bypass_exe(twins, r"C:\Games\foo.exe")
        store.add_bypass_exe(twins, r"D:\Tools\foo.exe")
        expect(
            [item["path"] for item in twins["bypass_exes"]]
            == [r"C:\Games\foo.exe", r"D:\Tools\foo.exe"],
            "two folders keep the same basename",
        )
        try:
            store.add_bypass_exe(twins, r"c:\games\FOO.EXE")
            raise SystemExit("fail: same full path must stay unique")
        except ValueError:
            pass
        expect(len(twins["bypass_exes"]) == 2, "case-only duplicate did not grow")
        store.remove_bypass_exe(twins, r"C:\Games\foo.exe")
        expect(
            [item["path"] for item in twins["bypass_exes"]] == [r"D:\Tools\foo.exe"],
            "remove one folder leaves the other foo.exe",
        )

        mixed = store.default_settings()
        mixed["bypass_exes"] = ["foo.exe", r"C:\Games\foo.exe"]
        store.save_settings(mixed)
        store._language_cache = None
        mixed = store.load_settings()
        expect(
            [item["path"] for item in mixed["bypass_exes"]] == ["foo.exe", r"C:\Games\foo.exe"],
            "legacy basename and later full path both stay",
        )
        store.add_bypass_exe(mixed, r"D:\Tools\foo.exe")
        expect(
            [item["path"] for item in mixed["bypass_exes"]]
            == ["foo.exe", r"C:\Games\foo.exe", r"D:\Tools\foo.exe"],
            "legacy basename does not block a full-path add",
        )
        store.remove_bypass_exe(mixed, "foo.exe")
        expect(
            [item["path"] for item in mixed["bypass_exes"]]
            == [r"C:\Games\foo.exe", r"D:\Tools\foo.exe"],
            "legacy remove leaves full-path rows",
        )
        mixed["bypass_exes"] = ["foo.exe", "FOO.EXE"]
        store.save_settings(mixed)
        store._language_cache = None
        legacy = store.load_settings()
        expect(
            [item["path"] for item in legacy["bypass_exes"]] == ["foo.exe"],
            "legacy basename uniqueness stays case-insensitive",
        )

    print("bypass store tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
