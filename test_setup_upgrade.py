"""Installer upgrade over a fake program dir. Temp directories only."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from version import APP_VERSION, read_program_version, write_program_version


ROOT = Path(__file__).resolve().parent
REAL_PROGRAM = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / "Cascade"
REAL_SETTINGS = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CascadeClient"


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def load_setup():
    spec = importlib.util.spec_from_file_location("thin_setup", ROOT / "installer" / "thin_setup.py")
    if spec is None or spec.loader is None:
        raise SystemExit("fail: cannot load thin_setup")
    module = importlib.util.module_from_spec(spec)
    sys.modules["thin_setup"] = module
    spec.loader.exec_module(module)
    return module


def not_real_dirs(*paths: Path) -> None:
    for path in paths:
        resolved = path.resolve()
        expect(resolved != REAL_PROGRAM.resolve(), "test used the real program dir")
        expect(resolved != REAL_SETTINGS.resolve(), "test used the real settings dir")
        expect(REAL_PROGRAM.resolve() not in resolved.parents, "test nested in real program dir")
        expect(REAL_SETTINGS.resolve() not in resolved.parents, "test nested in real settings dir")


def make_payload(root: Path, marker: str) -> Path:
    payload = root / "payload"
    payload.mkdir()
    (payload / "Cascade.exe").write_bytes(b"new-exe")
    (payload / "app.bin").write_text(marker, encoding="utf-8")
    return payload


def install_into(setup, dest: Path, payload: Path, incoming: str) -> None:
    os.environ["CASCADE_SETUP_TEST"] = "1"
    dest = setup.resolve_install_dir(dest)
    setup.replace_program_files(dest, lambda target: setup.copy_tree(payload, target), incoming)


def test_older_002_replaced() -> None:
    setup = load_setup()
    with TemporaryDirectory(prefix="cascade-setup-test-") as raw:
        root = Path(raw)
        local = root / "local"
        program = local / "Programs" / "Cascade"
        settings = local / "CascadeClient"
        program.mkdir(parents=True)
        settings.mkdir()
        not_real_dirs(program, settings, local)
        (settings / "keep.json").write_text("settings-ok", encoding="utf-8")
        (program / "Cascade.exe").write_bytes(b"old-exe")
        (program / "stale.dll").write_text("clash", encoding="utf-8")
        write_program_version(program, "0.0.2")
        (program / "install-manifest.txt").write_text(
            "Cascade.exe\nstale.dll\ncascade.version\n", encoding="utf-8"
        )
        payload = make_payload(root, "from-002fix")
        prev_local = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = str(local)
        try:
            install_into(setup, program, payload, "0.0.2fix")
        finally:
            if prev_local is None:
                os.environ.pop("LOCALAPPDATA", None)
            else:
                os.environ["LOCALAPPDATA"] = prev_local
        expect(not (program / "stale.dll").exists(), "old program file must be gone")
        expect((program / "Cascade.exe").read_bytes() == b"new-exe", "exe replaced")
        expect((program / "app.bin").read_text(encoding="utf-8") == "from-002fix", "payload copied")
        expect(read_program_version(program) == "0.0.2fix", "version file written")
        expect((settings / "keep.json").read_text(encoding="utf-8") == "settings-ok", "settings survived")
        expect(settings.exists(), "sibling settings still there")


def test_newer_003_left_in_place() -> None:
    setup = load_setup()
    with TemporaryDirectory(prefix="cascade-setup-test-") as raw:
        root = Path(raw)
        program = root / "Cascade"
        program.mkdir()
        not_real_dirs(program)
        (program / "Cascade.exe").write_bytes(b"keep-exe")
        (program / "marker.txt").write_text("stay", encoding="utf-8")
        write_program_version(program, "0.0.3")
        payload = make_payload(root, "should-not-apply")
        os.environ["CASCADE_SETUP_TEST"] = "1"
        try:
            install_into(setup, program, payload, "0.0.2fix")
        except setup.NewerInstalledError:
            pass
        else:
            raise SystemExit("fail: newer install must abort")
        expect((program / "marker.txt").read_text(encoding="utf-8") == "stay", "newer files kept")
        expect((program / "Cascade.exe").read_bytes() == b"keep-exe", "newer exe kept")
        expect(read_program_version(program) == "0.0.3", "newer version kept")
        expect(not (program / "app.bin").exists(), "payload not copied")


def test_missing_version_treated_older() -> None:
    setup = load_setup()
    with TemporaryDirectory(prefix="cascade-setup-test-") as raw:
        root = Path(raw)
        program = root / "Cascade"
        program.mkdir()
        not_real_dirs(program)
        (program / "Cascade.exe").write_bytes(b"shipped-002")
        (program / "notes.txt").write_text("keep-foreign", encoding="utf-8")
        expect(read_program_version(program) is None, "no version file")
        payload = make_payload(root, "replaced")
        nested = setup.resolve_install_dir(program)
        expect(nested == program / "Cascade", "foreign folder nests Cascade")
        install_into(setup, program, payload, "0.0.2fix")
        expect(
            (program / "Cascade.exe").read_bytes() == b"shipped-002",
            "foreign exe kept",
        )
        expect((program / "notes.txt").read_text(encoding="utf-8") == "keep-foreign", "other files kept")
        expect((nested / "app.bin").read_text(encoding="utf-8") == "replaced", "new payload nested")
        expect(read_program_version(nested) == "0.0.2fix", "version file after nested install")


def test_uninstall_deletes_helper_task() -> None:
    setup = load_setup()
    with TemporaryDirectory(prefix="cascade-setup-uninst-") as raw:
        dest = Path(raw) / "Cascade"
        dest.mkdir()
        not_real_dirs(dest)
        setup.write_uninstall_stub(dest)
        text = (dest / "Uninstall.cmd").read_text(encoding="utf-8")
        expect("--stop-helper" in text, "uninstall stops helper")
        expect("/Delete" in text, "uninstall deletes scheduled task")
        expect("DarkMCascadeEngine" in text or "HELPER_TASK" in Path(setup.__file__).read_text(encoding="utf-8"), "delete names helper task")
        expect("/F" in text, "delete is forced")
        expect("RunAs" in text, "delete is elevated")
        expect(text.find("--stop-helper") < text.find("/Delete"), "quit before delete")


def test_decide_actions() -> None:
    setup = load_setup()
    expect(setup.decide_install_action(False, None, "0.0.2fix") == "fresh", "fresh")
    expect(setup.decide_install_action(True, None, "0.0.2fix") == "replace", "no version file")
    expect(setup.decide_install_action(True, "0.0.2", "0.0.2fix") == "replace", "older")
    expect(setup.decide_install_action(True, "0.0.2fix", "0.0.2fix") == "repair", "same")
    expect(setup.decide_install_action(True, "0.0.3", "0.0.2fix") == "abort_newer", "newer")
    expect(setup.strip_release_tag("v0.0.2fix") == "0.0.2fix", "incoming tag")
    expect(bool(APP_VERSION), "APP_VERSION")
    expect("stop_cascade_pids" in Path(setup.__file__).read_text(encoding="utf-8"), "stop helper exists")
    expect("github_only" in Path(setup.__file__).read_text(encoding="utf-8"), "gui install is GitHub-only")
    expect("start_installed_client" in Path(setup.__file__).read_text(encoding="utf-8"), "can launch after setup")
    expect(
        "Открыть клиент, когда установка будет завершена"
        in Path(setup.__file__).read_text(encoding="utf-8"),
        "launch checkbox label",
    )
    src = Path(setup.__file__).read_text(encoding="utf-8")
    expect("CASCADE_SETUP_TEST" in src, "tests skip process stop")
    expect("def stop_installed_helper" in src, "setup stops leftover helper")
    expect("list_engine_pids" in src, "setup stops leftover sing-box")
    expect('_helper_op("stop")' in src, "setup drops tunnel before helper end")
    expect('_helper_op("quit")' in src, "setup asks helper process to exit")
    expect(
        src.find('_helper_op("stop")') < src.find('_helper_op("quit")'),
        "setup stop before quit",
    )
    expect("/End" in src and "HELPER_TASK" in src, "setup ends helper task")
    ensure = src[src.find("def ensure_program_not_running") :]
    expect("stop_installed_helper" in ensure, "replace waits for helper stop")
    expect("--stop-helper" in src, "uninstall stub stops helper")
    expect("Amnezia" not in src, "installer must not name Amnezia")
    expect("CascadePanel" not in src, "installer must not name CascadePanel")
    expect("write_uninstall_registry" in src, "HKCU uninstall key")
    expect("DisplayName" in src and "UninstallString" in src, "uninstall fields")
    expect("dest_var" in src and "askdirectory" in src, "folder picker")
    expect("github_only=True" in src, "gui github_only")


def main() -> int:
    expect(bool(APP_VERSION), "APP_VERSION")
    test_decide_actions()
    test_uninstall_deletes_helper_task()
    test_older_002_replaced()
    test_newer_003_left_in_place()
    test_missing_version_treated_older()
    print("setup upgrade tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
