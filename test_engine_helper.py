"""Helper protocol and task XML. Does not start sing-box, register the live task, or change routes."""

from __future__ import annotations

import ctypes
import json
import socket
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import (
    LEGACY_TUN_NAMES,
    TUN_INTERFACE_NAME,
    VlessProfile,
    build_singbox_config,
    children_bypass_status,
)
from unittest.mock import patch

from engine_helper import (
    AUTH_TOKEN,
    ERR_FIELDS,
    ERR_PATH,
    HELPER_PROTO,
    EngineSession,
    UplinkRoute,
    apply_uplink_bind,
    winning_uplink_alias,
    current_user_sam,
    handle_message,
    consent_execute_mask,
    elevation_owner_from_ancestor,
    elevation_owner_hwnd,
    elevation_started,
    shell_execute_info_size,
    helper_task_xml,
    run_dir_acl_args,
    secret_acl_args,
    set_helper_root,
    start_config_document,
    task_register_args,
    task_xml_matches,
    parse_start_message,
    warm_existing_helper,
    _dns_state,
    _ping_is_current,
)
from version import APP_VERSION

ROOT = Path(__file__).resolve().parent


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _method(src: str, name: str) -> str:
    token = f"def {name}("
    start = src.find(token)
    expect(start >= 0, f"missing {name}")
    rest = src[start + len(token) :]
    nxt = rest.find("\n    def ")
    return src[start:] if nxt < 0 else src[start : start + len(token) + nxt]


def _secret_box(root: Path) -> str:
    secret = "unit-test-helper-auth"
    (root / "helper.secret").write_text(secret + "\n", encoding="utf-8")
    return secret


def _good_start(secret: str, **extra: object) -> dict:
    body: dict = {
        "op": "start",
        "auth": secret,
        "host": "example.invalid",
        "port": 443,
        "uuid": "00000000-0000-0000-0000-000000000000",
        "bypass": ["game.exe"],
        "lan_direct": False,
        "bypass_domains": [],
        "bypass_cidrs": [],
    }
    body.update(extra)
    return body


def _module_fn(src: str, name: str) -> str:
    token = f"def {name}("
    start = src.find(token)
    expect(start >= 0, f"missing {name}")
    rest = src[start + len(token) :]
    nxt = rest.find("\ndef ")
    return src[start:] if nxt < 0 else src[start : start + len(token) + nxt]


def _check_warm_existing_helper() -> None:
    with (
        patch("engine_helper.helper_is_current", return_value=True),
        patch("engine_helper.helper_port_open") as port,
        patch("engine_helper.task_definition_current") as xml,
        patch("engine_helper.try_run_existing_task") as run,
        patch("engine_helper.request_install_helper") as uac,
        patch("engine_helper.recover_stale_path") as recover,
        patch("engine_helper.helper_call") as call,
    ):
        expect(warm_existing_helper() is True, "current helper ping is enough")
        expect(run.call_count == 0, "current helper is not restarted")
        expect(xml.call_count == 0, "current helper does not query the task")
        expect(port.call_count == 0, "current helper does not probe the port")
        expect(uac.call_count == 0, "current helper does not uac")
        expect(recover.call_count == 0, "warmup of a live helper does not recover")
        expect(call.call_count == 0, "warmup does not send helper ops")
    with (
        patch("engine_helper.helper_is_current", return_value=False),
        patch("engine_helper.helper_port_open", return_value=True),
        patch("engine_helper.task_definition_current") as xml,
        patch("engine_helper.try_run_existing_task") as run,
        patch("engine_helper.request_install_helper") as uac,
        patch("engine_helper.recover_stale_path") as recover,
    ):
        expect(warm_existing_helper() is False, "open helper port skips restart")
        expect(run.call_count == 0, "open helper port is not ended")
        expect(xml.call_count == 0, "open helper port does not query the task")
        expect(uac.call_count == 0, "open helper port does not uac")
        expect(recover.call_count == 0, "open helper port does not recover")
    with (
        patch("engine_helper.helper_is_current", return_value=False),
        patch("engine_helper.helper_port_open", return_value=False),
        patch("engine_helper.task_definition_current", return_value=False),
        patch("engine_helper.try_run_existing_task") as run,
        patch("engine_helper.request_install_helper") as uac,
        patch("engine_helper.recover_stale_path") as recover,
    ):
        expect(warm_existing_helper() is False, "missing or stale task skips warmup")
        expect(run.call_count == 0, "missing or stale task does not run")
        expect(uac.call_count == 0, "missing or stale task does not uac")
        expect(recover.call_count == 0, "skipped warmup does not recover")
    with (
        patch("engine_helper.helper_is_current", return_value=False),
        patch("engine_helper.helper_port_open", return_value=False),
        patch("engine_helper.task_definition_current", return_value=True),
        patch("engine_helper.try_run_existing_task", return_value=True) as run,
        patch("engine_helper.request_install_helper") as uac,
        patch("engine_helper.recover_stale_path") as recover,
        patch("engine_helper.helper_call") as call,
    ):
        expect(warm_existing_helper() is True, "current task starts the helper")
        expect(run.call_count == 1, "down helper runs the existing task")
        expect(uac.call_count == 0, "warmup start does not uac")
        expect(recover.call_count == 0, "warmup start does not recover")
        expect(call.call_count == 0, "warmup start does not send helper ops")
    with (
        patch("engine_helper.helper_is_current", side_effect=ValueError("bad ping")),
        patch("engine_helper.try_run_existing_task") as run,
        patch("engine_helper.request_install_helper") as uac,
        patch("engine_helper.recover_stale_path") as recover,
    ):
        expect(warm_existing_helper() is False, "bad ping does not raise from warmup")
        expect(run.call_count == 0, "bad ping does not run the task")
        expect(uac.call_count == 0, "bad ping does not uac")
        expect(recover.call_count == 0, "bad ping does not recover")


