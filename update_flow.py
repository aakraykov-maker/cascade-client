from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import update as update_mod
from client_log import gui_logger
from store import active_profile, allows_test_update


def install_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return root / "Programs" / "Cascade"


def allow_test_for_settings(settings: object) -> bool:
    profile = active_profile(settings) if isinstance(settings, dict) else None
    return allows_test_update(profile)


def begin_update_check(
    *,
    manual: bool,
    local_version: str,
    allow_test: bool,
    post,
    on_finished,
) -> None:
    def work() -> None:
        offer = None
        failed = False
        try:
            status = update_mod.check_for_update_status(
                local_version,
                allow_test=allow_test,
            )
            offer = status.offer
            failed = bool(status.failed)
        except Exception:
            gui_logger().exception("update check failed")
            failed = True
        post(lambda o=offer, f=failed, m=manual: on_finished(o, f, m))

    threading.Thread(target=work, daemon=True).start()


def begin_update_apply(
    *,
    offer,
    install_dir: Path,
    allow_test: bool,
    post,
    on_stage,
    on_failed,
) -> None:
    def work() -> None:
        try:
            def report(name: str, done: int, total: int) -> None:
                def tick(n=name, d=done, t=total) -> None:
                    on_stage(n, d, t)

                post(tick)

            update_mod.apply_update(
                offer,
                install_dir,
                on_stage=report,
                allow_test=allow_test,
            )
        except Exception:
            gui_logger().exception("update apply failed")
            post(lambda: on_failed())

    threading.Thread(target=work, daemon=True).start()
