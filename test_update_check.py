"""Settings update button and GitHub-only check. Does not start sing-box."""

from __future__ import annotations

from pathlib import Path

from i18n import t
from update import check_for_update, check_for_update_status, offer_from_release
from version import APP_VERSION, is_newer


ROOT = Path(__file__).resolve().parent
CONNECT_MARKERS = (
    "from app",
    "import app",
    "from engine",
    "import engine",
    "from engine_helper",
    "import engine_helper",
    ".connect(",
    "helper_call",
    "install_helper",
    "write_runtime_config",
    "ensure_engine",
)


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def test_settings_control() -> None:
    expect(t("check_updates", "ru") == "Проверить обновления", "ru button")
    expect(t("check_updates", "en") == "Check for updates", "en button")
    expect(t("update_none", "ru") == "Обновлений нет.", "ru none")
    expect(t("update_none", "en") == "No updates.", "en none")
    expect(t("update_check_failed", "ru") == "Не удалось проверить обновления.", "ru fail")
    expect(
        t("update_check_failed", "en") == "Could not check for updates.",
        "en fail",
    )
    ui_src = ROOT.joinpath("ui.py").read_text(encoding="utf-8")
    expect('t("check_updates")' in ui_src, "settings uses check_updates")
    expect("self._on_check_updates" in ui_src, "button command")
    expect("def _on_check_updates" in ui_src, "handler exists")
    expect("def _build_settings" in ui_src, "settings area exists")
    settings_fn = ui_src.split("def _build_settings", 1)[1]
    cut = settings_fn.find("\n    def ")
    settings_fn = settings_fn if cut < 0 else settings_fn[:cut]
    expect('t("check_updates")' in settings_fn, "button in settings")
    expect("self.controller.connect" not in ui_src.split("def _on_check_updates", 1)[1][:800], "handler not connect")


def test_check_avoids_connect_path() -> None:
    update_src = ROOT.joinpath("update.py").read_text(encoding="utf-8")
    for marker in CONNECT_MARKERS:
        expect(marker not in update_src, f"update.py has {marker}")
    expect("api.github.com" in update_src, "check talks to GitHub")
    expect("def check_for_update_status" in update_src, "status helper")
    expect("check_for_update_status" in ROOT.joinpath("ui.py").read_text(encoding="utf-8"), "ui uses status")
    expect("def check_for_update_status" in update_src, "exported")
    # callable exists
    expect(callable(check_for_update_status), "status callable")
    expect(callable(check_for_update), "check callable")


def test_status_shape() -> None:
    expect(APP_VERSION == "0.0.2fix8", "APP_VERSION stays 0.0.2fix8")
    expect(is_newer("0.0.2fix", "0.0.2"), "0.0.2fix is newer")
    newer = {
        "tag_name": "v0.0.2fix",
        "assets": [
            {
                "name": "Cascade-payload.zip",
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    "/releases/download/v0.0.2fix/Cascade-payload.zip"
                ),
            },
            {
                "name": "Cascade-payload.zip.sig",
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    "/releases/download/v0.0.2fix/Cascade-payload.zip.sig"
                ),
            },
        ],
    }
    offer = offer_from_release(newer, "0.0.2")
    expect(offer is not None, "0.0.2 sees 0.0.2fix")
    expect(offer_from_release(newer, "0.0.2fix") is None, "same version is not an offer")


def main() -> int:
    test_settings_control()
    test_check_avoids_connect_path()
    test_status_shape()
    print("update check tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
