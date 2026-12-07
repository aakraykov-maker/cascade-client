# cascade-client

Own Windows per-user app. Path `E:\Projects\cascade-client`. Not a build of amnezia-client. Product title: **DarkM cascade-client**. Phone/V2Box and the live cascade live in `cascade-panel/CONTEXT.md`.

## Hard rule (this PC)

Do **not** start the Cascade tunnel on this PC during tests or installs unless the user explicitly asks. Launching `Cascade.exe` can autoconnect and steal the network. Amnezia must stay. Silent reinstall over the per-user install is allowed. Starting the app or clicking Connect is **not**, unless they explicitly ask again.

## Where work stopped (2026-12-07)

GitHub **Latest** is `v0.0.3beta` (not prerelease). `v0.0.3betatest` is a prerelease and is not Latest. Field clients that follow `/releases/latest` stay on 0.0.3beta. This PC's installed `cascade.version` is **0.0.3betatest**. Laptop (SSH `user@192.168.1.97`, key `%USERPROFILE%\.ssh\cascade_laptop_ed25519`, hostname WIN-IMG4UO0S11T) installed **0.0.3beta**. Do not start the tunnel on this PC. Amnezia must stay. Work path to the laptop is that SSH; RustDesk is only on this PC and is not the work path.

0.0.2fix8 in-app Accept did not install (parent stayed alive; helper timed out). The laptop busy-file install error was leftover `Cascade.exe --engine-helper` holding `%LOCALAPPDATA%\Programs\Cascade`. Source now has helper `op=quit`, GUI `_shutdown_helper_and_tunnel` / `--stop-helper`, and setup `stop_installed_helper` before rmtree. That fix is on the laptop payload (TCP `quit` exited the helper; install files unlocked). Killing the GUI without `quit` still left a helper until `--stop-helper` / TCP quit.

A 10-step laptop load study was **stopped**. Do not treat those rows as results: every sample had `running=False`. `load*` temp peers are not on the live xray list. Keep mylaptop. Do not start another load run unless asked.

Old stop point (crash on connect, admin every launch, Not responding) was this PC on older builds. Do not treat that as the laptop result. The 0.0.2fix4 update button failed because the frozen exe imported nacl and missed `_cffi_backend`. From **0.0.2fix6** the check does not import nacl until a signature verify, and cffi is packed. fix7 includes that.

## Updater

Every VPN user, including the owner, installs with the one installer and then receives builds only through the in-app updater. Full builds are not handed out separately.

A version string that ends in the suffix `test` (example `0.0.3betatest`) is a test version. Words that only contain those letters (`latest`, `contest`) are not. After this client is installed, the updater offers a test version only when the active VPN config name/remark is exactly `admin` (the owner). Any other config, and any build that is not that config, skips test versions and stays on the newest version that does not end in `test`. When the owner approves, the `test` suffix is removed (`0.0.3beta`) and that version is offered to everyone.

Old clients in the field still use GitHub `/releases/latest`, which ignores prereleases. A test release must be published as a GitHub prerelease (not as latest) so those clients never select it. Do not rely on replacing the asset after publish.

On this PC the installed client is **0.0.3betatest** (admin test channel). Laptop is **0.0.3beta**. 0.0.2fix8 Accept did not apply on the old client.

## Decisions already made

