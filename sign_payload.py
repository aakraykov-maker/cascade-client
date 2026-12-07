"""Sign Cascade-payload.zip with the local Ed25519 key. Private key never printed."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from nacl.signing import SigningKey

from payload_security import verify_detached_signature, zip_entry_unsafe
from release_manifest import MANIFEST_NAME, MANIFEST_SIG_NAME
import zipfile


def key_path() -> Path:
    override = os.environ.get("CASCADE_UPDATE_SIGNING_KEY", "").strip()
    if override:
        return Path(override)
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(root) / "CascadeClient" / "update-signing.key"


def load_signing_key() -> SigningKey:
    path = key_path()
    if not path.is_file():
        raise SystemExit(f"signing key missing: {path}")
    seed = path.read_bytes()
    if len(seed) != 32:
        raise SystemExit("signing key has the wrong length")
    return SigningKey(seed)


def sign_file(zip_path: Path, sig_path: Path | None = None) -> Path:
    dest = sig_path if sig_path is not None else zip_path.with_name(zip_path.name + ".sig")
    payload = zip_path.read_bytes()
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            if zip_entry_unsafe(info.filename):
                raise SystemExit("refusing to sign a zip with unsafe entries")
    signature = load_signing_key().sign(payload).signature
    dest.write_bytes(signature)
    verify_detached_signature(payload, dest.read_bytes())
    man = zip_path.with_name(MANIFEST_NAME)
    if man.is_file():
        raw = man.read_bytes()
        man_sig = zip_path.with_name(MANIFEST_SIG_NAME)
        man_sig.write_bytes(load_signing_key().sign(raw).signature)
        verify_detached_signature(raw, man_sig.read_bytes())
    return dest


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: sign_payload.py <Cascade-payload.zip> [out.sig]", file=sys.stderr)
        return 2
    zip_path = Path(sys.argv[1])
    if not zip_path.is_file():
        print("zip not found", file=sys.stderr)
        return 2
    sig_path = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    written = sign_file(zip_path, sig_path)
    print(f"signed {zip_path.name} -> {written.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
