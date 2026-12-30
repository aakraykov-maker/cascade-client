"""Settings update button and GitHub-only check. Does not start sing-box."""

from __future__ import annotations

from pathlib import Path

from i18n import t
from store import allows_test_update, is_admin_vpn_config
from update import (
    check_for_update,
    check_for_update_status,
    github_latest_payload,
    offer_from_release,
    pick_offer,
)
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
    ui_src = ROOT.joinpath("qt_ui.py").read_text(encoding="utf-8")
    settings_src = ROOT.joinpath("qt_settings.py").read_text(encoding="utf-8")
    expect('t("check_updates")' in settings_src, "settings uses check_updates")
    expect("self._on_check_updates" in ui_src, "button command")
    expect("def _on_check_updates" in ui_src, "handler exists")
    expect("class SettingsPage" in settings_src, "settings area exists")
    expect('t("check_updates")' in settings_src, "button in settings")
    expect("self.controller.connect" not in ui_src.split("def _on_check_updates", 1)[1][:800], "handler not connect")


def test_check_avoids_connect_path() -> None:
    update_src = ROOT.joinpath("update.py").read_text(encoding="utf-8")
    for marker in CONNECT_MARKERS:
        expect(marker not in update_src, f"update.py has {marker}")
    expect("api.github.com" in update_src or "list_releases" in update_src, "check talks to GitHub")
    expect("allow_test" in update_src, "test versions are gated")
    flow_src = ROOT.joinpath("update_flow.py").read_text(encoding="utf-8")
    expect("allows_test_update" in flow_src, "update flow uses test-update allow list")
    expect("def check_for_update_status" in update_src, "status helper")
    expect("check_for_update_status" in flow_src, "update flow uses status")
    expect("def begin_update_check" in flow_src, "begin_update_check")
    expect("def begin_update_apply" in flow_src, "begin_update_apply")
    expect("import tkinter" not in flow_src, "update flow does not import tkinter")
    expect("def check_for_update_status" in update_src, "exported")
    expect(callable(check_for_update_status), "status callable")
    expect(callable(check_for_update), "check callable")


def test_status_shape() -> None:
    expect(bool(APP_VERSION), "APP_VERSION")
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
            {
                "name": "manifest.json",
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    "/releases/download/v0.0.2fix/manifest.json"
                ),
            },
            {
                "name": "manifest.json.sig",
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    "/releases/download/v0.0.2fix/manifest.json.sig"
                ),
            },
        ],
    }
    offer = offer_from_release(newer, "0.0.2")
    expect(offer is not None, "0.0.2 sees 0.0.2fix")
    expect(offer_from_release(newer, "0.0.2fix") is None, "same version is not an offer")


def _release(tag: str, *, prerelease: bool = False, created: str = "2026-01-01T00:00:00Z") -> dict:
    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": prerelease,
        "published_at": created,
        "created_at": created,
        "assets": [
            {
                "name": "Cascade-payload.zip",
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    f"/releases/download/{tag}/Cascade-payload.zip"
                ),
            },
            {
                "name": "Cascade-payload.zip.sig",
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    f"/releases/download/{tag}/Cascade-payload.zip.sig"
                ),
            },
            {
                "name": "manifest.json",
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    f"/releases/download/{tag}/manifest.json"
                ),
            },
            {
                "name": "manifest.json.sig",
                "browser_download_url": (
                    "https://github.com/aakraykov-maker/cascade-client"
                    f"/releases/download/{tag}/manifest.json.sig"
                ),
            },
        ],
    }


