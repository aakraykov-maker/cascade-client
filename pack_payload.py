"""Zip a PyInstaller collect dir for GitHub. Never packs user settings or secrets."""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

from release_manifest import MANIFEST_NAME, build_manifest, manifest_bytes
from version import APP_VERSION

FORBIDDEN_NAMES = {
    "settings.json",
    "run.json",
    ".env",
    "update-signing.key",
    "github_token.txt",
}
FORBIDDEN_SUFFIXES = {".key", ".env"}
PROFILE_MARK = re.compile(rb"vless://[0-9a-fA-F]{8}-")
DUMMY_VLESS = b"vless://00000000-0000-0000-0000-000000000000@"


def is_forbidden_name(rel: Path) -> bool:
    name = rel.name.lower()
    if name in FORBIDDEN_NAMES:
        return True
    suffix = rel.suffix.lower()
    if suffix in FORBIDDEN_SUFFIXES:
        return True
    parts = {p.lower() for p in rel.parts}
    if "cascadeclient" in parts:
        return True
    return False


def assert_clean_bytes(rel: Path, data: bytes) -> None:
    cleaned = data.replace(DUMMY_VLESS, b"")
    if PROFILE_MARK.search(cleaned):
        raise SystemExit(f"refusing to pack a profile line in {rel.as_posix()}")


def iter_payload_files(src: Path) -> list[tuple[Path, Path]]:
    exe = src / "Cascade.exe"
    if not exe.is_file():
        raise SystemExit("collect dir has no Cascade.exe")
    files: list[tuple[Path, Path]] = []
    for path in src.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(src)
        if is_forbidden_name(rel):
            raise SystemExit(f"refusing to pack {rel.as_posix()}")
        files.append((path, rel))
    return files


def pack_payload(src: Path, dest: Path) -> Path:
    src = src.resolve()
    dest = dest.resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    files = iter_payload_files(src)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, rel in files:
            data = path.read_bytes()
            assert_clean_bytes(rel, data)
            archive.writestr(rel.as_posix(), data)
    man_path = dest.with_name(MANIFEST_NAME)
    man_path.write_bytes(manifest_bytes(build_manifest(APP_VERSION, dest)))
    return dest


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: pack_payload.py <collect-dir> <Cascade-payload.zip>", file=sys.stderr)
        return 2
    pack_payload(Path(sys.argv[1]), Path(sys.argv[2]))
    print("packed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