def _check_uplink_bind() -> None:
    expect(TUN_INTERFACE_NAME == "D.Mayar's NET", "tun alias spelling")
    expect(ord(TUN_INTERFACE_NAME[TUN_INTERFACE_NAME.index("'")]) == 39, "ascii apostrophe")
    expect("cascade" in LEGACY_TUN_NAMES, "legacy tun name is listed")
    virtual = UplinkRoute("VirtualUplink", 0, 5, True, True, 53)
    physical = UplinkRoute("Ethernet", 25, 25, True, True, 6)
    own = UplinkRoute("D.Mayar's NET", 0, 1, True, True, 53)
    legacy = UplinkRoute("cascade", 0, 1, True, True, 53)
    expect(
        winning_uplink_alias([physical, virtual, own]) == "VirtualUplink",
        "virtual default route wins",
    )
    expect(winning_uplink_alias([own, physical]) == "Ethernet", "own tun is never chosen")
    expect(winning_uplink_alias([legacy, physical]) == "Ethernet", "legacy tun is never chosen")
    expect(winning_uplink_alias([own]) is None, "only own tun omits bind")
    expect(winning_uplink_alias([own, legacy]) is None, "only tun aliases omit bind")
    document = {
        "outbounds": [
            {"type": "vless", "tag": "proxy"},
            {"type": "direct", "tag": "direct"},
        ]
    }
    apply_uplink_bind(document, None)
    expect(all("bind_interface" not in item for item in document["outbounds"]), "bind omitted")
    apply_uplink_bind(document, winning_uplink_alias([physical, virtual, own]))
    expect(document["outbounds"][0]["bind_interface"] == "VirtualUplink", "proxy bind")
    expect(document["outbounds"][1]["bind_interface"] == "VirtualUplink", "direct bind")


def _check_dns_state() -> None:
    class _Lines:
        def recent_stderr(self) -> list[str]:
            return ["dns: exchange failed: i/o timeout"]

    session = EngineSession()
    session.supervisor = _Lines()  # type: ignore[assignment]
    expect(_dns_state(session, True) == "ok", "clash dns success beats a log timeout")
    expect(_dns_state(session, None) == "fail", "log timeout without clash success is fail")
    expect(_dns_state(session, False) == "fail", "clash dns miss stays fail")
    session.supervisor = None
    expect(_dns_state(session, True) == "ok", "clash dns success without logs is ok")


