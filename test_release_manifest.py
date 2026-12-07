"""Signed update manifest rules. Does not start a tunnel."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from nacl.signing import SigningKey

import payload_security as sec
from release_manifest import (
    accept_manifest,
    build_manifest,
    channel_for_version,
    manifest_bytes,
    parse_manifest,
    verify_manifest,
)
from updater import _finish_install, prev_install_dir


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    expect(channel_for_version("0.0.4betatest.1") == "test", "test channel")
    expect(channel_for_version("0.0.4") == "stable", "stable channel")
    key = SigningKey.generate()
    original = sec.UPDATE_PUBLIC_KEY_HEX
    sec.UPDATE_PUBLIC_KEY_HEX = key.verify_key.encode().hex()
    try:
        with TemporaryDirectory(prefix="cascade-man-") as raw:
            root = Path(raw)
            zip_path = root / "Cascade-payload.zip"
            zip_path.write_bytes(b"zip-bytes")
            man = build_manifest("0.0.4betatest.1", zip_path)
            raw_man = manifest_bytes(man)
            parsed = parse_manifest(raw_man)
            sig = key.sign(raw_man).signature
            verified = verify_manifest(raw_man, sig)
            expect(verified == parsed, "signed manifest")
            expect(parsed["version"] == "0.0.4betatest.1", "manifest has no leading v")
            accept_manifest(
                parsed,
                "v0.0.4betatest.1",
                allow_test=True,
                zip_sha=parsed["zip_sha256"],
                zip_size=parsed["size"],
                installed="0.0.4beta",
            )
            try:
                accept_manifest(
                    parsed,
                    "v0.0.4betatest.1",
                    allow_test=False,
                    zip_sha=parsed["zip_sha256"],
                    zip_size=parsed["size"],
                    installed="0.0.4beta",
                )
            except Exception:
                pass
            else:
                raise SystemExit("fail: test channel must be rejected")
            swapped = dict(parsed)
            swapped["channel"] = "stable"
            try:
                accept_manifest(
                    swapped,
                    "v0.0.4betatest.1",
                    allow_test=True,
                    zip_sha=parsed["zip_sha256"],
                    zip_size=parsed["size"],
                    installed="0.0.4beta",
                )
            except Exception:
                pass
            else:
                raise SystemExit("fail: channel swap must be rejected")
            try:
                accept_manifest(
                    parsed,
                    "v9.9.9",
                    allow_test=True,
                    zip_sha=parsed["zip_sha256"],
                    zip_size=parsed["size"],
                    installed="0.0.4beta",
                )
            except Exception:
                pass
            else:
                raise SystemExit("fail: tag/manifest version mismatch")
            try:
                accept_manifest(
                    parsed,
                    "v0.0.4betatest.1",
                    allow_test=True,
                    zip_sha="0" * 64,
                    zip_size=parsed["size"],
                    installed="0.0.4beta",
                )
            except Exception:
                pass
            else:
                raise SystemExit("fail: zip mismatch")
            try:
                accept_manifest(
                    parsed,
                    "v0.0.4betatest.1",
                    allow_test=True,
                    zip_sha=parsed["zip_sha256"],
                    zip_size=parsed["size"],
                    installed="9.9.9",
                )
            except Exception:
                pass
            else:
                raise SystemExit("fail: downgrade")

            install = root / "Cascade"
            install.mkdir()
            (install / "old.txt").write_text("prev", encoding="utf-8")
            src = root / "payload"
            src.mkdir()
            (src / "Cascade.exe").write_bytes(b"new")
            (src / "ok.txt").write_text("ok", encoding="utf-8")

            def boom(_src, _dest):
                raise OSError("copy failed")

            import updater as upd

            orig = upd.copy_files
            retry = upd.COPY_RETRY_SEC
            upd.copy_files = boom  # type: ignore[method-assign]
            upd.COPY_RETRY_SEC = -1
            try:
                code = _finish_install(src, install, "0.0.4betatest.1")
            finally:
                upd.copy_files = orig
                upd.COPY_RETRY_SEC = retry
            expect(code == 1, "failed copy returns 1")
            expect((install / "old.txt").read_text(encoding="utf-8") == "prev", "restored previous")
            expect(prev_install_dir(install).exists(), "prev snapshot kept")
    finally:
        sec.UPDATE_PUBLIC_KEY_HEX = original
    print("release manifest tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def test_main() -> None:
    assert main() == 0
