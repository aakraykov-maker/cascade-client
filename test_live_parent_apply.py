"""Live UI pid must not abort payload copy. Does not start the real client."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from nacl.signing import SigningKey

import payload_security as sec
from payload_security import sibling_sig_path
from updater import test_live_parent_applies


def main() -> int:
    original = sec.UPDATE_PUBLIC_KEY_HEX
    key = SigningKey.generate()
    sec.UPDATE_PUBLIC_KEY_HEX = key.verify_key.encode().hex()
    launched: list[object] = []
    real_popen = subprocess.Popen

    def fake_popen(cmd, **kwargs):
        launched.append((list(cmd), kwargs))

        class Proc:
            pid = 1

        return Proc()

    try:
        with tempfile.TemporaryDirectory(prefix="cascade-live-parent-") as raw:
            td = Path(raw)
            install = td / "install"
            install.mkdir()
            (install / "keep.txt").write_text("keep-me", encoding="utf-8")
            zip_path = td / "tiny.zip"
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("hello.txt", "from-zip")
            sig_path = sibling_sig_path(zip_path)
            sig_path.write_bytes(key.sign(zip_path.read_bytes()).signature)
            subprocess.Popen = fake_popen  # type: ignore[method-assign]
            try:
                code = test_live_parent_applies(td, install, launched, real_popen)
            finally:
                subprocess.Popen = real_popen  # type: ignore[method-assign]
            if code != 0:
                return 1
    finally:
        sec.UPDATE_PUBLIC_KEY_HEX = original
        subprocess.Popen = real_popen  # type: ignore[method-assign]
    print("test_live_parent_applies ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