def test_admin_test_channel() -> None:
    admin = {"id": "1", "name": "admin", "body": "vless://00000000-0000-0000-0000-000000000000@h:1#admin"}
    other = {"id": "2", "name": "phone", "body": "vless://00000000-0000-0000-0000-000000000000@h:1#phone"}
    expect(is_admin_vpn_config(admin), "name admin is owner config")
    expect(is_admin_vpn_config({"id": "x", "name": "x", "body": "vless://u@h:1#admin"}), "remark admin")
    expect(not is_admin_vpn_config(other), "other config is not admin")
    expect(not is_admin_vpn_config(None), "missing profile is not admin")
    expect(not is_admin_vpn_config({"id": "x", "name": "administrator", "body": ""}), "administrator is not admin")
    expect(not is_admin_vpn_config({"id": "x", "name": "mylaptop", "body": ""}), "mylaptop is not the admin owner config")
    laptop = {"id": "3", "name": "mylaptop", "body": "vless://00000000-0000-0000-0000-000000000000@h:1#mylaptop"}
    expect(allows_test_update(admin), "admin is on the test-update allow list")
    expect(allows_test_update(laptop), "name mylaptop is on the test-update allow list")
    expect(allows_test_update({"id": "x", "name": "x", "body": "vless://u@h:1#mylaptop"}), "remark mylaptop is on the test-update allow list")
    expect(allows_test_update({"id": "x", "name": "LapTopRazLom", "body": ""}), "name LapTopRazLom is on the test-update allow list")
    expect(allows_test_update({"id": "x", "name": "x", "body": "vless://u@h:1#laptoprazlom"}), "remark LapTopRazLom is on the test-update allow list")
    expect(not allows_test_update(other), "phone is not on the test-update allow list")
    expect(not allows_test_update({"id": "x", "name": "mylaptops", "body": ""}), "mylaptops substring is not allowed")
    expect(not allows_test_update({"id": "x", "name": "my", "body": "vless://u@h:1#notmylaptop"}), "partial mylaptop is not allowed")

    stable = _release("v0.0.3beta", prerelease=False, created="2026-02-01T00:00:00Z")
    test = _release("v0.0.3betatest", prerelease=True, created="2026-03-01T00:00:00Z")
    older = _release("v0.0.2fix7", prerelease=False, created="2026-01-01T00:00:00Z")
    releases = [test, stable, older]

    admin_from_beta = pick_offer(releases, "0.0.3beta", allow_test=True)
    expect(admin_from_beta is not None, "admin is offered the test version")
    expect(admin_from_beta.version == "v0.0.3betatest", "admin offer is 0.0.3betatest")

    user_from_beta = pick_offer(releases, "0.0.3beta", allow_test=False)
    expect(user_from_beta is None, "non-admin is not offered the test version")

    admin_from_old = pick_offer(releases, "0.0.2fix7", allow_test=True)
    expect(admin_from_old is not None and admin_from_old.version == "v0.0.3betatest", "admin picks newest test")

    user_from_old = pick_offer(releases, "0.0.2fix7", allow_test=False)
    expect(user_from_old is not None, "non-admin still gets a newer non-test")
    expect(user_from_old.version == "v0.0.3beta", "non-admin offer is 0.0.3beta")

    everyone_newer_stable = pick_offer(
        [_release("v0.0.4", prerelease=False, created="2026-04-01T00:00:00Z"), test, stable],
        "0.0.3beta",
        allow_test=False,
    )
    expect(everyone_newer_stable is not None, "newer non-test is offered")
    expect(everyone_newer_stable.version == "v0.0.4", "everyone gets 0.0.4")
    admin_newer_stable = pick_offer(
        [_release("v0.0.4", prerelease=False, created="2026-04-01T00:00:00Z"), test, stable],
        "0.0.3beta",
        allow_test=True,
    )
    expect(admin_newer_stable is not None and admin_newer_stable.version == "v0.0.4", "admin also gets newer non-test")

    latest = github_latest_payload(releases)
    expect(latest is not None, "old latest path finds a release")
    expect(str(latest.get("tag_name")) == "v0.0.3beta", "old clients do not select the test prerelease")
    old_offer = offer_from_release(latest, "0.0.2fix7")
    expect(old_offer is not None and old_offer.version == "v0.0.3beta", "old latest offer is non-test")

    numbered = _release("v0.0.3betatest.1", prerelease=True, created="2026-03-02T00:00:00Z")
    numbered_set = [numbered, test, stable]
    admin_numbered = pick_offer(numbered_set, "0.0.3beta", allow_test=True)
    expect(admin_numbered is not None, "admin is offered numbered test")
    expect(admin_numbered.version == "v0.0.3betatest.1", "admin numbered offer is 0.0.3betatest.1")
    user_numbered = pick_offer(numbered_set, "0.0.3beta", allow_test=False)
    expect(user_numbered is None, "non-admin is not offered numbered test")
    junk = _release("v0.0.3beta-rc1", prerelease=True, created="2026-03-03T00:00:00Z")
    expect(pick_offer([junk, stable], "0.0.3beta", allow_test=True) is None, "non-test prerelease hidden from admin")
    expect(pick_offer([junk, stable], "0.0.3beta", allow_test=False) is None, "non-test prerelease hidden from user")
    bare = _release("v9.9.9", prerelease=False, created="2026-05-01T00:00:00Z")
    bare["assets"] = [
        asset for asset in bare["assets"] if not str(asset["name"]).startswith("manifest")
    ]
    expect(offer_from_release(bare, "0.0.1") is None, "manifest required")


