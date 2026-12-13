"""Signed manifest checks. Does not download or start the client."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from nacl.signing import SigningKey

import payload_security as sec
from payload_security import PayloadError
from release_manifest import (
    CHANNEL_STABLE,
    CHANNEL_TEST,
    check_manifest,
    load_signed_manifest,
    manifest_bytes,
    manifest_document,
)


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _signed(root: Path, key: SigningKey, document: dict) -> tuple[Path, Path, Path]:
    zip_path = root / "Cascade-payload.zip"
    if not zip_path.is_file():
        zip_path.write_bytes(b"payload-bytes")
    blob = manifest_bytes(document)
    manifest_path = root / "manifest.json"
    sig_path = root / "manifest.json.sig"
    manifest_path.write_bytes(blob)
    sig_path.write_bytes(key.sign(blob).signature)
    return manifest_path, sig_path, zip_path


def main() -> int:
    key = SigningKey.generate()
    original = sec.UPDATE_PUBLIC_KEY_HEX
    sec.UPDATE_PUBLIC_KEY_HEX = key.verify_key.encode().hex()
    try:
        with TemporaryDirectory(prefix="cascade-manifest-") as raw:
            root = Path(raw)
            zip_path = root / "Cascade-payload.zip"
            zip_path.write_bytes(b"payload-bytes-for-manifest")
            good = manifest_document("v0.0.4betatest.19", CHANNEL_TEST, zip_path)
            manifest_path, sig_path, zip_path = _signed(root, key, good)
            loaded = load_signed_manifest(manifest_path, sig_path)
            check_manifest(
                loaded,
                tag="v0.0.4betatest.19",
                allow_test=True,
                zip_path=zip_path,
            )
            try:
                check_manifest(loaded, tag="v0.0.4betatest.20", allow_test=True, zip_path=zip_path)
            except PayloadError as exc:
                expect("version" in str(exc), "version error mentions version")
            else:
                raise SystemExit("fail: version must equal tag")
            try:
                check_manifest(loaded, tag="v0.0.4betatest.19", allow_test=False, zip_path=zip_path)
            except PayloadError as exc:
                expect("channel" in str(exc), "test channel blocked without allow")
            else:
                raise SystemExit("fail: test channel must be refused when not allowed")
            stable = manifest_document("0.0.4beta", CHANNEL_STABLE, zip_path)
            stable_path, stable_sig, _zip = _signed(root, key, stable)
            stable_doc = load_signed_manifest(stable_path, stable_sig)
            check_manifest(stable_doc, tag="0.0.4beta", allow_test=False, zip_path=zip_path)
            bad_channel = dict(good)
            bad_channel["channel"] = "nightly"
            bad_path, bad_sig, _zip = _signed(root, key, bad_channel)
            try:
                check_manifest(
                    load_signed_manifest(bad_path, bad_sig),
                    tag="v0.0.4betatest.19",
                    allow_test=True,
                    zip_path=zip_path,
                )
            except PayloadError as exc:
                expect("channel" in str(exc), "unknown channel")
            else:
                raise SystemExit("fail: unknown channel must be rejected")
            flipped = dict(good)
            flipped["zip_sha256"] = "0" * 64
            flip_path, flip_sig, _zip = _signed(root, key, flipped)
            try:
                check_manifest(
                    load_signed_manifest(flip_path, flip_sig),
                    tag="v0.0.4betatest.19",
                    allow_test=True,
                    zip_path=zip_path,
                )
            except PayloadError as exc:
                expect("hash" in str(exc), "hash mismatch")
            else:
                raise SystemExit("fail: hash mismatch must be rejected")
            sized = dict(good)
            sized["size"] = int(good["size"]) + 1
            size_path, size_sig, _zip = _signed(root, key, sized)
            try:
                check_manifest(
                    load_signed_manifest(size_path, size_sig),
                    tag="v0.0.4betatest.19",
                    allow_test=True,
                    zip_path=zip_path,
                )
            except PayloadError as exc:
                expect("size" in str(exc), "size mismatch")
            else:
                raise SystemExit("fail: size mismatch must be rejected")
            try:
                load_signed_manifest(root / "missing.json")
            except PayloadError as exc:
                expect("manifest" in str(exc), "missing manifest")
            else:
                raise SystemExit("fail: manifest required")
            tampered = bytearray(manifest_path.read_bytes())
            tampered[-3] ^= 0x01
            manifest_path.write_bytes(bytes(tampered))
            try:
                load_signed_manifest(manifest_path, sig_path)
            except (PayloadError, json.JSONDecodeError):
                pass
            else:
                raise SystemExit("fail: tampered manifest must be rejected")
    finally:
        sec.UPDATE_PUBLIC_KEY_HEX = original
    print("release manifest tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
