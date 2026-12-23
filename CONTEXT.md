# cascade-client

Own Windows per-user app. Path `E:\Projects\cascade-client`. Not a build of amnezia-client. Product title: **DarkM cascade-client**. Server, panel, phone V2Box, and the long plan live in `cascade-panel/CONTEXT.md`. Do not copy those facts here.

## Hard rule

Agents must not start the Cascade tunnel here, press Connect, or launch the installed client (`Cascade.exe` can autoconnect and steal the network) unless the owner explicitly asks. Amnezia on this PC stays. Reinstall only if the owner asks again.

Laptop checks stay the owner's, by hand. Agents must not SSH to the laptop, install on it, launch its client, or change its task. Do not name laptop addresses or hostname.

Do not record which client version is installed on this PC. The owner will check later.

Insufficient data: ask first. Wait for «да, делай» before editing product files. A working-product change is split into small stages; after each stage stop and give manual test steps; continue only after «продолжай». Live servers, routers, and external accounts stay read-only unless the current task explicitly allows changes. Do not commit unless asked. Do not promote or cut a release as an automatic next step. Chat replies stay Russian; this canon stays English.

## Releases and updates

Source `APP_VERSION` in `version.py` is `0.1.3releasetest.2`. GitHub Latest remains `v0.1.3release`, published 2026-12-23, commit `6cb4f21d1e3c47861bce2afe6b318d7ee4b847be`. It is the public stable build of the previous test `v0.1.2releasetest.1`. `v0.1.2releasetest.1` remains a prerelease. Test builds stay GitHub prereleases. Do not promote a test build to Latest unless the owner asks. Do not install **v0.0.4betatest.4** or **.5**. Owner tests GitHub builds, not source, via in-app auto-update to GitHub prereleases. Each accepted code stage gets a new test prerelease when the owner asks. Owner on 2026-12-23 asked to publish that test build as public 0.1.3release.

Windows client stages 1-6 of 2026-12-23/24: Stage 1 is prerelease `v0.1.3releasetest.1`. Stage 2 had no code change and no release. Stage 3 is prerelease `v0.1.3releasetest.2`. Latest remains `v0.1.3release`.

Public payload logging stays redacted; full destination logs stay test-version only.

Public installer stays `CascadeSetup.exe` on tag `v0.1.0release`. `v0.1.1release` has no setup asset. CascadeSetup.exe on `v0.1.0release` was not replaced. That published installer must not be replaced. Setup calls GitHub `/releases/latest` with no token, then downloads `Cascade-payload.zip` and `Cascade-payload.zip.sig`.

Every user installs with the one installer and then receives builds only through the in-app updater. Payloads are Ed25519-signed. Installer and updater verify the signature before unpack and reject zip-slip. Download hosts are pinned to GitHub. No GitHub token on the normal path. Published payloads stay clean: no settings, no pasted link, no private key. Signing key path: `%LOCALAPPDATA%\CascadeClient\update-signing.key`. Not in git.

A test release must be a GitHub prerelease so old clients that read `/releases/latest` never select it. Source `is_test_version` matches `(?:\d|beta|fix|release)test(?:\.\d+)?$`. The 0.1.1release build matcher was stricter: `(?:\d|beta|fix)test(?:\.\d+)?$`. `allows_test_update` is an exact casefold match of the active profile name or vless remark: `admin`, `mylaptop`, or `LapTopRazLom`. Panel login `admin` is unrelated.

Updater protocol is unchanged. Auto-update from an older test build can fail at apply with WinError 5 because the updater always sets `CREATE_BREAKAWAY_FROM_JOB` and Cascade had been started from a job parent. Workaround: fully quit Cascade and start it from the Start Menu.

Public README is out of this cleanup. Do not treat README as the canon.

## Engine and DNS

TUN address is IPv4 `/30` only. IPv6 reject stays. `::/0` is not added. `strict_route` stays false. No full tunnel. No kill switch. Cascade routing stays on the entry. IPv6/full tunnel not started.

Port-53 block on hardware adapters while the tunnel is up exists in Windows client source (`dns_guard.py`). Rule name `DarkMCascade53`. In Stage 3 source it arms after `start_singbox` and before `wait_until_ready`. Ready path only flushes DNS. Fail-open if arm fails. PowerShell implementation unchanged. This cleanup did not retest a live leak. Client Python has no 3478/19302 block.

DNS resolver cache flush uses `DnsFlushResolverCache` after successful ready and after teardown of a brought-up session. No flush on GUI reattach, already-ready start, recover-keep-alive, or unreachable-before-steal. Flush failure does not fail Connect/Disconnect. No ipconfig, no Winsock/IP reset.

Stage 2: owner chose not to add a post-TUN path request. Amnezia does not wait for a working internet path before Connected. Cascade keeps the existing 2s pre-steal TCP probe to the entry. Connected criteria stay: process, Clash `/version`, TUN adapter.

Public `v0.1.3release` includes: drop-reason and lifecycle log tokens; port-53 missing-rule clear treated as success; ghost hardware alias skipped on arm; recover/start do not clear a live tunnel's port-53 block; iface-gone leaves Connected and reconnects through `_ensure_helper`; degraded notice «Связь плохая» is fail-open; local health is Clash API plus recent DNS; GUI restart reattaches without a second engine. No kill switch. `strict_route` stays false.

## UI

R5 is done and the owner accepted it. Source is Qt-only: no `ui.py`, `gui_main.py` launches only `try_launch_qt`, `--legacy-ui` is gone. Four tabs: Главная, Серверы, Напрямую, Настройки. Tray uses `assets/cascade.ico` plus a state dot. EqualTabBar shares the width. Token `#1A1F26` on surface and ground stays a hairline. Do not bring the header «Нет» chip back. «Обновлений нет.» stays on the Settings page only.

Before cascade-client UI edits, read the skill files listed in `E:\Projects\cascade-client\.cursor\rules\ui-stage-skills.mdc`.

## Where work stopped

Windows client stages 1-3 of 2026-12-23/24 are done in source. Stage 1 published as `v0.1.3releasetest.1`; owner later said the Stage 1 manual check had no problems. Stage 2: no code, no release. Stage 3 published as `v0.1.3releasetest.2`. Owner has not yet reported the Stage 3 hand-check result. Latest remains `v0.1.3release`. CascadeSetup.exe on `v0.1.0release` unchanged. Source `APP_VERSION` is `0.1.3releasetest.2`.

Next planned stage is Stage 4: replace PowerShell/WMI on the tunnel path with Win32/WFP, same port-53 semantics; replace helper PID discovery via Get-CimInstance with Toolhelp + QueryFullProcessImageNameW. Do not start Stage 4 until the owner continues. IPv6/full tunnel not started. Cascade routing stays on the entry. Updater protocol unchanged.

Public `v0.1.3release` is live. Further drop diagnosis waits for new logs.

VPN stability stages 1-3 from the 2026-12-21 plan shipped inside that public release.
- Stage 1 (history, still accurate): while want_connected, two consecutive helper status misses on the 5s tick are a real loss (health_api_lost) and reconnect calls _ensure_helper before the next start. One miss stays connected. No kill switch. strict_route stays false.

Diagnosis kept:
- 2026-12-22 owner report on `0.1.2releasetest.1` showed a ~20s stall at 03:57 UTC+7 with tunnel still up, probe up, DNS deadlines, clash stats unavailable.
- `powershell.exe` Telegram timeouts went direct because `powershell.exe` was on the process bypass list during that test; client PowerShell itself is only local firewall/WMI. Current settings after 2026-12-22 04:06 no longer list `powershell.exe`.
