"""Profile add/remove. Dummy bodies only. Does not start a tunnel."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import store


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    with TemporaryDirectory(prefix="cascade-store-") as raw:
        store.data_dir = lambda: Path(raw)  # type: ignore[method-assign]
        store.settings_path = lambda: Path(raw) / "settings.json"  # type: ignore[method-assign]
        data = store.default_settings()
        data["profiles"] = [
            {"id": "keep", "name": "keep", "body": "keep-body"},
            {"id": "gone", "name": "gone", "body": "gone-body"},
        ]
        data["active_id"] = "gone"
        store.remove_profile(data, "gone")
        expect([p["id"] for p in data["profiles"]] == ["keep"], "only chosen row removed")
        expect(data["active_id"] == "keep", "active_id moved off deleted id")
        store.remove_profile(data, "keep")
        expect(data["profiles"] == [], "last profile removed")
        expect(data["active_id"] == "", "active_id cleared")
        expect(store.is_admin_vpn_config({"id": "a", "name": "admin", "body": "x"}), "stored name admin")
        expect(
            not store.is_admin_vpn_config({"id": "b", "name": "phone", "body": "vless://u@h:1#phone"}),
            "phone config is not admin",
        )
    src = Path(__file__).with_name("qt_servers.py").read_text(encoding="utf-8")
    expect("delete_config" in src, "home list has delete control")
    app = Path(__file__).with_name("app.py").read_text(encoding="utf-8")
    expect("def delete_profile" in app, "controller delete")
    expect("_delete_profile_now" in app, "delete after disconnect")
    print("store profile tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
