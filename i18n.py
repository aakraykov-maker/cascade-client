"""User-visible strings. Russian is the default. English is optional."""

from __future__ import annotations

DEFAULT_LANG = "ru"

STRINGS: dict[str, dict[str, str]] = {
    "ru": {
        "subtitle": "VPN подключение",
        "nav_home": "⌂  Главная",
        "nav_settings": "⚙  Настройки",
        "status_off": "Отключено",
        "status_on": "Подключено",
        "status_connecting": "Подключение…",
        "no_config": "Нет конфигурации",
        "configs": "Конфигурации",
        "empty_profiles": "Нажмите + и вставьте ссылку vless://, которую вам выдали.",
        "autostart": "Автозапуск",
        "autostart_hint": "Открывать Каскад вместе с Windows",
        "autoconnect": "Автоподключение",
        "autoconnect_hint": "Подключаться к каскаду при запуске программы",
        "bypass_title": "Напрямую, без каскада",
        "bypass_hint": (
            "Только выбранные программы идут в интернет напрямую, "
            "через обычную сеть компьютера. "
            "Все остальные программы идут через VPN."
        ),
        "bypass_empty": "Список пуст — все программы идут через VPN.",
        "lan_direct": "Локальная сеть напрямую",
        "lan_direct_hint": (
            "Адреса 10.0.0.0/8, 172.16.0.0/12 и 192.168.0.0/16 идут напрямую "
            "для всех программ. Остальные адреса идут через VPN. "
            "Адрес сервера каскада и подсеть TUN в это правило не входят."
        ),
        "add_program": "Добавить программу",
        "remove": "Убрать",
        "delete_config": "Удалить",
        "delete_wait": "Дождитесь окончания подключения.",
        "add_server": "Добавить сервер",
        "paste_link": "Вставьте ссылку vless://",
        "cancel": "Отмена",
        "add": "Добавить",
        "exe_dialog": "Программа вне каскада",
        "exe_filter": "Программа",
        "pick_program": "Выберите программу в списке.",
        "language_label": "Язык",
        "language_hint": "English",
        "paste": "Вставить",
        "default_name": "Каскад",
        "need_exe": "Нужен файл программы .exe",
        "exe_exists": "Эта программа уже в списке.",
        "add_config_first": "Сначала добавьте конфигурацию.",
        "skip_tun": "Подключение Tun на этом запуске пропущено.",
        "tun_admin": "Нужно один раз разрешить службу подключения. После этого запрос больше не появится.",
        "tun_helper_failed": "Служба подключения не запустилась.",
        "update_title": "Обновление",
        "update_body": "Вам доступно обновление клиента. Хотите обновиться сейчас?",
        "update_yes": "Да",
        "update_no": "Нет",
        "check_updates": "Проверить обновления",
        "update_none": "Обновлений нет.",
        "update_check_failed": "Не удалось проверить обновления.",
        "err_need_link": "нужна ссылка vless://",
        "err_link_parts": "в ссылке нет сервера, порта или id",
        "err_uuid": "id в ссылке не похож на UUID",
        "err_tls": "этот клиент принимает только VLESS без TLS",
        "err_tcp": "этот клиент принимает только VLESS TCP",
        "err_json_vless": "в JSON нет исходящего VLESS",
        "err_json_stream": "этот клиент принимает только VLESS TCP без TLS",
        "err_json_vnext": "JSON VLESS без vnext",
        "err_json_user": "JSON VLESS без пользователя",
        "err_json_incomplete": "JSON VLESS неполный",
        "err_not_json": "файл не JSON",
        "err_json_shape": "JSON неожиданной формы",
        "err_json_missing": "в JSON нет VLESS",
        "err_empty": "пустой профиль",
        "err_singbox_zip": "в архиве sing-box нет sing-box.exe",
        "err_singbox_sum": "контрольная сумма архива sing-box не совпала",
        "err_singbox_get": "не удалось получить sing-box.exe",
    },
    "en": {
        "subtitle": "VPN connection",
        "nav_home": "⌂  Home",
        "nav_settings": "⚙  Settings",
        "status_off": "Disconnected",
        "status_on": "Connected",
        "status_connecting": "Connecting…",
        "no_config": "No configuration",
        "configs": "Configurations",
        "empty_profiles": "Press + and paste the vless:// line you were given.",
        "autostart": "Start with Windows",
        "autostart_hint": "Open Cascade when Windows starts",
        "autoconnect": "Connect on start",
        "autoconnect_hint": "Connect to cascade when the program starts",
        "bypass_title": "Direct, without the VPN",
        "bypass_hint": (
            "Only the listed programs use the computer's usual network. "
            "Every other program uses the VPN."
        ),
        "bypass_empty": "The list is empty — every program uses the VPN.",
        "lan_direct": "Local network direct",
        "lan_direct_hint": (
            "Destinations in 10.0.0.0/8, 172.16.0.0/12, and 192.168.0.0/16 go direct "
            "for every program. Other destinations use the VPN. "
            "The cascade server host and the TUN subnet are not in this rule."
        ),
        "add_program": "Add program",
        "remove": "Remove",
        "delete_config": "Delete",
        "delete_wait": "Wait until the connection finishes.",
        "add_server": "Add server",
        "paste_link": "Paste the vless:// line",
        "cancel": "Cancel",
        "add": "Add",
        "exe_dialog": "Program outside cascade",
        "exe_filter": "Program",
        "pick_program": "Select a program in the list.",
        "language_label": "Language",
        "language_hint": "English",
        "paste": "Paste",
        "default_name": "Cascade",
        "need_exe": "Choose a .exe program file",
        "exe_exists": "This program is already in the list.",
        "add_config_first": "Add a configuration first.",
        "skip_tun": "Tun connect is skipped for this launch.",
        "tun_admin": "Allow the connection helper once. After that, Windows will not ask again.",
        "tun_helper_failed": "The connection helper did not start.",
        "update_title": "Update",
        "update_body": "A client update is available. Do you want to update now?",
        "update_yes": "Yes",
        "update_no": "No",
        "check_updates": "Check for updates",
        "update_none": "No updates.",
        "update_check_failed": "Could not check for updates.",
        "err_need_link": "need a vless:// link",
        "err_link_parts": "the link has no server, port, or id",
        "err_uuid": "id in the link does not look like a UUID",
        "err_tls": "this client accepts only VLESS without TLS",
        "err_tcp": "this client accepts only VLESS TCP",
        "err_json_vless": "JSON has no outbound VLESS",
        "err_json_stream": "this client accepts only VLESS TCP without TLS",
        "err_json_vnext": "JSON VLESS has no vnext",
        "err_json_user": "JSON VLESS has no user",
        "err_json_incomplete": "JSON VLESS is incomplete",
        "err_not_json": "file is not JSON",
        "err_json_shape": "JSON has an unexpected shape",
        "err_json_missing": "JSON has no VLESS",
        "err_empty": "empty profile",
        "err_singbox_zip": "archive has no sing-box.exe",
        "err_singbox_sum": "archive checksum did not match",
        "err_singbox_get": "could not get sing-box.exe",
    },
}


def t(key: str, lang: str) -> str:
    code = (lang or DEFAULT_LANG).strip().lower()
    if code not in STRINGS:
        code = DEFAULT_LANG
    table = STRINGS[code]
    return table.get(key) or STRINGS[DEFAULT_LANG].get(key) or key
