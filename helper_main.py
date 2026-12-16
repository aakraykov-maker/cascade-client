"""Helper process entry. Does not import the GUI."""

from __future__ import annotations

import sys

from engine_helper import (
    install_helper_elevated,
    serve,
    stop_helper_process,
    teardown_vpn_session,
)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    if "--engine-helper" in args:
        return serve()
    if "--stop-helper" in args:
        teardown_vpn_session(timeout=20.0)
        stop_helper_process(timeout=12.0)
        return 0
    if "--install-helper" in args:
        return install_helper_elevated()
    return 2
