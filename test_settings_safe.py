"""Atomic settings and corrupt-file restore from .bak. Temp dir only."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import store
from i18n import t


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    with TemporaryDirectory(prefix="cascade-settings-") as raw:
        root = Path(raw)
        store.data_dir = lambda: root  # type: ignore[method-assign]
        store.settings_path = lambda: root / "settings.json"  # type: ignore[method-assign]
        store._language_cache = None
        store.LOAD_WARNING = ""
        data = store.default_settings()
        data["profiles"] = [
            {"id": "keep", "name": "keep", "body": "keep-body"},
        ]
        data["active_id"] = "keep"
        data["language"] = "en"
        store.save_settings(data)
        path = store.settings_path()
        bak = path.with_name("settings.json.bak")
        expect(path.is_file(), "settings written")
        store.save_settings(data)
        expect(bak.is_file(), "bak written on second save")
        store._language_cache = None
        expect(store.get_language() == "en", "language from file")
        path.write_text(
            json.dumps(
                {
                    "language": "ru",
                    "active_id": "keep",
                    "profiles": [{"id": "keep", "name": "keep", "body": "keep-body"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        expect(store.get_language() == "en", "language stays cached")
        store.set_language("ru")
        expect(store.get_language() == "ru", "set_language updates cache")
        path.write_text("{not-json", encoding="utf-8")
        store._language_cache = None
        loaded = store.load_settings()
        expect(store.LOAD_WARNING == t("settings_corrupt", "ru"), "russian warning")
        expect([p["id"] for p in loaded["profiles"]] == ["keep"], "profiles restored from bak")
        expect(loaded["active_id"] == "keep", "active_id restored")
        expect("keep-body" in [p.get("body") for p in loaded["profiles"]], "profile body from bak")
        aside = list(root.glob("settings.corrupt-*.json"))
        expect(len(aside) == 1, "corrupt file moved aside")
    print("settings safe tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
