"""Load update from sibling Cascade.exe PYZ; call the same check the GUI button uses."""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import importlib.util
import marshal
import os
import ssl
import struct
import sys
import traceback
import types
import urllib.request
import zlib
from pathlib import Path

COOKIE_MAGIC = b"MEI\014\013\012\013\016"
COOKIE_FORMAT = "!8sIIII64s"
COOKIE_LENGTH = struct.calcsize(COOKIE_FORMAT)
TOC_FORMAT = "!IIIIBc"
TOC_LENGTH = struct.calcsize(TOC_FORMAT)
PYZ_MAGIC = b"PYZ\0"


def log_path() -> Path:
    return Path(os.environ.get("TEMP") or ".") / "cascade-installed-check.txt"


def write_log(lines: list[str]) -> None:
    path = log_path()
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_pkg(exe: Path) -> bytes:
    raw = exe.read_bytes()
    cookie_at = raw.rfind(COOKIE_MAGIC)
    if cookie_at < 0:
        raise RuntimeError("no pkg cookie")
    _magic, archive_length, toc_offset, toc_length, _pyvers, _pylib = struct.unpack(
        COOKIE_FORMAT, raw[cookie_at : cookie_at + COOKIE_LENGTH]
    )
    end = cookie_at + COOKIE_LENGTH
    start = end - archive_length
    toc_data = raw[start + toc_offset : start + toc_offset + toc_length]
    toc: dict[str, tuple] = {}
    cur = 0
    while cur < len(toc_data):
        entry_length, entry_offset, data_length, _uncomp, compression_flag, typecode = struct.unpack(
            TOC_FORMAT, toc_data[cur : cur + TOC_LENGTH]
        )
        cur += TOC_LENGTH
        name_length = entry_length - TOC_LENGTH
        name = toc_data[cur : cur + name_length].rstrip(b"\0").decode("utf-8")
        cur += name_length
        toc[name] = (entry_offset, data_length, compression_flag, typecode.decode("ascii"))
    pyz_name = next(n for n in toc if str(n).endswith(".pyz") or toc[n][3] == "z")
    entry_offset, data_length, compression_flag, _tc = toc[pyz_name]
    blob = raw[start + entry_offset : start + entry_offset + data_length]
    if compression_flag:
        blob = zlib.decompress(blob)
    return blob


class PyzLoader(importlib.abc.Loader):
    def __init__(self, pyz: bytes, toc: dict, name: str, kind: int):
        self.pyz = pyz
        self.toc = toc
        self.name = name
        self.kind = kind

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        typecode, entry_offset, entry_length = self.toc[self.name]
        obj = zlib.decompress(self.pyz[entry_offset : entry_offset + entry_length])
        code = marshal.loads(obj)
        if self.kind in (1, 3):
            pkg_dir = os.path.join(sys._MEIPASS, self.name.replace(".", os.path.sep))
            module.__path__ = [pkg_dir]
            module.__package__ = self.name
        exec(code, module.__dict__)


class PyzFinder(importlib.abc.MetaPathFinder):
    def __init__(self, pyz: bytes):
        if pyz[:4] != PYZ_MAGIC:
            raise RuntimeError("bad pyz")
        toc_offset = struct.unpack("!i", pyz[8:12])[0]
        self.pyz = pyz
        self.toc = dict(marshal.loads(pyz[toc_offset:]))

    def find_spec(self, fullname, path, target=None):
        entry = self.toc.get(fullname)
        if entry is None:
            return None
        kind = entry[0]
        loader = PyzLoader(self.pyz, self.toc, fullname, kind)
        spec = importlib.util.spec_from_loader(fullname, loader, is_package=kind in (1, 3))
        if spec is not None and kind in (1, 3):
            spec.submodule_search_locations = [
                os.path.join(sys._MEIPASS, fullname.replace(".", os.path.sep))
            ]
        return spec


def main() -> int:
    lines: list[str] = []
    try:
        here = Path(sys.executable).resolve().parent
        exe = here / "Cascade.exe"
        lines.append(f"launcher {sys.executable}")
        lines.append(f"cascade_exe {exe}")
        lines.append(f"cascade_exe_exists {exe.is_file()}")
        lines.append(f"meipass {getattr(sys, '_MEIPASS', '')}")
        lines.append(f"openssl {ssl.OPENSSL_VERSION}")
        proxies = urllib.request.getproxies()
        lines.append(f"proxy_keys {sorted(proxies.keys())}")
        lines.append(f"proxy_set {bool(proxies)}")
        lines.append(f"HTTP_PROXY_set {bool(os.environ.get('HTTP_PROXY') or os.environ.get('http_proxy'))}")
        lines.append(f"HTTPS_PROXY_set {bool(os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy'))}")
        pyz = parse_pkg(exe)
        finder = PyzFinder(pyz)
        sys.meta_path.insert(0, finder)
        lines.append(f"pyz_mod_count {len(finder.toc)}")
        version_mod = importlib.import_module("version")
        lines.append(f"installed_APP_VERSION {version_mod.APP_VERSION}")
        payload_mod = importlib.import_module("payload_security")
        lines.append(f"repo {payload_mod.GITHUB_OWNER}/{payload_mod.GITHUB_REPO}")
        update_mod = importlib.import_module("update")
        lines.append(f"LATEST_URL {update_mod.LATEST_URL}")
        try:
            raw = payload_mod.https_get(
                update_mod.LATEST_URL,
                "application/vnd.github+json",
                require_pinned_repo=True,
            )
            lines.append(f"https_get_bytes {len(raw)}")
        except Exception as exc:
            lines.append(f"https_get_error_type {type(exc).__name__}")
            lines.append(f"https_get_msg {str(exc)[:240]}")
            cause = exc.__cause__
            if cause is not None:
                lines.append(f"https_get_cause_type {type(cause).__name__}")
                lines.append(f"https_get_cause {str(cause)[:240]}")
                inner = getattr(cause, "reason", None)
                if inner is not None:
                    lines.append(f"https_get_reason_type {type(inner).__name__}")
                    lines.append(f"https_get_reason {str(inner)[:240]}")
            lines.append("https_get_tb " + traceback.format_exc()[-800:].replace("\n", " | "))
        try:
            status = update_mod.check_for_update_status(version_mod.APP_VERSION)
            lines.append(f"failed {status.failed}")
            lines.append(f"offer {None if status.offer is None else status.offer.version}")
        except Exception as exc:
            lines.append(f"check_error_type {type(exc).__name__}")
            lines.append(f"check_msg {str(exc)[:240]}")
            lines.append("check_tb " + traceback.format_exc()[-800:].replace("\n", " | "))
    except Exception as exc:
        lines.append(f"fatal_type {type(exc).__name__}")
        lines.append(f"fatal_msg {str(exc)[:240]}")
        lines.append("fatal_tb " + traceback.format_exc()[-1200:].replace("\n", " | "))
    write_log(lines)
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
