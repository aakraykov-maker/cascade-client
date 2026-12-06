# cascade-client

Own Windows installable app for the same cascade. Path `E:\Projects\cascade-client`. Not a build of amnezia-client. **sing-box VLESS** inside. Phone/V2Box and the live cascade live in `cascade-panel/CONTEXT.md`. Product title: **DarkM cascade-client**.

## Hard rule (this PC)

Do **not** start the Cascade tunnel on this PC during tests or installs. Launching `Cascade.exe` can autoconnect and steal the network. Amnezia on UDP **33528** must stay. The user **did** install the client themselves and asked to reinstall after code changes. Silent reinstall over the per-user install is allowed. Starting the app or clicking Connect is **not**, unless they explicitly ask again.

## Built (2026-12-06) — current app, not the redesign

- Name: DarkM cascade-client. Installer: `E:\Projects\cascade-client\Output\CascadeSetup.exe`. Per-user under `%LOCALAPPDATA%\Programs\Cascade`. Does not replace Amnezia.
- Add server with «+» and one pasted line. Do not print the full link. Ctrl+V must use virtual key code **86** so the Russian layout works. Shift+Insert works. Right-click posts a real Tk menu «Вставить».
- Bypass list «Напрямую, без каскада»: chosen `.exe` goes direct via sing-box `process_name` → `direct`; everything else via the cascade. Not verified on a live tunnel here.
- Autostart and autoconnect remain. Window is not always-on-top (`HWND_NOTOPMOST`).
- A partial recolor exists (obsidian background, cyan power button) but the layout is still the old one. The user rejected that as the finished design.
- Mobile mockups only, not the app: `E:\Projects\cascade-client\design\mobile-ui\` (`00` overview through `05` bypass). Not a Figma file.
- Local git exists. Private GitHub `aakraykov-maker/cascade-client` was created and **not pushed**.

## PENDING redesign — not started

The user has **not** said «да». Do **not** start it. Next chat implements only after an explicit yes.

Keep:

- One `vless://` line: +, Ctrl+V, «Вставить», Shift+Insert.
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
