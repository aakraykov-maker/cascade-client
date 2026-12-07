"""Qt startup update applies without a confirm click. Offscreen. No network."""

from __future__ import annotations

import os
import sys
from tempfile import TemporaryDirectory

os.environ["CASCADE_SKIP_TUN"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"

_DATA = TemporaryDirectory(prefix="cascade-qt-upd-")
os.environ["CASCADE_DATA_DIR"] = _DATA.name

import store as store_mod  # noqa: E402

store_mod.apply_autostart = lambda enabled: None
store_mod.autostart_is_registered = lambda: False
store_mod.autostart_is_approved = lambda: True
store_mod.autostart_approved_first_byte = lambda: None
store_mod.autostart_run_command = lambda: ""
store_mod.set_autostart_run_command = lambda command: None

from PySide6.QtWidgets import QApplication  # noqa: E402

from connection import ConnState  # noqa: E402
from i18n import t  # noqa: E402
from qt_theme import app_qss  # noqa: E402
from qt_window import MainWindow  # noqa: E402
from pathlib import Path  # noqa: E402
from release_manifest import (  # noqa: E402
    accept_manifest,
    build_manifest,
    manifest_bytes,
    parse_manifest,
)
from update import UpdateCheckStatus, UpdateOffer  # noqa: E402
from version import is_newer, strip_release_tag  # noqa: E402


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


class FakeSession:
    def __init__(self) -> None:
        self.conn = ConnState.DISCONNECTED
        self.last_error = ""
        self.last_error_detail = ""
        self.connected_since = 0.0
        self.on_changed = None

    def connected(self) -> bool:
        return False

    def connecting(self) -> bool:
        return False

    def toggle(self, settings: dict) -> None:
        return None

    def connect(self, settings: dict) -> None:
        return None

    def disconnect(self) -> None:
        return None

    def stats(self) -> dict:
        return {"ok": True, "up_bps": 0, "down_bps": 0, "up_total": 0, "down_total": 0}

    def rtt_ms(self, host: str, port: int) -> int | None:
        return None

    def poll_status(self) -> None:
        return None


def _offer(tag: str) -> UpdateOffer:
    return UpdateOffer(
        version=tag,
        asset_name="Cascade-payload.zip",
        download_url="https://example.invalid/Cascade-payload.zip",
        signature_url="https://example.invalid/Cascade-payload.zip.sig",
        manifest_url="https://example.invalid/manifest.json",
        manifest_sig_url="https://example.invalid/manifest.json.sig",
    )


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(app_qss())

    expect(strip_release_tag("v0.0.4betatest.2") == "0.0.4betatest.2", "one leading v")
    expect(is_newer("v0.0.4betatest.2", "0.0.4betatest.1"), "v-tag is newer")
    with TemporaryDirectory(prefix="cascade-man-qt-") as raw:
        zip_path = Path(raw) / "Cascade-payload.zip"
        zip_path.write_bytes(b"zip-bytes")
        man = parse_manifest(manifest_bytes(build_manifest("0.0.4betatest.2", zip_path)))
        expect(man["version"] == "0.0.4betatest.2", "manifest version has no v")
        accept_manifest(
            man,
            "v0.0.4betatest.2",
            allow_test=True,
            zip_sha=man["zip_sha256"],
            zip_size=man["size"],
            installed="0.0.4betatest.1",
        )

    applied: list[str] = []
    newer = _offer("v0.0.4betatest.9")
    win = MainWindow(
        FakeSession(),
        start_timers=False,
        apply_os_autostart=False,
        update_checker=lambda: UpdateCheckStatus(newer, failed=False),
        update_applier=lambda offer: applied.append(str(offer.version)),
    )
    win.show()
    win._finish_update_check(
        UpdateCheckStatus(newer, failed=False), auto_apply=True, manual=False
    )
    expect(applied == ["v0.0.4betatest.9"], "newer offer applies without a click")
    expect(win.banner.isVisible(), "installing notice shown")
    expect(win.banner.label.text() == t("update_installing", "ru"), "Russian installing notice")
    expect(not win.banner.yes.isVisible(), "no confirm button while installing")
    win.close()

    skipped: list[str] = []
    win2 = MainWindow(
        FakeSession(),
        start_timers=False,
        apply_os_autostart=False,
        update_checker=lambda: UpdateCheckStatus(None, failed=False),
        update_applier=lambda offer: skipped.append(str(offer.version)),
    )
    win2._finish_update_check(
        UpdateCheckStatus(None, failed=False), auto_apply=True, manual=False
    )
    expect(skipped == [], "no offer does not apply")
    win2.close()

    older_applied: list[str] = []
    older = _offer("v0.0.3beta")
    win3 = MainWindow(
        FakeSession(),
        start_timers=False,
        apply_os_autostart=False,
        update_checker=lambda: UpdateCheckStatus(older, failed=False),
        update_applier=lambda offer: older_applied.append(str(offer.version)),
    )
    win3._finish_update_check(
        UpdateCheckStatus(older, failed=False), auto_apply=True, manual=False
    )
    expect(older_applied == [], "older offer does not apply")
    win3.close()

    print("qt update tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