- Windows per-user app. Not an Amnezia build. Do not start the tunnel on this PC during tests. Amnezia must stay.
- Public GitHub: https://github.com/aakraykov-maker/cascade-client
- Installer download: https://github.com/aakraykov-maker/cascade-client/releases/latest/download/CascadeSetup.exe
- All versions: https://github.com/aakraykov-maker/cascade-client/releases
- README on the repo home has both links. Public text stays short English and does not say VPN, proxy, VLESS, sing-box, tunnel, or bypass.
- Current published Latest: **0.0.3beta** (tag `v0.0.3beta`). `v0.0.3betatest` is a GitHub prerelease. Small updates bump only the number after `fix` or the beta label. Label in the app is `ver.` plus that version. Comparer still orders `0.0.2` < `0.0.2fix` < `0.0.2fix2` < `0.0.3`.
- Latest release assets: `Cascade-payload.zip`, `Cascade-payload.zip.sig`, and `CascadeSetup.exe`. Older tags through `v0.0.2fix4` had their assets removed after a payload was published with a user profile. Published payloads must stay clean: no settings, no pasted link, no private key. Payloads are Ed25519-signed. Installer and updater verify the signature before unpack and reject zip-slip. Download hosts are pinned to GitHub. No GitHub token on the normal path.
- Private signing key file: `%LOCALAPPDATA%\CascadeClient\update-signing.key` (also a release-keys copy). Not in git. Drive upload was asked and not confirmed.
- Install dir default: `%LOCALAPPDATA%\Programs\Cascade`. The installer can pick another folder, writes an HKCU uninstall key so the app shows in Windows Apps, then closes. Checkbox «Открыть клиент, когда установка будет завершена» defaults on and starts the client only if it stays checked. The installer always downloads the newest signed payload from GitHub; the user only runs `CascadeSetup.exe`. Settings, kept across upgrades: `%LOCALAPPDATA%\CascadeClient`. Desktop shortcut: `DarkM cascade-client.lnk`. Start Menu shortcut exists.
- A black console flash on an older installer was `ModuleNotFoundError` for `_cffi_backend`, not Defender. The current installer is windowed.
- Upgrade: a newer installer removes only the older program folder, writes `cascade.version`, keeps settings, recreates shortcuts. `Cascade.exe` with no version file counts as older (the shipped 0.0.2). Same version repairs. A newer installed version is left in place with the Russian line `Уже установлена более новая версия`. If that program is running, setup asks in Russian before stopping only that process.
- Updates talk only to GitHub and must not require the cascade to be connected. Startup check remains. Settings button: `Проверить обновления` / `Check for updates`. No update: `Обновлений нет`. Check failed: `Не удалось проверить обновления`. Newer release dialog, exact: `Вам доступно обновление клиента. Хотите обновиться сейчас?` After yes, files replace when the app is closed.
- Why installed 0.0.2 often showed no update: it did check GitHub on startup, and 0.0.2fix is newer, but autoconnect opened another modal at the same time and the update dialog’s error was swallowed. That 0.0.2 binary cannot be patched in place. User was told to run the 0.0.2fix installer over it.
- English language switch exists. Russian is the default. Language is stored in the settings file.
- Public tree of `engine.py` no longer has the old hardcoded server address. Git history still has it. History was not rewritten. Do not publish that address again.
- Add server with «+» and one pasted line. Do not print the full link. Ctrl+V must use virtual key code **86** so the Russian layout works. Shift+Insert works. Right-click posts a real Tk menu «Вставить».
- Two bypasses, each with a short explanation in settings. «Напрямую, без каскада»: chosen `.exe` goes direct; everything else via the cascade. «Локальная сеть напрямую» (`lan_direct`, default off): 10/8, 172.16/12, and 192.168/16 go direct for every program, except the cascade server host and the TUN subnet. Home and settings say «VPN подключение», not «личный каскад». The line «DNS Windows менять не нужно» is gone. While idle, a lamp by the power button probes the profile server (green/red) and does not mark the app connected. Not all of these were confirmed on the laptop screen (Tk exposes no widget text).
- Autostart and autoconnect remain. Window is not always-on-top (`HWND_NOTOPMOST`).
- A partial recolor exists (obsidian background, cyan power button) but the layout is still the old one. The user rejected that as the finished design.
- Mobile mockups only, not the app: `E:\Projects\cascade-client\design\mobile-ui\` (`00` overview through `05` bypass). Not a Figma file.

## PENDING redesign — not started

The user has **not** said «да». Do **not** start it. Next chat implements only after an explicit yes.

Keep:

- One pasted line: +, Ctrl+V, «Вставить», Shift+Insert.
- Connect and disconnect.
- Exe bypass list, same meaning.
- Autostart and autoconnect.
- Window not always-on-top.
- Routing stays on the server. No DNS toggle and no country picker in the client.
- One installer.

New interface, not an Amnezia clone: own layout with Главная, Серверы, Напрямую, Настройки. Obsidian, cyan and electric blue, round power button. Title DarkM cascade-client.

New functions if they say yes:

1. Live download and upload speed from the tunnel. Idle is 0, not a stuck number.
2. Saved server list. Each row shows ping. One selected server is connected.
3. Add a server only by pasting the line. No file, no JSON.
4. Tray icon: closing the window must not drop the connection.
5. Current connection time and a short Russian error if connect fails.
6. Bytes down and up for this session.

Explicitly **not** in the plan unless they ask later: DNS switch, country choice, the panel's user list. No kill-switch on this PC, because Amnezia is also running and they would fight.
