"""Installer upgrade over a fake program dir. Temp directories only."""

from __future__ import annotations

import importlib.util
import os
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from uninstall_stub import uninstall_cmd_text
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


def test_missing_version_not_removed() -> None:
    setup = load_setup()
    with TemporaryDirectory(prefix="cascade-setup-test-") as raw:
        root = Path(raw)
        program = root / "Notes"
        program.mkdir()
        not_real_dirs(program)
        (program / "Cascade.exe").write_bytes(b"foreign-exe")
        (program / "notes.txt").write_text("keep-notes", encoding="utf-8")
        expect(read_program_version(program) is None, "no version file")
        payload = make_payload(root, "replaced")
        os.environ["CASCADE_SETUP_TEST"] = "1"
        installed = setup.replace_program_files(
            program,
            lambda target: setup.copy_tree(payload, target),
            "0.0.2fix",
        )
        nested = program / "Cascade"
        expect(installed == nested, "foreign folder installs into Cascade")
        expect((program / "notes.txt").read_text(encoding="utf-8") == "keep-notes", "foreign folder kept")
        expect((program / "Cascade.exe").read_bytes() == b"foreign-exe", "foreign exe kept")
        expect((nested / "app.bin").read_text(encoding="utf-8") == "replaced", "payload in subfolder")
        expect(read_program_version(nested) == "0.0.2fix", "version file in subfolder")
        expect(read_program_version(program) is None, "foreign folder still has no version")


def test_refuse_rmtree_without_version() -> None:
    setup = load_setup()
    with TemporaryDirectory(prefix="cascade-setup-test-") as raw:
        folder = Path(raw) / "Games"
        folder.mkdir()
        not_real_dirs(folder)
        (folder / "save.txt").write_text("keep", encoding="utf-8")
        try:
            setup.remove_program_dir(folder)
        except RuntimeError as exc:
            expect("cascade.version" in str(exc), "rmtree error names the version file")
        else:
            raise SystemExit("fail: rmtree without cascade.version must be refused")
        expect((folder / "save.txt").read_text(encoding="utf-8") == "keep", "folder survived")
        nested = folder / "Cascade"
        nested.mkdir()
        (nested / "other.txt").write_text("stay", encoding="utf-8")
        try:
            setup.resolve_install_dest(folder)
        except RuntimeError as exc:
            expect("cascade.version" in str(exc), "nested foreign folder is refused")
        else:
            raise SystemExit("fail: nested folder without version must be refused")
        expect((nested / "other.txt").is_file(), "nested folder survived")
    seen: list[int] = []

    def work() -> None:
        seen.append(threading.get_ident())

    thread = setup.begin_install(work)
    thread.join(2)
    expect(bool(seen), "worker ran")
    expect(seen[0] != threading.get_ident(), "install work is off the caller thread")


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
    expect("connect_pipe" not in src, "setup does not talk on the helper pipe")
    expect("list_cascade_exe_pids" in src[src.find("def stop_installed_helper") :], "elevated setup ends the helper process")
    expect('_helper_op("stop")' in src, "setup drops tunnel before helper end")
    expect('_helper_op("quit")' in src, "setup asks helper process to exit")
    expect(
        src.find('_helper_op("stop")') < src.find('_helper_op("quit")'),
        "setup stop before quit",
    )
    expect("/End" in src and "DarkMCascadeEngine" in src, "setup ends helper task")
    ensure = src[src.find("def ensure_program_not_running") :]
    expect("stop_installed_helper" in ensure, "replace waits for helper stop")
    stub_src = (ROOT / "uninstall_stub.py").read_text(encoding="utf-8")
    expect("--stop-helper" in stub_src, "uninstall stub stops helper")
    expect("/Delete" in stub_src and "DarkMCascadeEngine" in stub_src, "stub deletes the helper task")
    stub_text = uninstall_cmd_text(ROOT / "cascade-uninstall-test")
    expect("%ProgramData%\\DarkMCascade" in stub_text, "stub removes helper data")
    expect("--stop-helper" in stub_text, "stub text stops the helper")
    expect("schtasks /Delete /TN DarkMCascadeEngine /F" in stub_text, "stub text deletes the task")
    expect("write_uninstall_cmd" in src, "setup writes the shared stub")
    expect("begin_install" in src, "download runs off the UI thread")
    updater_src = (ROOT / "updater.py").read_text(encoding="utf-8")
    expect("write_uninstall_cmd" in updater_src, "updater rewrites Uninstall.cmd")
    expect("Amnezia" not in src, "installer must not name Amnezia")
    expect("CascadePanel" not in src, "installer must not name CascadePanel")
    expect("write_uninstall_registry" in src, "HKCU uninstall key")
    expect("DisplayName" in src and "UninstallString" in src, "uninstall fields")
    expect("dest_var" in src and "askdirectory" in src, "folder picker")
    expect("github_only=True" in src, "gui github_only")


