"""Order and cleanup decisions. Does not start sing-box or change routes."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import (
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
from ui import version_text
from version import APP_VERSION, is_newer


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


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
    joined = " ".join(" ".join(part) for part in cmds)
    expect("cascade" in joined, "cleanup names tun iface")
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
        "cascade wintun instance guid matches sing-box md5",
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
    alias_before = tun_adapter_present("cascade")
    node_before = wintun_devnode_present("cascade")
    alias_after = tun_adapter_present("cascade")
    node_after = wintun_devnode_present("cascade")
    expect(alias_before == alias_after and node_before == node_after, "existence check did not create or remove")
    if not tun_name_reserved("cascade"):
        expect(drop_leftover_tun(apply=True) == (), "nothing reserved skips cleanup")
    expect(idle["log"]["level"] == "warn", "log level is warn")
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
    ui_src = Path(__file__).with_name("ui.py").read_text(encoding="utf-8")
    expect('t("nav_home")' in ui_src and "show(\"home\")" in ui_src, "settings can return home")
    expect("dns_note" not in ui_src, "dns sentence removed from ui")
    expect("add_program_btn" in ui_src, "exe add control")
    expect("set_reach_lamp" in ui_src, "signal lamp")
    expect(t("subtitle", "ru") == "VPN подключение", "home subtitle")
    expect(t("ready_process_exited", "ru") == "Движок завершился до готовности.", "ru engine exit")
    expect(t("ready_version_failed", "ru") == "Движок не подтвердил готовность.", "ru version")
    expect(t("ready_tun_absent", "ru") == "Адаптер cascade не появился.", "ru adapter")
    expect(t("ready_deadline", "ru") == "Подключение не успело за 20 секунд.", "ru deadline")
    expect(t("ready_deadline", "en") == "The connection was not ready within 20 seconds.", "en deadline")
    expect("личный каскад" not in t("subtitle", "ru"), "old subtitle gone")
    expect("10.0.0.0/8" in t("lan_direct_hint", "ru"), "lan explanation")
    expect("Все остальные программы идут через VPN" in t("bypass_hint", "ru"), "app bypass explanation")
    app_src = Path(__file__).with_name("app.py").read_text(encoding="utf-8")
    fail_src = app_src[app_src.find("def _failure_text") : app_src.find("def _connect_start")]
    expect("strip_terminal_color" in fail_src, "gui strips engine color")
    expect("probe_server" in app_src and "_tick_probe" in app_src, "idle probe")
    expect('protocol("WM_DELETE_WINDOW", self.hide_to_tray)' in app_src, "X hides to tray")
    unmap_src = app_src[app_src.find("def _on_root_unmap") : app_src.find("def _on_root_map")]
    expect("_go_to_tray" not in unmap_src, "minimize does not tray")
    expect("SetWindowLongPtrW" not in app_src, "no Tk HWND subclass")
    expect('t("tray_open"' in app_src, "tray open item")
    expect("def _tray_menu_spec" in app_src, "tray menu spec")
    expect("place_tray_menu" in app_src, "tray menu above taskbar")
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
