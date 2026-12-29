"""Packer refuses user settings. Does not start a tunnel."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from pack_payload import is_forbidden_name, pack_payload


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def main() -> int:
    expect(is_forbidden_name(Path("settings.json")), "settings.json forbidden")
    expect(is_forbidden_name(Path("run.json")), "run.json forbidden")
    expect(is_forbidden_name(Path("update-signing.key")), "key forbidden")
    expect(not is_forbidden_name(Path("Cascade.exe")), "exe allowed")
    expect(not is_forbidden_name(Path("_internal/updater.py")), "updater allowed")
    with TemporaryDirectory(prefix="cascade-pack-") as raw:
        src = Path(raw) / "collect"
        src.mkdir()
        (src / "Cascade.exe").write_bytes(b"fake-exe")
        (src / "_internal").mkdir()
        (src / "_internal" / "updater.py").write_text("ok", encoding="utf-8")
        dest = Path(raw) / "Cascade-payload.zip"
        pack_payload(src, dest)
        expect(dest.is_file() and dest.stat().st_size > 0, "zip written")
        (src / "settings.json").write_text("{}", encoding="utf-8")
        try:
            pack_payload(src, dest)
        except SystemExit:
            pass
        else:
            raise SystemExit("fail: settings.json must be refused")
        (src / "settings.json").unlink()
        (src / "_internal" / "leak.txt").write_bytes(
            b"hysteria2://hy2-unit-auth@203.0.113.10:41821/?insecure=1#x"
        )
        try:
            pack_payload(src, dest)
        except SystemExit:
            pass
        else:
            raise SystemExit("fail: hysteria2 link must be refused")
    print("pack payload tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
