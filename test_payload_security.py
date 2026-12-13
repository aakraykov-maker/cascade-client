"""Signature, zip-slip, and update dialog checks. Does not start Cascade.exe."""

from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path

from nacl.signing import SigningKey

import i18n
import payload_security as sec
from payload_security import (
    PayloadError,
    assert_https_url,
    assert_safe_zip,
    verify_detached_signature,
    write_hashed_chunks,
    zip_entry_unsafe,
)


RU_UPDATE = "Вам доступно обновление клиента. Хотите обновиться сейчас?"
EN_UPDATE = "A client update is available. Do you want to update now?"


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _tiny_zip(path: Path, name: str = "hello.txt", data: bytes = b"ok") -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(name, data)


def test_good_and_bad_signature() -> None:
    key = SigningKey.generate()
    original = sec.UPDATE_PUBLIC_KEY_HEX
    sec.UPDATE_PUBLIC_KEY_HEX = key.verify_key.encode().hex()
    try:
        payload = b"cascade-payload-bytes"
        signature = key.sign(payload).signature
        verify_detached_signature(payload, signature)
        flipped = bytearray(payload)
        flipped[0] ^= 0x01
        try:
            verify_detached_signature(bytes(flipped), signature)
        except PayloadError:
            pass
        else:
            raise SystemExit("fail: flipped payload must be rejected")
        bad_sig = bytearray(signature)
        bad_sig[-1] ^= 0x01
        try:
            verify_detached_signature(payload, bytes(bad_sig))
        except PayloadError:
            pass
        else:
            raise SystemExit("fail: flipped signature must be rejected")
    finally:
        sec.UPDATE_PUBLIC_KEY_HEX = original


def test_zip_slip() -> None:
    expect(zip_entry_unsafe("../evil.txt"), "dotdot")
    expect(zip_entry_unsafe("foo/../../x"), "nested dotdot")
    expect(zip_entry_unsafe("C:/Windows/notepad.exe"), "drive")
    expect(zip_entry_unsafe("/abs/path"), "absolute")
    expect(not zip_entry_unsafe("nested/a.txt"), "normal entry")
    with tempfile.TemporaryDirectory(prefix="cascade-zipslip-") as raw:
        td = Path(raw)
        bad = td / "bad.zip"
        _tiny_zip(bad, "../escape.txt", b"nope")
        try:
            assert_safe_zip(bad)
        except PayloadError:
            pass
        else:
            raise SystemExit("fail: zip with .. must be rejected")
        good = td / "good.zip"
        _tiny_zip(good, "nested/a.txt", b"ok")
        assert_safe_zip(good)


def test_urls() -> None:
    ok = (
        "https://api.github.com/repos/aakraykov-maker/cascade-client/releases/latest"
    )
    assert_https_url(ok, require_pinned_repo=True)
    try:
        assert_https_url("https://evil.example/x", require_pinned_repo=False)
    except PayloadError:
        pass
    else:
        raise SystemExit("fail: foreign host must be refused")
    try:
        assert_https_url(
            "https://github.com/other/repo/releases/download/v1/x.zip",
            require_pinned_repo=True,
        )
    except PayloadError:
        pass
    else:
        raise SystemExit("fail: other repo must be refused")
    try:
        assert_https_url("http://github.com/aakraykov-maker/cascade-client/x", require_pinned_repo=True)
    except PayloadError:
        pass
    else:
        raise SystemExit("fail: http must be refused")


def test_check_import_does_not_need_nacl() -> None:
    src = Path(__file__).resolve().parent.joinpath("payload_security.py").read_text(encoding="utf-8")
    head = src.split("class PayloadError", 1)[0]
    expect("from nacl" not in head and "import nacl" not in head, "nacl not imported at module load")
    spec = Path(__file__).resolve().parent.joinpath("Cascade-laptop.spec").read_text(encoding="utf-8")
    expect("_cffi_backend" in spec, "frozen collect includes _cffi_backend")


def test_streaming_download_writes_chunks() -> None:
    chunks = [b"a" * 1000, b"b" * 500, b"c" * 20]
    calls = {"n": 0}

    def read(_size: int) -> bytes:
        calls["n"] += 1
        if not chunks:
            return b""
        return chunks.pop(0)

    with tempfile.TemporaryDirectory(prefix="cascade-stream-") as raw:
        dest = Path(raw) / "Cascade-payload.zip"
        size, digest = write_hashed_chunks(read, dest)
        body = dest.read_bytes()
    expect(calls["n"] >= 4, "reader was called per chunk plus the empty end")
    expect(body == (b"a" * 1000) + (b"b" * 500) + (b"c" * 20), "chunks were written in order")
    expect(size == len(body), "reported size is the file size")
    expect(len(digest) == 64, "sha256 hex")
    expect(isinstance(size, int), "stream helper returns a size, not the body")
    src = Path(__file__).resolve().parent.joinpath("payload_security.py").read_text(encoding="utf-8")
    helper = src.split("def write_hashed_chunks", 1)[1].split("def download_to_file", 1)[0]
    expect("b\"\".join" not in helper and "return b" not in helper, "chunk writer does not return the body")
    downloader = src.split("def download_to_file", 1)[1].split("def find_named_asset", 1)[0]
    expect("write_hashed_chunks" in downloader, "payload download streams to a file")
    expect("return b\"\".join" not in downloader, "payload download does not join the body")


def test_dialog_strings() -> None:
    expect(i18n.t("update_body", "ru") == RU_UPDATE, "ru update_body")
    expect(i18n.t("update_body", "en") == EN_UPDATE, "en update_body")
    expect("{version}" not in i18n.t("update_body", "ru"), "ru has no version slot")
    expect("{version}" not in i18n.t("update_body", "en"), "en has no version slot")
    ui_src = Path(__file__).resolve().parent.joinpath("ui.py").read_text(encoding="utf-8")
    expect('i18n_t("update_body", lang)' in ui_src, "ui uses update_body")
    expect(".format(version=" not in ui_src, "ui must not inject version into the dialog")


def main() -> int:
    test_good_and_bad_signature()
    test_zip_slip()
    test_urls()
    test_check_import_does_not_need_nacl()
    test_streaming_download_writes_chunks()
    test_dialog_strings()
    print("payload security tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
