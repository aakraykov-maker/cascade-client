"""Order and cleanup decisions. Does not start sing-box or change routes."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ctypes
import json
import subprocess
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import client_log

from engine import (
    LEGACY_TUN_NAMES,
    TUN_INTERFACE_NAME,
    VlessProfile,
    build_singbox_config,
    connect_sequence,
    drop_leftover_tun,
    failure_cleanup_sequence,
    lan_direct_cidrs,
    leftover_tun_action,
    probe_server,
    may_steal_default_route,
    strip_terminal_color,
    tun_adapter_present,
    tun_name_reserved,
    tun_network,
    wintun_devnode_present,
    wintun_interface_guid,
    write_runtime_config,
)
from i18n import t
from qt_settings import version_text
from version import APP_VERSION, is_newer


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _windows_argv(args: tuple[str, ...]) -> tuple[str, ...]:
    """Parse the command line subprocess would pass to netsh. Does not run netsh."""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    argc = ctypes.c_int()
    parsed = shell32.CommandLineToArgvW(subprocess.list2cmdline(args), ctypes.byref(argc))
    if not parsed:
        raise SystemExit("fail: CommandLineToArgvW")
    try:
        return tuple(parsed[index] for index in range(int(argc.value)))
    finally:
        kernel32.LocalFree(parsed)


def _sample() -> VlessProfile:
    return VlessProfile(
        host="127.0.0.1",
        port=443,
        uuid="00000000-0000-0000-0000-000000000000",
        remark="t",
    )


def main() -> int:
    expect(bool(APP_VERSION), "APP_VERSION")
    expect(version_text() == f"ver. {APP_VERSION}", "version_text")
    expect(is_newer("0.0.2fix", "0.0.2"), "0.0.2fix newer than 0.0.2")
    expect(t("update_body", "ru") == "Вам доступно обновление клиента. Хотите обновиться сейчас?", "ru update")
    expect(not may_steal_default_route(path_ready=False), "no steal before path")
    expect(may_steal_default_route(path_ready=True), "steal after path")
    expect(connect_sequence(path_ready=False) == ("abort",), "abort sequence")
    expect(
        connect_sequence(path_ready=True) == ("start_tun", "wait_started", "mark_connected"),
        "ready sequence",
    )
    expect(failure_cleanup_sequence()[0] == "stop_engine", "stop first")
    expect(failure_cleanup_sequence()[-1] == "drop_leftover_tun", "then drop tun")
    idle = build_singbox_config(_sample(), [], steal_default=False)
    tun = idle["inbounds"][0]
    expect(tun["auto_route"] is False, "no auto_route until ready")
    expect(tun["strict_route"] is False, "no strict_route kill switch")
    armed = build_singbox_config(_sample(), [], steal_default=True)
    expect(armed["inbounds"][0]["auto_route"] is True, "auto_route after ready")
    expect(armed["inbounds"][0]["strict_route"] is False, "strict_route stays off")
    cmds = drop_leftover_tun(apply=False)
    expect(cmds[0][0] == "netsh", "cleanup is netsh")
    flat = [part for cmd in cmds for part in cmd]
    joined = " ".join(flat)
    expect(TUN_INTERFACE_NAME == "D.Mayar's NET", "tun name spelling")
    expect(f'interface="{TUN_INTERFACE_NAME}"' in flat, "netsh keeps the spaced name in one interface argument")
    expect(f'name="{TUN_INTERFACE_NAME}"' in flat, "netsh keeps the spaced name in one name argument")
    expect(LEGACY_TUN_NAMES == ("cascade",), "legacy drop name")
    expect('interface="cascade"' in flat, "legacy cascade interface is dropped")
    expect('name="cascade"' in flat, "legacy cascade adapter is disabled")
    expect(not any(part == "NET" for part in flat), "adapter name is not split on the space")
    for cmd in cmds:
        expect(_windows_argv(cmd) == cmd, "netsh argv survives the Windows command line")
    expect("0.0.0.0/1" in joined, "drops split default 0/1")
    expect("128.0.0.0/1" in joined, "drops split default 128/1")
    expect("admin=DISABLED" in joined, "disables the named adapter")
    expect("powershell" not in joined.casefold(), "cleanup does not use powershell")
    expect("Remove-NetAdapter" not in joined, "no powershell adapter removal")
    expect(
        leftover_tun_action(alias_present=False, node_present=False) == "skip",
        "no alias and no devnode skips cleanup",
    )
    expect(
        leftover_tun_action(alias_present=True, node_present=False) == "drop",
        "live alias is cleaned",
    )
    expect(
        leftover_tun_action(alias_present=False, node_present=True) == "drop",
        "phantom devnode still blocks the fixed wintun guid",
    )
    expect(
        leftover_tun_action(alias_present=True, node_present=True) == "drop",
        "alias and devnode are cleaned",
    )
    expect(
        wintun_interface_guid("cascade") == "{8F61DDE9-51B6-F9D4-7134-8947144EA295}",
        "legacy cascade wintun guid stays reachable",
    )
    expect(
        wintun_interface_guid(TUN_INTERFACE_NAME) == "{593FB2A5-E7BB-5C02-3E36-32DBDEAD0B9F}",
        "new tun name guid matches sing-box md5",
    )
    colored = (
        "\x1b[31mFATAL\x1b[0m[0015] start service: create adapter: "
        "Cannot create a file when that file already exists."
    )
    plain = strip_terminal_color(colored)
    expect("\x1b" not in plain and "[31m" not in plain and "[0m" not in plain, "csi color removed")
    expect("[0015]" in plain, "logrus time field stays")
    expect("Cannot create a file when that file already exists." in plain, "reason text stays")
    bare = "[31mFATAL[0m[0015] start inbound[tun-in]"
    expect(strip_terminal_color(bare) == "FATAL[0015] start inbound[tun-in]", "bare sgr without esc")
    shown = f"{t('ready_process_exited', 'ru')} {strip_terminal_color(colored)}"
    expect("[31m" not in shown and "Движок завершился до готовности." in shown, "dialog reason has no color")
    drop_names = (TUN_INTERFACE_NAME, *LEGACY_TUN_NAMES)
    for name in drop_names:
        alias_before = tun_adapter_present(name)
        node_before = wintun_devnode_present(name)
        alias_after = tun_adapter_present(name)
        node_after = wintun_devnode_present(name)
        expect(
            alias_before == alias_after and node_before == node_after,
            "existence check did not create or remove",
        )
    if not any(tun_name_reserved(name) for name in drop_names):
        expect(drop_leftover_tun(apply=True) == (), "nothing reserved skips cleanup")
    engine_src = Path(__file__).with_name("engine.py").read_text(encoding="utf-8")
    drop_src = engine_src[engine_src.find("def _drop_named_tun") : engine_src.find("def drop_leftover_tun")]
    expect("1.5" not in drop_src, "no fixed 1.5s leftover wait")
    expect("_uninstall_wintun_devnode" in drop_src, "leftover wintun device is still uninstalled")
    expect(idle["log"]["level"] == "info", "test log level is info")
    with patch.object(client_log.version, "APP_VERSION", "0.1.2release"):
        stable = build_singbox_config(_sample(), [])
        expect(stable["log"]["level"] == "warn", "stable log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.3release"):
        public = build_singbox_config(_sample(), [])
        expect(public["log"]["level"] == "warn", "0.1.3release log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.4release"):
        current = build_singbox_config(_sample(), [])
        expect(current["log"]["level"] == "warn", "0.1.4release log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.5release"):
        current = build_singbox_config(_sample(), [])
        expect(current["log"]["level"] == "warn", "0.1.5release log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.6release"):
        current = build_singbox_config(_sample(), [])
        expect(current["log"]["level"] == "warn", "0.1.6release log level stays warn")
    with patch.object(client_log.version, "APP_VERSION", "0.1.7release"):
        current = build_singbox_config(_sample(), [])
        expect(current["log"]["level"] == "warn", "0.1.7release log level stays warn")
    expect("stack" not in tun, "tun stack stays at the sing-box default")
    expect(idle["route"]["rules"][0].get("action") == "sniff", "sniff runs first so DoH names are visible")
    expect(idle["inbounds"][0].get("dns_mode") == "hijack", "tun dns mode is hijack")
    expect(idle["inbounds"][0].get("strict_route") is False, "strict_route stays off")
    with TemporaryDirectory() as raw:
        dest = Path(raw) / "run.json"
        write_runtime_config(_sample(), dest, steal_default=False)
        loaded = json.loads(dest.read_text(encoding="utf-8"))
        expect(loaded["inbounds"][0]["auto_route"] is False, "written idle tun")
    off = build_singbox_config(_sample(), [], lan_direct=False)
    off_rules = off["route"]["rules"]
    expect(not any(rule.get("ip_is_private") for rule in off_rules), "off has no ip_is_private")
    expect(
        not any("10.0.0.0/8" in (rule.get("ip_cidr") or []) for rule in off_rules),
        "off has no LAN cidrs",
    )
    on = build_singbox_config(_sample(), [], lan_direct=True)
    lan_rules = [
        rule
        for rule in on["route"]["rules"]
        if "10.0.0.0/8" in (rule.get("ip_cidr") or [])
    ]
    expect(len(lan_rules) == 1, "on has one LAN rule")
    lan_cidrs = lan_rules[0]["ip_cidr"]
    expect("10.0.0.0/8" in lan_cidrs, "10/8")
    expect("192.168.0.0/16" in lan_cidrs, "192.168/16")
    tun = str(tun_network())
    expect(tun not in lan_cidrs, "tun subnet not in LAN direct")
    expect(not any(rule.get("ip_is_private") for rule in on["route"]["rules"]), "on uses cidrs not ip_is_private")
    lan_host = VlessProfile(
        host="192.168.1.10",
        port=443,
        uuid="00000000-0000-0000-0000-000000000000",
        remark="t",
    )
    hosted = build_singbox_config(lan_host, [], lan_direct=True)
    hosted_lan = next(
        rule for rule in hosted["route"]["rules"] if "10.0.0.0/8" in (rule.get("ip_cidr") or [])
    )
    expect("192.168.1.10/32" not in hosted_lan["ip_cidr"], "server host omitted from LAN rule")
    expect(
        any(rule.get("ip_cidr") == ["192.168.1.10/32"] for rule in hosted["route"]["rules"]),
        "server still has its own direct rule",
    )
    expect("10.0.0.0/8" in lan_direct_cidrs("example.invalid"), "hostname server still gets LAN cidrs")
    expect(not probe_server("127.0.0.1", 1, timeout=0.2), "closed port is red")
    home_src = Path(__file__).with_name("qt_home.py").read_text(encoding="utf-8")
    direct_src = Path(__file__).with_name("qt_direct.py").read_text(encoding="utf-8")
    qt_ui_src = Path(__file__).with_name("qt_ui.py").read_text(encoding="utf-8")
    expect("nav_home" in qt_ui_src, "settings can return home")
    expect(
        "dns_note" not in home_src and "dns_note" not in direct_src and "dns_note" not in qt_ui_src,
        "dns sentence removed from ui",
    )
    expect("add_program" in direct_src, "exe add control")
    expect("set_reach_lamp" in home_src, "signal lamp")
    expect(t("subtitle", "ru") == "VPN подключение", "home subtitle")
    expect(t("ready_process_exited", "ru") == "Движок завершился до готовности.", "ru engine exit")
    expect(t("ready_version_failed", "ru") == "Движок не подтвердил готовность.", "ru version")
    expect(t("ready_tun_absent", "ru") == "Адаптер D.Mayar's NET не появился.", "ru adapter")
    expect(t("ready_tun_absent", "en") == "The D.Mayar's NET adapter did not appear.", "en adapter")
    expect(t("ready_deadline", "ru") == "Подключение не успело за 20 секунд.", "ru deadline")
    expect(t("ready_deadline", "en") == "The connection was not ready within 20 seconds.", "en deadline")
    expect("личный каскад" not in t("subtitle", "ru"), "old subtitle gone")
    expect("10.0.0.0/8" in t("lan_direct_hint", "ru"), "lan explanation")
    expect("Все остальные программы идут через VPN" in t("bypass_hint", "ru"), "app bypass explanation")
    app_src = Path(__file__).with_name("app.py").read_text(encoding="utf-8")
    fail_src = app_src[app_src.find("def _failure_text") : app_src.find("def _connect_start")]
    expect("strip_terminal_color" in fail_src, "gui strips engine color")
    expect("probe_server" in app_src and "_tick_probe" in app_src, "idle probe")
    expect("protocol=hysteria2" in app_src, "hy2 connect_ready token")
    expect("protocol=protocol" in app_src, "idle and health probes pass protocol")
    expect("bind_close(self.hide_to_tray)" in app_src, "X hides to tray")
    unmap_src = app_src[app_src.find("def _on_root_unmap") : app_src.find("def _on_root_map")]
    expect("_go_to_tray" not in unmap_src, "minimize does not tray")
    expect("SetWindowLongPtrW" not in app_src, "no Tk HWND subclass")
    tray_src = Path(__file__).with_name("qt_tray.py").read_text(encoding="utf-8")
    expect('"tray_open"' in tray_src, "tray open item")
    expect("def tray_entries" in tray_src, "tray menu spec")
    expect(t("tray_open", "ru") == "Открыть", "ru tray open")
    show_src = app_src[app_src.find("def _show_from_tray") : app_src.find("def _tray_toggle_connection")]
    expect("_remove_tray" not in show_src, "restore keeps tray icon")
    expect("def _ensure_always_tray" in app_src, "tray while process runs")
    expect("_ensure_always_tray()" in app_src, "tray armed at start")
    expect("stop_engine_images" in Path(__file__).with_name("engine_helper.py").read_text(encoding="utf-8"), "leftover sing-box cleanup kept")
    print("connect order tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
