# cascade-client

Own Windows per-user app. Path `E:\Projects\cascade-client`. Not a build of amnezia-client. Product title: **DarkM cascade-client**. Phone/V2Box and the live cascade live in `cascade-panel/CONTEXT.md`.

## Hard rule (this PC)

Do **not** start the Cascade tunnel on this PC during tests or installs unless the user explicitly asks. Launching `Cascade.exe` can autoconnect and steal the network. Amnezia must stay. Silent reinstall over the per-user install is allowed. Starting the app or clicking Connect is **not**, unless they explicitly ask again.

## Where work stopped (2026-12-06) — live problems, not fixed

The installed client **crashes when they try to connect**. It still **asks for administrator rights on every launch**. A normal launch almost always goes to **Not responding** and there is **no connection**.

Next work also adds a **connect-button animation** while connection attempts are in progress, so the button shows that tries are happening.

Do **not** turn the VPN on or off on this PC unless they ask again.

The **0.0.2fix** code tried to delay the connected state, to ask for admin once via a scheduled task, and to avoid stealing routes early. **That did not fix what the user sees.** Do not treat those code changes as a finished fix.

## Decisions already made

- Windows per-user app. Not an Amnezia build. Do not start the tunnel on this PC during tests. Amnezia must stay.
- Public GitHub: https://github.com/aakraykov-maker/cascade-client
- Installer download: https://github.com/aakraykov-maker/cascade-client/releases/latest/download/CascadeSetup.exe
- All versions: https://github.com/aakraykov-maker/cascade-client/releases
- README on the repo home has both links. Public text stays short English and does not say VPN, proxy, VLESS, sing-box, tunnel, or bypass.
- Current published version: **0.0.2fix**. Comparer: `0.0.2` < `0.0.2fix` < `0.0.2fix2` < `0.0.3`. Label in the app is `ver.` plus that version.
- Release `v0.0.2fix` is latest and has `Cascade-payload.zip`, `Cascade-payload.zip.sig`, and `CascadeSetup.exe`. Payloads are Ed25519-signed. Installer and updater verify the signature before unpack and reject zip-slip. Download hosts are pinned to GitHub. No GitHub token on the normal path.
- Private signing key file: `%LOCALAPPDATA%\CascadeClient\update-signing.key` (also a release-keys copy). Not in git. Drive upload was asked and not confirmed.
- Install dir: `%LOCALAPPDATA%\Programs\Cascade`. Settings, kept across upgrades: `%LOCALAPPDATA%\CascadeClient`. Desktop shortcut: `DarkM cascade-client.lnk`. Start Menu shortcut exists. Installer does not start the app.
- A black console flash on an older installer was `ModuleNotFoundError` for `_cffi_backend`, not Defender. The current installer is windowed.
- Upgrade: a newer installer removes only the older program folder, writes `cascade.version`, keeps settings, recreates shortcuts. `Cascade.exe` with no version file counts as older (the shipped 0.0.2). Same version repairs. A newer installed version is left in place with the Russian line `Уже установлена более новая версия`. If that program is running, setup asks in Russian before stopping only that process.
- Updates talk only to GitHub and must not require the cascade to be connected. Startup check remains. Settings button: `Проверить обновления` / `Check for updates`. No update: `Обновлений нет`. Check failed: `Не удалось проверить обновления`. Newer release dialog, exact: `Вам доступно обновление клиента. Хотите обновиться сейчас?` After yes, files replace when the app is closed.
- Why installed 0.0.2 often showed no update: it did check GitHub on startup, and 0.0.2fix is newer, but autoconnect opened another modal at the same time and the update dialog’s error was swallowed. That 0.0.2 binary cannot be patched in place. User was told to run the 0.0.2fix installer over it.
- English language switch exists. Russian is the default. Language is stored in the settings file.
- Public tree of `engine.py` no longer has the old hardcoded server address. Git history still has it. History was not rewritten. Do not publish that address again.
- Add server with «+» and one pasted line. Do not print the full link. Ctrl+V must use virtual key code **86** so the Russian layout works. Shift+Insert works. Right-click posts a real Tk menu «Вставить».
- Bypass list «Напрямую, без каскада»: chosen `.exe` goes direct via process name → direct; everything else via the cascade. Not verified on a live tunnel here.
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
