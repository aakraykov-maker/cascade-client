# cascade-client

Windows program for this house cascade only. Path `E:\Projects\cascade-client`. Looks and behaves like the Amnezia client (connect control, current config name, config list, settings). The engine is not AmneziaWG: plain VLESS TCP, no TLS, sing-box TUN with destination sniffing so Windows DoH can stay on. Public endpoint only (never `192.168.1.45` as the only address).

Private fork-in-spirit of the Amnezia *interface*, not a build of [amnezia-vpn/amnezia-client](https://github.com/amnezia-vpn/amnezia-client). Do not compile that Qt tree here.

## Install

1. Build on a machine with Python 3, PyInstaller, and Inno Setup 6: `py -3 -m PyInstaller --noconfirm --windowed --name Cascade --add-data "bin/sing-box.exe;bin" app.py` then compile `installer/cascade.iss`.
2. Produced installer (when the build finished): `E:\Projects\cascade-client\Output\CascadeSetup.exe`.
3. Installs per-user under `%LOCALAPPDATA%\Programs\Cascade`. Does not replace the AmneziaVPN Windows service. Do not install on the PC that already uses Amnezia UDP 33528 if a live TUN would drop that tunnel.

First run can download official sing-box v1.14.7 if `bin/sing-box.exe` is missing.

## Settings (persist in `%LOCALAPPDATA%\CascadeClient\settings.json`)

- **Автозапуск** — Settings page, first switch. Writes `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` value `CascadeClient`.
- **Автоподключение** — Settings page, second switch. Connects on app start when a config is selected.

Import: panel JSON or `vless://` (Главная → Файл / Ссылка).

## Stopped / next

2026-12-05: own Windows app + Inno installer path above. Live TUN was not started on the panel PC. cascade-panel `desktop\` remains as the older script client.