def test_stable_latest_not_baked_version() -> None:
    setup = load_setup()
    os.environ.pop("CASCADE_SETUP_VERSION", None)
    release = {"tag_name": "v0.0.4beta", "draft": False, "prerelease": False}
    incoming = setup.incoming_setup_version(release)
    expect(incoming == "0.0.4beta", "latest stable tag is the incoming version")
    expect("return APP_VERSION" not in Path(setup.__file__).read_text(encoding="utf-8"), "no baked fallback")
    expect(
        setup.decide_install_action(True, "0.0.3beta", incoming) == "replace",
        "0.0.3beta must update to 0.0.4beta",
    )
    expect(
        setup.decide_install_action(True, "0.0.4beta", incoming) == "repair",
        "same version is not an update",
    )
    expect(
        setup.decide_install_action(True, "0.0.4betatest.1", incoming) == "abort_newer",
        "newer installed build is refused",
    )
    expect(
        setup.decide_install_action(True, "0.0.5", incoming) == "abort_newer",
        "higher installed build is refused",
    )
    try:
        setup.incoming_setup_version(None)
    except setup.VersionCheckError as exc:
        text = str(exc)
        expect("новая" not in text, "missing release is not newer-installed")
        expect("newer" not in text.lower(), "missing release is not newer-installed en")
    else:
        raise SystemExit("fail: missing release must not fall back to the baked version")
    try:
        setup.incoming_setup_version(
            {"tag_name": "v0.0.4betatest.37", "draft": False, "prerelease": True}
        )
    except setup.VersionCheckError as exc:
        text = str(exc)
        expect("новая" not in text and "newer" not in text.lower(), "prerelease is not newer-installed")
    else:
        raise SystemExit("fail: a test prerelease is not the normal latest")
    try:
        setup.incoming_setup_version(
            {"tag_name": "v0.0.4betatest.37", "draft": False, "prerelease": False}
        )
    except setup.VersionCheckError as exc:
        text = str(exc)
        expect("новая" not in text and "newer" not in text.lower(), "test tag is not newer-installed")
    else:
        raise SystemExit("fail: a test-channel tag is not the normal latest")


def test_github_unreachable_is_not_newer() -> None:
    setup = load_setup()
    os.environ.pop("CASCADE_SETUP_VERSION", None)
    os.environ["CASCADE_SETUP_TEST"] = "1"

    def offline(_url: str) -> dict:
        raise OSError("offline")

    setup.api_json = offline
    with TemporaryDirectory(prefix="cascade-setup-test-") as raw:
        program = Path(raw) / "Cascade"
        program.mkdir()
        not_real_dirs(program)
        (program / "Cascade.exe").write_bytes(b"old-exe")
        write_program_version(program, "0.0.3beta")
        try:
            setup.run_install(github_only=True, dest=program)
        except setup.NewerInstalledError:
            raise SystemExit("fail: offline check reported a newer install")
        except setup.VersionCheckError as exc:
            text = str(exc)
            expect("новая" not in text, "offline is not newer-installed")
            expect("newer" not in text.lower(), "offline is not newer-installed en")
        else:
            raise SystemExit("fail: offline check must stop")
        expect((program / "Cascade.exe").read_bytes() == b"old-exe", "offline left the install in place")
        expect(read_program_version(program) == "0.0.3beta", "offline left the version in place")


def main() -> int:
    expect(bool(APP_VERSION), "APP_VERSION")
    test_stable_latest_not_baked_version()
    test_github_unreachable_is_not_newer()
    test_decide_actions()
    test_older_002_replaced()
    test_newer_003_left_in_place()
    test_missing_version_not_removed()
    test_refuse_rmtree_without_version()
    print("setup upgrade tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