def test_config_allowed_version() -> None:
    latest = _release("v0.1.7release", prerelease=False, created="2026-12-20T00:00:00Z")
    newest_test = _release("v0.1.7releasetest.3", prerelease=True, created="2026-12-31T00:00:00Z")
    older_test = _release("v0.1.7releasetest.1", prerelease=True, created="2026-12-21T00:00:00Z")
    newer_latest = _release("v0.1.8release", prerelease=False, created="2027-01-01T00:00:00Z")
    set_test_ahead = [newest_test, older_test, latest]
    set_latest_ahead = [newer_latest, newest_test, latest]

    admin_test = pick_offer(set_test_ahead, "0.1.7release", allow_test=True)
    expect(admin_test is not None, "test-allow is offered the newest test")
    expect(admin_test.version == "v0.1.7releasetest.3", "test-allow takes newest test when newer than Latest")

    admin_latest = pick_offer(set_latest_ahead, "0.1.7release", allow_test=True)
    expect(admin_latest is not None, "test-allow is offered Latest when it is newer")
    expect(admin_latest.version == "v0.1.8release", "test-allow takes Latest when Latest is newer than the newest test")

    ordinary = pick_offer(set_test_ahead, "0.1.6release", allow_test=False)
    expect(ordinary is not None, "ordinary config is offered Latest")
    expect(ordinary.version == "v0.1.7release", "ordinary config ignores a newer test prerelease")

    downgrade = pick_offer(set_test_ahead, "0.1.7releasetest.2", allow_test=False)
    expect(downgrade is not None, "ordinary config on a test build is still offered")
    expect(downgrade.version == "v0.1.7release", "ordinary config is offered Latest even when that is older")

    expect(
        pick_offer(set_test_ahead, "0.1.7releasetest.3", allow_test=True) is None,
        "equal newest test is not offered",
    )
    expect(
        pick_offer(set_test_ahead, "0.1.7release", allow_test=False) is None,
        "equal Latest is not offered",
    )
    expect(
        pick_offer(set_latest_ahead, "0.1.8release", allow_test=True) is None,
        "test-allow equal to newer Latest is not offered",
    )
    older_only = pick_offer([latest], "0.1.7releasetest.2", allow_test=True)
    expect(older_only is not None and older_only.version == "v0.1.7release", "test-allow still takes Latest when no test exists")


def main() -> int:
    test_settings_control()
    test_check_avoids_connect_path()
    test_status_shape()
    test_admin_test_channel()
    test_config_allowed_version()
    print("update check tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