def main() -> int:
    _check_warm_existing_helper()
    _check_uplink_bind()
    _check_dns_state()
    with TemporaryDirectory(prefix="cascade-helper-") as raw:
        root = Path(raw)
        set_helper_root(root)
        try:
            secret = _secret_box(root)
            session = EngineSession()
            ping = handle_message(session, {"op": "ping", "auth": secret})
            expect(ping.get("ok") is True, "ping ok")
            expect(ping.get("proto") == 6, "ping proto")
            expect(HELPER_PROTO == 6, "helper proto constant")
            expect(
                _ping_is_current({"ok": True, "proto": 5, "version": APP_VERSION}) is False,
                "stale proto is not current",
            )
            expect(
                _ping_is_current({"ok": True, "proto": 6, "version": APP_VERSION}) is True,
                "proto 6 is current",
            )
            expect(ping.get("version") == APP_VERSION, "ping version")
            expect(set(ping) == {"ok", "proto", "version"}, "ping shape")
            denied = handle_message(session, {"op": "ping"})
            expect(denied.get("ok") is False and denied.get("error") == "denied", "ping without auth")
            old_ping = handle_message(session, {"op": "ping", "auth": AUTH_TOKEN})
            expect(old_ping.get("ok") is False, "old constant rejected for ping")
            unknown = handle_message(session, {"op": "nope", "auth": secret})
            expect(unknown.get("ok") is False, "unknown op")
            for op in ("start", "status", "stats", "health"):
                old = handle_message(session, {"op": op, "auth": AUTH_TOKEN})
                expect(old.get("ok") is False, f"old constant rejected for {op}")
            idle_status = handle_message(session, {"op": "status", "auth": secret})
            expect(idle_status.get("ok") is True, "idle status ok")
            expect(idle_status.get("running") is False, "idle status not running")
            expect("iface_gone" in idle_status, "status carries iface_gone")
            idle_health = handle_message(session, {"op": "health", "auth": secret})
            expect(idle_health.get("healthy") is False, "idle health is not healthy")
            expect(idle_health.get("reason") == "health_engine_dead", "idle health reason")
            expect(not (root / "run" / "config.json").exists(), "rejected start wrote no config")
            orig_stop = EngineSession._stop_locked

            def _fake_stop(self) -> None:
                self.supervisor = None

            EngineSession._stop_locked = _fake_stop
            try:
                quitting = EngineSession()
                quit_reply = handle_message(quitting, {"op": "quit", "auth": AUTH_TOKEN})
                expect(quit_reply.get("ok") is False and quit_reply.get("error") == "denied", "old constant quit denied")
                expect(quitting.exit_serve is not True, "denied quit does not end helper")
                stopping = EngineSession()
                stop_reply = handle_message(stopping, {"op": "stop", "auth": AUTH_TOKEN})
                expect(stop_reply.get("ok") is False and stop_reply.get("error") == "denied", "old constant stop denied")
                secret_stop = handle_message(EngineSession(), {"op": "stop", "auth": secret})
                expect(secret_stop.get("ok") is True, "install secret stop ok")
                secret_quit = handle_message(EngineSession(), {"op": "quit", "auth": secret})
                expect(secret_quit.get("ok") is True, "install secret quit ok")
            finally:
                EngineSession._stop_locked = orig_stop
            path_msg = _good_start(secret, config=r"C:\no\config.json")
            path_reply = handle_message(session, path_msg)
            expect(path_reply.get("reason") == "path_rejected", "path key rejected")
            expect(path_reply.get("error") == ERR_PATH, "path error text")
            expect(not (root / "run" / "config.json").exists(), "path key wrote no config")
            for key in ("path", "config_path", "file"):
                reply = handle_message(session, _good_start(secret, **{key: "x"}))
                expect(reply.get("reason") == "path_rejected", f"{key} rejected")
            bad_auth = handle_message(session, _good_start("nope", config="skip.json"))
            expect(bad_auth.get("error") == "denied", "bad auth rejected before a path")
            cases = [
                {"host": "bad host"},
                {"host": "http://example.invalid"},
                {"port": 0},
                {"port": "443"},
                {"port": True},
                {"uuid": "not-a-uuid"},
                {"bypass": ["notes.txt"]},
                {"bypass": "game.exe"},
                {"bypass": [r"C:\Games\notes.txt"]},
                {"bypass": [r"Games\game.exe"]},
                {"bypass": ["game.exe\x00"]},
                {"lan_direct": 1},
                {"lan_direct": "true"},
                {"security": "reality"},
                {"type": "ws"},
                {"sni": "example.invalid"},
                {"extra": 1},
                {"bypass_domains": "example.ru"},
                {"bypass_cidrs": "203.0.113.0/24"},
                {"bypass_domains": ["example.ru", 1]},
                {"bypass_cidrs": [1]},
                {"bypass_domains": ["not a domain"]},
                {"bypass_cidrs": ["127.0.0.0/8"]},
                {"bypass_domains": ["example.ru", "not a domain"]},
                {"bypass_cidrs": ["203.0.113.0/24", "127.0.0.1/32"]},
            ]
            for override in cases:
                body = _good_start(secret)
                body.update(override)
                reply = handle_message(session, body)
                expect(reply.get("reason") == "bad_fields", f"rejected {sorted(override)}")
                expect(reply.get("error") == ERR_FIELDS, "russian field error")
            expect(not (root / "run" / "config.json").exists(), "bad fields wrote no config")
            missing_domains = _good_start(secret)
            missing_domains.pop("bypass_domains")
            missing_domains_reply = handle_message(session, missing_domains)
            expect(missing_domains_reply.get("reason") == "bad_fields", "missing domains rejected")
            missing_cidrs = _good_start(secret)
            missing_cidrs.pop("bypass_cidrs")
            missing_cidrs_reply = handle_message(session, missing_cidrs)
            expect(missing_cidrs_reply.get("reason") == "bad_fields", "missing cidrs rejected")
            expect(not (root / "run" / "config.json").exists(), "missing lists wrote no config")
            empty_fields = parse_start_message(_good_start(secret))
            expect(not isinstance(empty_fields, str), "empty bypass lists pass")
            expect(
                empty_fields.bypass_domains == [] and empty_fields.bypass_cidrs == [],
                "empty lists stay empty",
            )
            empty_doc = start_config_document(empty_fields)
            expect(
                not any(
                    rule.get("domain_suffix") == ["example.ru"]
                    or rule.get("ip_cidr") == ["203.0.113.0/24"]
                    for rule in empty_doc["route"]["rules"]
                ),
                "empty lists add no user bypass rules",
            )
            listed = parse_start_message(
                _good_start(
                    secret,
                    bypass_domains=["example.ru"],
                    bypass_cidrs=["203.0.113.0/24"],
                )
            )
            expect(not isinstance(listed, str), "valid bypass lists pass")
            expect(listed.bypass_domains == ["example.ru"], "normalized domain kept")
            expect(listed.bypass_cidrs == ["203.0.113.0/24"], "normalized cidr kept")
            listed_doc = start_config_document(listed)
            listed_rules = listed_doc["route"]["rules"]
            expect(
                any(
                    rule.get("domain_suffix") == ["example.ru"] and rule.get("outbound") == "direct"
                    for rule in listed_rules
                ),
                "example.ru is a direct suffix rule",
            )
            expect(
                any(
                    rule.get("ip_cidr") == ["203.0.113.0/24"] and rule.get("outbound") == "direct"
                    for rule in listed_rules
                ),
                "203.0.113.0/24 is a direct cidr rule",
            )
            plain = parse_start_message(_good_start(secret, security="none", type="tcp", sni=""))
            expect(not isinstance(plain, str), "plain optional fields pass")
            profile = VlessProfile(
                host="example.invalid",
                port=443,
                uuid="00000000-0000-0000-0000-000000000000",
                remark="kept-out",
            )
            expect(isinstance(plain, str) is False, "parsed plain start")
            built = build_singbox_config(profile, ["game.exe"], steal_default=False, lan_direct=False)
            expect(
                json.dumps(start_config_document(plain), indent=2) == json.dumps(built, indent=2),
                "plain hostname config matches",
            )
            expect(
                any(rule.get("process_name") == ["game.exe"] for rule in built["route"]["rules"]),
                "legacy basename stays process_name",
            )
            expect(
                not any("process_path" in rule for rule in built["route"]["rules"]),
                "legacy basename has no process_path",
            )
            path_fields = parse_start_message(
                _good_start(secret, bypass=[r"C:\Games\game.exe", "legacy.exe"])
            )
            expect(not isinstance(path_fields, str), "full path and legacy basename pass")
            path_doc = start_config_document(path_fields)
            path_rules = path_doc["route"]["rules"]
            expect(
                any(rule.get("process_name") == ["legacy.exe"] for rule in path_rules),
                "mixed start keeps process_name",
            )
            expect(
                any(rule.get("process_path") == [r"C:\Games\game.exe"] for rule in path_rules),
                "full path becomes process_path",
            )
            twins = parse_start_message(
                _good_start(
                    secret,
                    bypass=[r"C:\Games\foo.exe", r"D:\Tools\foo.exe"],
                )
            )
            expect(not isinstance(twins, str), "two same-basename paths pass")
            twin_doc = start_config_document(twins)
            expect(
                any(
                    rule.get("process_path") == [r"C:\Games\foo.exe", r"D:\Tools\foo.exe"]
                    for rule in twin_doc["route"]["rules"]
                ),
                "two folders stay two process_path values",
            )
            expect(
                children_bypass_status() == "unsupported_no_native_descendant_matcher",
                "children stay unsupported",
            )
            expect(
                not any("process_path_regex" in rule for rule in path_rules),
                "no descendant matcher",
            )
            ip_body = _good_start(secret, host="192.0.2.1", lan_direct=True, bypass=[])
            ip_fields = parse_start_message(ip_body)
            expect(not isinstance(ip_fields, str), "ip literal fields pass")
            ip_profile = VlessProfile(
                host="192.0.2.1",
                port=443,
                uuid="00000000-0000-0000-0000-000000000000",
                remark="",
            )
            ip_built = build_singbox_config(ip_profile, [], steal_default=False, lan_direct=True)
            expect(
                json.dumps(start_config_document(ip_fields), indent=2) == json.dumps(ip_built, indent=2),
                "plain ip config matches",
            )
            hy2_pin = "aa" * 32
            hy2_body = _good_start(
                secret,
                protocol="hysteria2",
                password="hy2-unit-auth",
                sni="example.invalid",
                insecure=True,
            )
            hy2_body.pop("uuid")
            hy2_fields = parse_start_message(hy2_body)
            expect(not isinstance(hy2_fields, str), "hy2 start fields pass")
            expect(hy2_fields.protocol == "hysteria2", "hy2 protocol stored")
            expect(hy2_fields.password == "hy2-unit-auth", "hy2 password stored")
            expect(hy2_fields.sni == "example.invalid", "hy2 sni stored")
            expect(hy2_fields.insecure is True, "hy2 insecure stored")
            expect(hy2_fields.spki_pin == "", "hy2 pin absent on old start")
            hy2_doc = start_config_document(hy2_fields)
            hy2_proxy = next(item for item in hy2_doc["outbounds"] if item.get("tag") == "proxy")
            expect(hy2_proxy.get("type") == "hysteria2", "hy2 outbound type")
            expect(hy2_proxy.get("password") == "hy2-unit-auth", "hy2 outbound password")
            tls = hy2_proxy.get("tls") or {}
            expect(tls.get("enabled") is True, "hy2 tls enabled")
            expect(tls.get("server_name") == "example.invalid", "hy2 sni on tls")
            expect(tls.get("insecure") is True, "hy2 insecure on tls")
            expect("certificate_public_key_sha256" not in tls, "no SPKI pin without spkiPin")
            expect(hy2_doc["inbounds"][0].get("type") == "tun", "hy2 keeps tun")
            pinned_body = dict(hy2_body)
            pinned_body["spkiPin"] = hy2_pin
            pinned_fields = parse_start_message(pinned_body)
            expect(not isinstance(pinned_fields, str), "hy2 start with spkiPin passes")
            expect(pinned_fields.spki_pin == hy2_pin, "hy2 spkiPin stored")
            pinned_tls = start_config_document(pinned_fields)["outbounds"][0]["tls"]
            expect("insecure" not in pinned_tls, "pinned helper tls omits insecure")
            expect("certificate_public_key_sha256" in pinned_tls, "pinned helper tls sets SPKI hash")
            leftover_pin = dict(hy2_body)
            leftover_pin["pinSHA256"] = "00:" * 31 + "00"
            expect(parse_start_message(leftover_pin) == ERR_FIELDS, "pinSHA256 is unused")
            bad_pin = dict(hy2_body)
            bad_pin["spkiPin"] = "not-a-hash"
            expect(parse_start_message(bad_pin) == ERR_FIELDS, "bad hy2 pin rejected")
            missing_password = dict(hy2_body)
            missing_password.pop("password")
            expect(parse_start_message(missing_password) == ERR_FIELDS, "hy2 without password rejected")
            vless_insecure = parse_start_message(_good_start(secret, insecure=True))
            expect(vless_insecure == ERR_FIELDS, "vless rejects insecure")
        finally:
            set_helper_root(None)
    xml = helper_task_xml(r"CASCADE-TEST\user")
    expect(task_xml_matches(xml), "generated task xml matches")
    expect("<LogonType>S4U</LogonType>" in xml, "s4u logon runs in the user session")
    expect("<RunLevel>HighestAvailable</RunLevel>" in xml, "logon task can create the adapter")
    expect("ServiceAccount" not in xml, "not a session 0 service")
    expect("<LogonTrigger>" in xml, "starts at logon")
    expect("InteractiveToken" not in xml, "no interactive highest token")
    expect(elevation_started(0) is False, "no process is not a consent launch")
    expect(elevation_started(5) is False, "access denied did not start install")
    expect(elevation_started(31) is False, "shell error did not start install")
    expect(elevation_started(32) is False, "code 32 did not start install")
    expect(elevation_started(42) is True, "a real launch is above 32")
    mask = consent_execute_mask()
    expect(mask == 0x40, "consent mask only keeps the process handle")
    expect(mask & 0x100 == 0, "NOASYNC hides the system approval")
    expect(mask & 0x400 == 0, "NO_UI hides the system approval")
    expect(elevation_owner_hwnd(0) == 0, "no window does not invent an owner")
    expect(elevation_owner_from_ancestor(10, 0) == 0, "a failed root lookup does not keep the child hwnd")
    expect(elevation_owner_from_ancestor(10, 99) == 99, "the top-level hwnd is the owner")
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        expect(shell_execute_info_size() == 112, "64-bit consent struct")
    expect(r"CASCADE-TEST\user" in xml, "logon task is the installing user")
    expect(not task_xml_matches(xml.replace("<LogonTrigger>", "<IdleTrigger>").replace("</LogonTrigger>", "</IdleTrigger>")), "missing logon trigger")
    expect(not task_xml_matches(xml.replace("PT0S", "PT72H")), "72h limit is not current")
    battery_block = xml.replace(
        "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>",
        "<DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>",
    ).replace(
        "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>",
        "<StopIfGoingOnBatteries>true</StopIfGoingOnBatteries>",
    )
    expect(not task_xml_matches(battery_block), "battery block is not current")
    interactive = xml.replace("<LogonType>S4U</LogonType>", "<LogonType>InteractiveToken</LogonType>")
    expect(not task_xml_matches(interactive), "interactive principal cannot start at logon")
    service = xml.replace("<LogonType>S4U</LogonType>", "<LogonType>ServiceAccount</LogonType>")
    expect(not task_xml_matches(service), "service account xml is not the user logon task")
    expect("<Password>" not in xml, "task xml has no password")
    expect("helper.secret" not in xml, "task xml has no secret path")
    expect("unit-test-helper-auth" not in xml, "task xml has no test secret")
    expect("<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>" in xml, "ignore new")
    expect("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" in xml, "start on battery")
    expect("<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>" in xml, "do not stop on battery")
    expect("<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>" in xml, "no 72h limit")
    expect("PT72H" not in xml, "72h limit is absent")
    expect("<RestartOnFailure>" in xml, "restart on failure")
    expect("S-1-5-18" not in xml, "logon principal is not the system account")
    expect("--engine-helper" in xml, "helper flag")
    expect(not task_xml_matches("<ExecutionTimeLimit>PT72H</ExecutionTimeLimit>"), "old limit is not current")
    args = task_register_args(Path(r"C:\Temp\cascade-task.xml"))
    expect("/IT" not in args, "task is not interactive")
    expect("/RL" not in args and "HIGHEST" not in args, "not interactive-highest")
    expect("/SC" not in args and "/RU" not in args, "xml replaces schtasks schedule flags")
    expect("/XML" in args and "/F" in args, "register from xml")
    secret_acl = secret_acl_args(Path(r"C:\Temp\helper.secret"), r"CASCADE-TEST\user")
    expect(secret_acl[0] == "icacls", "secret acl command")
    expect("/inheritance:r" in secret_acl, "secret acl drops inherited users")
    expect("*S-1-5-18:(F)" in secret_acl, "secret SYSTEM full")
    expect("*S-1-5-32-544:(F)" in secret_acl, "secret administrators full")
    expect(r"CASCADE-TEST\user:(R)" in secret_acl, "installing user read")
    run_acl = run_dir_acl_args(Path(r"C:\Temp\run"))
    expect("*S-1-5-18:(F)" in run_acl and "*S-1-5-32-544:(F)" in run_acl, "run dir system and admins")
    expect(all("(R)" not in part for part in run_acl), "run dir is not granted to the user")
    with TemporaryDirectory(prefix="cascade-acl-") as raw:
        target = Path(raw) / "helper.secret"
        target.write_text("not-a-real-secret\n", encoding="utf-8")
        live = subprocess.run(
            secret_acl_args(target, current_user_sam() or "CASCADE-TEST\\no-such-user"),
            capture_output=True,
            text=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if live.returncode != 0:
            print("skip live icacls: command construction only, no elevation")
        else:
            print("live icacls ok")
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", 0))
    finally:
        probe.close()
    helper_src = ROOT.joinpath("engine_helper.py").read_text(encoding="utf-8")
    install = _method(helper_src, "install_helper_elevated")
    expect("task_register_args" in install, "install registers from xml")
    expect("Popen" not in install, "install does not start a session-only helper")
    expect("_allow_helper_task_on_battery" not in helper_src, "no battery patch on the hot path")
    expect("Set-ScheduledTask" not in helper_src, "no powershell task patch")
    expect("PipeServer(" in helper_src, "helper listens on a named pipe")
    expect("_pipe_client_allowed" in helper_src, "helper checks the pipe client image")
    allowed_src = _method(helper_src, "_pipe_client_allowed")
    expect("cascadesetup" not in allowed_src.casefold(), "installer basename is not trusted")
    expect("helper_image_path" in allowed_src, "only the cascade image may use the pipe")
    expect("AUTH_TOKEN" in _method(helper_src, "_quit_legacy_helper"), "pre-pipe quit still uses the old token")
    expect("continue" in _method(helper_src, "_quit_legacy_helper"), "legacy quit tries the next auth after a failed send")
    expect("AUTH_TOKEN" not in _method(helper_src, "_authorized"), "pipe auth is the install secret only")
    expect("SO_REUSEADDR" not in helper_src, "exclusive bind is not shared")
    expect("multiprocessing" not in helper_src, "no multiprocessing pipe")
    expect(".bind(" not in helper_src, "helper no longer listens on TCP")
    expect('"/End"' in helper_src, "dead helper is ended")
    run_existing = _method(helper_src, "try_run_existing_task")
    expect("_task_is_running" in run_existing, "end only a stuck running task")
    expect(run_existing.find("wait_for_helper") < run_existing.find("end_helper_task"), "do not end a logon start first")
    expect("returncode" in run_existing, "/Run result is checked")
    expect("return wait_for_helper(" in run_existing, "True only when helper accepts")
    warm = _module_fn(helper_src, "warm_existing_helper")
    expect("helper_is_current" in warm, "warmup pings a current helper")
    expect("task_definition_current" in warm, "warmup starts only a current task")
    expect("try_run_existing_task" in warm, "warmup reuses the existing task run")
    expect("request_install_helper" not in warm, "warmup does not uac")
    expect("recover_stale_path" not in warm, "warmup does not recover")
    expect("retire_other_helper" not in warm, "warmup does not retire a helper")
    expect("install_helper_elevated" not in warm, "warmup does not register a task")
    expect('op": "start"' not in warm and "op': 'start'" not in warm, "warmup does not start tun")
    expect("arm_port53_block" not in warm, "warmup does not arm port-53")
    expect("arm_ipv6_block" not in warm, "warmup does not arm ipv6")
    expect(
        warm.find("helper_is_current") < warm.find("try_run_existing_task"),
        "current helper is not restarted",
    )
    expect(
        warm.find("task_definition_current") < warm.find("try_run_existing_task"),
        "stale task is not started",
    )
    req = _method(helper_src, "request_install_helper")
    expect("ShellExecuteExW" in req, "consent dialog is ShellExecuteEx")
    expect('lpVerb = "runas"' in req, "verb is runas")
    expect("consent_execute_mask()" in req, "runas uses the consent mask")
    expect("_SEE_MASK_NOASYNC" not in req, "NOASYNC is not applied to runas")
    expect("elevation_owner_hwnd" in req, "owner is the top-level window")
    expect("elevation_started" in req, "a failed consent launch is not success")
    expect("GetExitCodeProcess" in req, "unelevated or failed register is not success")
    expect("ShellExecuteW(" not in req, "unchecked ShellExecuteW is gone")
    expect("helper_task_exists" not in req, "caller decides when to re-register")
    app_src = ROOT.joinpath("app.py").read_text(encoding="utf-8")
    connect = _method(app_src, "connect")
    autoconnect = _method(app_src, "autoconnect")
    request = _method(app_src, "_request_and_start")
    retry = _method(app_src, "_apply_retry")
    poll = _method(app_src, "_poll_link_retry")
    arm = _method(app_src, "_arm_connect_attempt")
    ui_start = "\n".join((connect, autoconnect, request, retry, arm))
    expect("ping_helper" not in ui_start, "connect does not block on helper")
    expect("wait_for_helper" not in ui_start, "connect does not wait on UI thread")
    expect("try_run_existing_task" not in ui_start, "connect does not run the task on UI thread")
    expect("_request_and_start" in connect, "user connect starts through the shared request")
    expect("_request_and_start" in autoconnect, "autoconnect starts through the shared request")
    expect("request_connect" in request, "user start still uses request_connect")
    expect("request_autoconnect" in request, "autoconnect still uses request_autoconnect")
    expect("_arm_connect_attempt" in request, "accepted request arms the attempt")
    expect("poll_retry" in poll, "retry poll stays on poll_retry")
    expect("_apply_retry" in poll, "poll start goes through apply")
    expect("_arm_connect_attempt" in retry, "retry start arms the same attempt")
    expect("draw_connect(\"connecting\")" in arm, "connecting state from controller")
    expect(ui_start.count("draw_connect(\"connecting\")") == 1, "connecting is drawn once")
    expect("threading.Thread" in arm, "connect work is off the UI thread")
    expect(
        arm.find("draw_connect(\"connecting\")") < arm.find("threading.Thread"),
        "connecting is drawn before the worker",
    )
    boot = _method(app_src, "_boot_session")
    expect("warm_existing_helper" in boot, "gui start warms the helper")
    expect("_ensure_helper" not in boot, "gui start does not call _ensure_helper")
    expect("recover_stale_path" not in boot, "gui start does not recover")
    expect("request_install_helper" not in boot, "gui start does not uac")
    expect("skip_live_tun" in boot, "skip tun skips boot warmup")
    expect("except Exception" in boot, "warmup failure does not abort boot")
    expect(
        boot.find("warm_existing_helper") < boot.find("_reattach_snapshot"),
        "warmup runs before reattach",
    )
    expect(
        boot.find("except Exception") < boot.find("_reattach_snapshot"),
        "reattach still runs after a warmup exception",
    )
    expect("_boot_done" in boot, "boot still completes after warmup")
    reattach = _method(app_src, "_reattach_snapshot")
    expect("helper_is_current" in reattach, "reattach still pings the helper")
    expect("recover_stale_path" not in reattach, "reattach does not recover")
    expect("_ensure_helper" not in reattach, "reattach does not ensure helper")
    expect("warm_existing_helper" not in reattach, "reattach does not warm again")
    init = _method(app_src, "__init__")
    expect("_ensure_helper" not in init, "controller start does not ensure helper")
    expect("request_install_helper" not in init, "controller start does not uac")
    ensure = _method(app_src, "_ensure_helper")
    expect("try_run_existing_task" in ensure, "dead task is restarted")
    expect("task_definition_current" in ensure, "uac only when the task xml is stale")
    expect(
        ensure.find("task_definition_current") < ensure.find("request_install_helper"),
        "current xml does not ask for uac",
    )
    expect("retire_other_helper" in ensure, "old helper is quit before restart")
    expect("request_install_helper" in ensure, "stale task is re-registered")
    expect(ensure.find("ask_yes") < ensure.find("_after_modal"), "yes returns before elevation is scheduled")
    expect("_ask_on_main" not in ensure[ensure.find("_after_modal") :], "elevation is not inside the yes callback")
    after = _method(app_src, "_after_modal")
    expect("after_idle" in after, "elevation waits until the yes dialog is gone")
    expect("helper_task_exists" not in ensure, "existing task is not a hard stop")
    expect("start_engine" not in ensure, "GUI does not start sing-box")
    expect("recover_stale_path" in ensure, "stale tun recovered before watch")
    expect(ensure.find("recover_stale_path") < ensure.find("_watch_gui"), "recover before watch")
    serve_src = _method(helper_src, "serve")
    expect("threading.Thread" in serve_src, "helper accepts ping while start runs")
    expect("stop_engine_images" in serve_src, "helper boot kills leftover sing-box")
    expect(
        serve_src.find("stop_engine_images") < serve_src.find("drop_leftover_tun"),
        "boot kills image before drop tun",
    )
    expect("drop_leftover_tun" in serve_src, "helper boot drops leftover tun")
    expect("wait_until_ready" in helper_src, "ready is the clash API check")
    expect("engine_fail_text" not in helper_src, "log text is not the ready signal")
    expect("_fresh_start" not in app_src, "no fresh-start retry")
    expect("show_retry_notice" not in app_src, "no retry popup")
    expect("def teardown_vpn_session" in helper_src, "quit teardown API")
    expect("def recover_stale_path" in helper_src, "crash recover API")
    expect('op == "recover"' in helper_src, "recover helper op")
    stop_src = _method(helper_src, "_stop_locked")
    module_next = stop_src.find("\ndef ")
    if module_next > 0:
        stop_src = stop_src[:module_next]
    expect("stop_engine_images" not in stop_src, "stop does not scan leftover images")
    expect("sup.stop()" in stop_src, "stop closes the owned job")
    expect("drop_leftover_tun" in stop_src, "stop drops tun only when cleanup runs")
    start_src = _method(helper_src, "_start_locked")
    expect("_stop_locked" in start_src, "start tears down leftover first")
    expect("_probe_path" in start_src, "probe after leftover drop")
    expect(start_src.find("_stop_locked") < start_src.find("_probe_path"), "drop before probe")
    quit_src = _method(app_src, "_request_stop_and_destroy")
    expect("join(" not in quit_src, "quit does not block the window thread")
    expect("Thread" in quit_src, "quit teardown is a worker")
    expect("_post_ui" in quit_src, "worker reports back through the ui queue")
    expect("teardown_vpn_session" in app_src, "controller uses teardown API")
    expect("stop_helper_process" in app_src, "GUI shutdown stops helper process")
    shutdown_src = _method(app_src, "_shutdown_helper_and_tunnel")
    expect("teardown_vpn_session" not in shutdown_src, "quit uses helper quit only")
    expect("stop_helper_process" in shutdown_src, "shutdown requests helper exit")
    expect("_hide_ui_for_quit" in quit_src, "quit hides the UI before teardown")
    expect(quit_src.find("_hide_ui_for_quit") < quit_src.find("Thread"), "hide before worker")
    expect(quit_src.find("_shutdown_helper_and_tunnel") >= 0, "window close uses helper stop")
    expect('op == "quit"' in helper_src, "helper quit op")
    reap = _method(helper_src, "_reap_dead_gui")
    expect("request_exit" in reap, "dead GUI exits helper process")
    req = _method(helper_src, "request_exit")
    expect("exit_serve" in req, "request_exit ends serve loop")
    expect("self.stop()" in req, "request_exit drops tunnel")
    expect("server.close" in req, "request_exit unblocks the pipe accept loop")
    stop_helper_src = _method(helper_src, "stop_helper_process")
    expect("end_helper_task" in stop_helper_src, "GUI stop ends task")
    expect("_terminate_pid" in stop_helper_src, "leftover helper process is ended")
    expect("pipe_exists" in stop_helper_src, "pipe helper skips the legacy TCP probe")
    expect("min(4.0" not in stop_helper_src, "quit waits the full stop timeout")
    expect('{"op": "stop"}' not in stop_helper_src, "helper quit is not followed by stop")
    port_src = _method(helper_src, "helper_port_open")
    expect(port_src.find("pipe_exists") < port_src.find("_legacy_helper_open"), "pipe before TCP 41791")
    helper_main_src = ROOT.joinpath("helper_main.py").read_text(encoding="utf-8")
    expect("--stop-helper" in helper_main_src, "CLI helper stop for uninstall")
    stub_src = ROOT.joinpath("uninstall_stub.py").read_text(encoding="utf-8")
    expect("--stop-helper" in stub_src, "uninstall stub passes stop-helper")
    power_src = ROOT.joinpath("qt_power.py").read_text(encoding="utf-8")
    expect("def spin_angle" in power_src, "connect button animation")
    print("engine helper tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
