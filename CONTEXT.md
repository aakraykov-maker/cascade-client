# cascade-client

Own Windows per-user app. Path `E:\Projects\cascade-client`. Not a build of amnezia-client. Product title: **DarkM cascade-client**. Phone/V2Box and the live cascade live in `cascade-panel/CONTEXT.md`.

## Hard rule (this PC and the laptop)

Agents must not start the Cascade tunnel here, press Connect, or launch the installed client (`Cascade.exe` can autoconnect and steal the network) unless the owner explicitly asks again. Silent reinstall over the per-user install is allowed. On 2026-12-15 the owner ran the installed test client on this PC (TUN failure, then the .25 voice test). Both results are under Where work stopped. Amnezia was turned back on and must stay. Do not reopen the TUN failure unless it happens again.

Laptop checks stay the owner's, by hand. Agents must not SSH to the laptop, install on it, launch its client, or change its task. Subagents: medium reasoning, fast off.

Stable **Latest** for everyone is **`v0.1.1release`** (2026-12-19). Test builds stay GitHub prereleases. Do not promote a test build to Latest. Do not install **v0.0.4betatest.4** or **.5** (incomplete).

## Release 0.1.1 (2026-12-19)

**0.1.1release** is GitHub Latest: tag `v0.1.1release`, stable, not a prerelease. Commit `1aca9c69479c94ecdb3ea24d085d2b8687485165` on master. Updater offers it to 0.1.0release off the test channel. CascadeSetup.exe was not rebuilt; the public-branch installer link is still the 0.1.0 setup, and that setup downloads Latest. This release does not close the DNS leak. The leak and the undone stages are in `cascade-panel/CONTEXT.md`. Later the same day the Start Menu client was updated to test **0.1.1releasefixtest.1** (see Session 2026-12-19).

TUN address is the IPv4 /30 only. Removed `fdfe:dcba:9876::1/126` from tun address and `fdfe:dcba:9876::/126` from route_address. `ip_version` 6 reject stays. `::/0` was not added. Reason: sing-box died on every profile with "set ipv6 address: Element not found" before connect.

## Session 2026-12-19 (test suffix, leftover exe, installer)

Installed **0.1.1release** treats a version as a test only when the suffix matches `(?:\d|beta|fix)test(?:\.\d+)?$`. Tag `v0.1.1releasetest.1` is a prerelease with signed assets; that installed client drops it, so ADMIN saw no updates. Tag `v0.1.1releasefixtest.1` matches and is newer than `0.1.1release`. The Start Menu client on this PC was updated to **0.1.1releasefixtest.1**. That build blocks outbound UDP/TCP port 53 on hardware adapters only while the tunnel is up, skips Amnezia and the cascade adapter, and logs the real sing-box stderr line. Stable Latest stayed `v0.1.1release`.

A leftover **0.1.0release** exe at `%LOCALAPPDATA%\Programs\Cascade\Cascade.exe` cannot verify update signatures: the frozen build has no `nacl._sodium`. The Start Menu shortcut points at `%LOCALAPPDATA%\Programs\Cascade\Cascade\Cascade.exe`. A 0.1.1release check once failed with WinError 10013 before download; a later check reached GitHub.

`allows_test_update` is true when the active profile name or vless remark casefolds to `admin`, `mylaptop`, or `LapTopRazLom`. Panel login `admin` is unrelated.

Public installer is still `CascadeSetup.exe` on tag `v0.1.0release`. `v0.1.1release` has no setup asset. The user required that this published installer not be replaced. Setup calls `https://api.github.com/repos/aakraykov-maker/cascade-client/releases/latest` with no token, then downloads `Cascade-payload.zip` and `Cascade-payload.zip.sig`. It does not read a local config or require an existing client. Dialog «Не удалось проверить последнюю версию.» means that Latest request failed or the body was rejected, before any local install check. On 2026-12-19 a fresh PC (Windows user Professional) showed that dialog on first install. From the development PC the same API returned HTTP 200 and tag `v0.1.1release`; the setup exe and payload downloaded; the payload signature verified. `v0.1.1release` is public, not draft, not prerelease, and is Latest. The other PC was not inspected. Browser access to github.com is not the same request as api.github.com. No account was added to the installer.

## Where work stopped (2026-12-18)

Stages 1 through R4 are done. Do not redo them. Next stage is R5 only. Current test prerelease is **v0.1.1releasefixtest.1** (see Session 2026-12-19). Published Latest is **v0.1.1release** (see Release 0.1.1). Do not promote a test build.

**v0.0.4betatest.36** — the owner rejected the header chip that only said «Нет». The chip and its empty header strip are removed. «Обновлений нет.» stays on the Settings page only. No modal for a no-update result. Commit `18ae245`. The owner had not yet confirmed .36 in chat; they had said the rest of .35 looked fine. Do not bring the header «Нет» chip back.

**v0.0.4betatest.35** — R4: settings one page; per-server latency while the Servers tab is visible (45 s); 6 s delete undo with inline confirm for the connected server; inline errors with Подробнее and Сохранить отчёт; startup update question stays the modal; tray tooltip is state plus server name when connected; first-run «Вставить из буфера». Sites and IP on Напрямую were already present.

**v0.0.4betatest.34** — top tabs share the full window width; tray uses the program icon and a live state.

**v0.0.4betatest.33** — R3 Obsidian Cascade visual layer and motion.

R5 is not started. Delete the Tk UI, `--legacy-ui`, the automatic Tk fallback, and the dead `ask_close_choice` / `confirm_vpn_off`. Keep the PySide6 UI. One prerelease. Before starting, the before-stage message still waits for «готово».

Previous stop (2026-12-17): R2 Qt shell is the default window in prerelease **v0.0.4betatest.32** (test channel only). Four tabs: Главная, Серверы, Напрямую, Настройки. X hides to tray. `--legacy-ui` still opens Tk until R5 removes it. A real Qt failure before the first window still falls back to Tk until R5.

**v0.0.4betatest.31** did start the Qt path. `Controller` then called Tk `iconbitmap` because `QtWindowHost` had no `apply_icon`. That `AttributeError` happened before `show()`, `try_launch_qt` returned False, and the owner got the old Tk window. The frozen tree already had PySide6 and `qwindows.dll`. The fix is `QtWindowHost.apply_icon`. `LapTopRazLom` is a test-update name only after .32 is installed. R3 visual layer was not in .32.

Previous installed test that connected was **v0.0.4betatest.30**. The owner confirmed that build connects and traffic flows.

## R2 — Qt shell (shipped in .31–.32; do not redo)

Default UI is Qt. `--legacy-ui` uses Tk. Auto fallback to Tk if Qt does not start. Test channel only. `LapTopRazLom` is allowed next to `admin` and `mylaptop`.

The design skills below do not auto-load because they are large. Before any R2 UI edit the agent must Read each of these files in full and follow them. The same Read applies on UI stages R3, R4, and R5. The always-applied rule is `E:\Projects\cascade-client\.cursor\rules\ui-stage-skills.mdc`. Do not paste the skill bodies.

- `C:\Users\darkm\.agents\skills\impeccable\SKILL.md`
- `C:\Users\darkm\.agents\skills\design-taste-frontend\SKILL.md`
- `C:\Users\darkm\.agents\skills\design-taste-frontend\references\app-screens.md`
- `C:\Users\darkm\.agents\skills\ui-ux-pro-max-skill\SKILL.md`
- `C:\Users\darkm\.agents\skills\emil-design-eng\SKILL.md`
- `C:\Users\darkm\.agents\skills\animate\SKILL.md`
- `C:\Users\darkm\.agents\skills\apple-design\SKILL.md`
- `C:\Users\darkm\.agents\skills\windows-desktop-e2e\SKILL.md`

## R1 (done) — v0.0.4betatest.30

R1 code: `ui_port.py`, `update_flow.py`, `latency.py` (`tcp_connect_latency_ms` is not wired to the lamp). `ui.py` delegates update check/apply and has `set_traffic_values`. `TkScheduler` owns Controller timers. Entry is `cascade_entry.py`; `helper_main.py` and `updater_main.py` do not import tkinter. `gui_main.py` is the GUI path. Non-frozen helper/install/autostart spawn `cascade_entry.py`. Frozen argv is still `Cascade.exe` plus one flag. Tk UI remains. `--legacy-ui` is not implemented (that is R2). `HELPER_PROTO` is still 3. `engine.py` `build_singbox_config` was not changed in the .30 fix.

.29 bug, fixed in .30: after the update the helper restarted while a virtual adapter (Amnezia, ifType 53) held the IPv4 default route. sing-box `auto_detect_interface` skips virtual adapters and bound the VLESS dial to Ethernet; Windows returned 10013. The UI showed connected with no traffic. The phone through the servers was fine. Fix: `engine_helper.winning_uplink_alias` and `apply_uplink_bind` set `bind_interface` on proxy and direct once at `write_start_config`. Virtual adapters are eligible. Own TUN alias is exactly `D.Mayar's NET` (ASCII apostrophe); legacy `cascade` is skipped. The choice is once per tunnel start, not per website. Server split routing is unchanged.

Servers, Reality, inbounds, and cascade-stats were not changed in R1. Do not install a second measurer.

Skills used on the .30 fix:

- `C:\Users\darkm\AppData\Local\Cursor\AgentStores\cursor_agent_stores\u447616757\files\skills\systematic-debugging\SKILL.md`
- `C:\Users\darkm\AppData\Local\Cursor\AgentStores\cursor_agent_stores\u447616757\files\skills\verification-before-completion\SKILL.md`
- `C:\Users\darkm\AppData\Local\Cursor\AgentStores\cursor_agent_stores\u447616757\files\skills\writing-plans\SKILL.md`
- `C:\Users\darkm\.cursor\plugins\cache\cursor-public\cursor-team-kit\bcb1b6a7e2ff21ce0adcc5810bf5fbfb5879805a\skills\verify-this\SKILL.md`
- `C:\Users\darkm\.cursor\plugins\cache\cursor-public\cursor-team-kit\bcb1b6a7e2ff21ce0adcc5810bf5fbfb5879805a\skills\deslop\SKILL.md`

### Long-plan, still in force

Long-plan stages 1–8 are done. Stage 7 shipped as **v0.0.4betatest.28** (detail below). Do not redo stage 7. Stage 6 is .26 then .27 below. Before stage 7, the owner confirmed installed **0.0.4betatest.27** was tested and fine.

Panel stage 8 is the PIN unlock; the owner confirmed the dist exe. Google sign-in is cancelled.

Stage 9's repair is already applied: the long VPS exit queue was replaced with fq_codel. Do not redo it. It stays open until the owner says the minute-long foreign stalls are gone.

Stage 10 (maintenance window: Keenetic reboot, VPS reboot, WAN unplug, power-loss writeup) is cancelled. Do not run it. Agents must not reboot the Keenetic or the VPS.

On 2026-12-17 odarkmo was rebooted exactly once and came back; that reboot is verified. SSH returned in about 55 seconds. Keenetic was not rebooted. VPS was not rebooted. Do not send a second odarkmo reboot unless the owner asks. Service check is in `cascade-panel/CONTEXT.md`.

Published Latest is **v0.1.1release** (see Release 0.1.1). Do not promote a test build. Long-plan stages 1–5 and the DNS split are done in `cascade-panel/CONTEXT.md`. The older client stages 1–9 through .25 are a different numbering and stay done.

### v0.0.4betatest.26

Test channel only. Single GUI mutex `Local\DarkM.CascadeClient.GUI`. A second launch shows the existing window. Helper, apply, stop, and selftest skip the mutex. `--after-update` waits 10s. TUN name is exactly `D.Mayar's NET` (ASCII apostrophe). The legacy name `cascade` is still dropped. Reconnect uses `want_connected`, backoff 2, 5, 10, 20, 30, then 60 with ±12s jitter, no modal, detail «Переподключение через N с…». Wake is a tray flag only, then a 30s grace.

### v0.0.4betatest.27

A short probe blip does not remove the adapter. `path_down` only after a 30s miss streak. Two consecutive `health_api_lost` results are required before that stop. `health_engine_dead` and `health_adapter_gone` still stop immediately. PC full-internet drops of a few seconds were this teardown, not an xray restart. On 2026-12-16 the owner confirmed this installed build was tested and fine, before stage 7. Do not fill exclusions with specific Russian media sites; the owner said the felt problem was slow entry, not one site.

### v0.0.4betatest.28

Long-plan stage 7, same day. Tag `v0.0.4betatest.28`, commit `1756b83`, pushed to origin/master. Latest stays **v0.0.4beta**. Do not promote it.

Shipped: `bypass_rules` validator; settings keys `bypass_domains` and `bypass_cidrs`; sing-box user `ip_cidr` and `domain_suffix` direct rules after `lan_direct` and before the IPv6 reject; `dns.reverse_mapping` true; helper protocol 3; Tk exclusions segments Programs / Sites / IP addresses; paste on the entry; `lan_direct` moved from Other into Exclusions. Invalid entries fail closed.

Owner test the same evening: exclusions work. 2ip.ru redirects to 2ip.io, so an exclusion must name the host that actually opens. Adding 2ip.io showed the home address. The owner then removed the test exclusions. Page loads of about 10 seconds happened with and without an exclusion; those are the exit-tunnel stalls, not this feature.

## Earlier stop (2026-12-15)

The 2026-12-15 client step (Stage 2 of that day's plan) shipped as GitHub prerelease **v0.0.4betatest.25**, tag commit `60d7e8b`. It is a prerelease. Latest stays **v0.0.4beta** (2026-12-07). Do not promote a test build. Assets: signed payload, signature, installer, signed manifest. Channel test. Stages 1–9 of the older client run are done. Do not redo them. The current published stop is Release 0.1.1 (2026-12-19). The 2026-12-18 section is the R-stage state.

Proxy outbound in `build_singbox_config` has no network key; `packet_encoding` remains `xudp`. Proof: with `network` `tcp` injected only on a JSON copy, sing-box 1.14.7 stderr contains `UDP is not supported by outbound: proxy`; the real config does not. Script `test_singbox_udp_piece4.py`. No TUN. No new vless line is required for UDP. Do not build a second config per user.

sing-box stderr is redacted and rate-limited into `helper.log` (`EngineSupervisor._remember_stderr`). Unreachable reason text is exactly: RU «Сервер не отвечает. Проверьте интернет или попробуйте позже.» EN «The server is not responding. Check your internet connection or try again later.» Key `ready_unreachable`.

Owner test of .25: Discord voice and Steam voice worked. The HTTP/3 explainer page the owner opened only explains what HTTP/3 is and does not show connected or not, on both the laptop and this PC. That is the page, not a failed tunnel. Do not treat it as a bug.

Earlier the same PC failed to create the TUN adapter after Amnezia was switched off ("The system cannot find the file specified") before any handshake. That was local, after Amnezia was turned off. The .25 voice test later succeeded, so do not reopen it unless it happens again. Not a server stage 1 fault. No client code change for that failure. Phone V2Box on mobile data and home Wi-Fi worked (ya.ru and youtube). Telegram delay is pre-existing; leave it. Amnezia was turned back on. Agents still must not launch the client to check.

Superseded as the current test: **v0.0.4betatest.24**, commit `a2e4d5c` (prerelease, not draft). Assets were the signed payload, signature, installer, and signed manifest. The laptop passed .24 with no error (update, first connect, reboot). The adapter error was seen on this PC before .24.

**Older client-run stage 7** is .19 then .20 (already done; not long-plan stage 7). Owner installed .19, then updated to .20 in the app. Profiles stayed in `%LOCALAPPDATA%\CascadeClient`. A later public Latest is safe for people still on v0.0.4beta only if the version compares newer than `0.0.4beta`, is not a test suffix, the release is not a draft or prerelease, the zip is signed the same way, and the manifest channel is exactly `stable`. The first hop from v0.0.4beta does not read the manifest. A manifest channel left as `test` still installs on that first hop, then the next update fails and the install stays. `CascadeSetup.exe` still downloads GitHub `/releases/latest`. Quitting the new window within 10 seconds rolls back; closing to the tray does not. The old updater always writes into `%LOCALAPPDATA%\Programs\Cascade`.

**Older client-run stage 8** DNS is in .23 and still in .24. Port 53 is hijacked to the house gateway through the tunnel (`dns_mode` hijack). `local` is only for the outbound hostname. `strict_route` stays false, so DNS the PC sends on the physical adapter can still be Cloudflare. Do not turn `strict_route` on. The house gateway’s own resolver is the Sweden-geolocated pair (not the VPS). .21 showed that pair plus Cloudflare. .22 reverted DNS and the owner rejected the skip. .23 put the tunnel DNS back. After a later reboot the leak test showed the house resolver and Cloudflare again. That remainder is known. Do not treat it as an unfinished stage unless the owner asks.

**.24** removes a leftover adapter named `cascade` before the engine starts, so the first connect after an update or a reboot is not rejected with “file already exists”. The error dialog strips console color codes. GitHub uploads of the ~45 MB zip from this PC took about 7.5 minutes while Amnezia was up (~100 KB/s). Do not disable Amnezia. Do not kill an upload that is still transferring.

Historical note from the older client run, already superseded: that run's stage 6 was verified and its stage 7 (.19 then .20) was done. Last Stage 6 build was **v0.0.4betatest.18**. Do not treat this as the current next step.

That older run's stage 6 stays done. They have **not** reported the .18 laptop result. Last Stage 6 build: prerelease **`v0.0.4betatest.18`**, commit `d0fd6c22dec5a51be4968bccad5ae4c62f6bd835`, https://github.com/aakraykov-maker/cascade-client/releases/tag/v0.0.4betatest.18. After the program Yes modal is fully gone, elevation runs on a later Tk turn with a top-level hwnd and fMask `SEE_MASK_NOCLOSEPROCESS` only (no `NOASYNC`, no `FLAG_NO_UI`). The scheduled task is the logged-on user's S4U logon task at HighestAvailable, not session-0 SYSTEM / ServiceAccount. No 72 h limit, starts on battery, does not stop on battery, IgnoreNew, RestartOnFailure. Helper start accepts only structured fields. Per-install secret in `%ProgramData%\DarkMCascade\helper.secret`. Old constant only for quit/stop.

Laptop results before .18 (do not repeat these tests): **.14** and **.15** after reboot showed «Служба подключения не запустилась», only the program window, no Windows shield. **.16** moved approval to the Tk thread; still no shield; reboot failed. **.17** removed the skip-consent flag; program Yes, then immediately «Служба подключения не запустилась», no Windows shield; owner updated and rebooted. **.18** was published and code-checked only.

Older client run: stages **1–5** are accepted. The owner said «продолжай» after them. Not the 2026-12 long plan. **Stage 1** shipped **`v0.0.4betatest.6`** (through `7f7df3a`): rotating redacted logs 1 MB × 3 under `%LOCALAPPDATA%\CascadeClient\logs` (`gui.log`, `helper.log`); redaction covers UUIDs, `vless://` bodies, IP literals (including compressed and IPv4-mapped IPv6), and exception tracebacks; atomic settings tmp + `os.replace` + `settings.json.bak` (a corrupt file that cannot be moved aside must not overwrite a good bak); language cached in memory; settings button «Сохранить отчёт». **Stage 2** is the panel, not this repo. **Stage 3** shipped and owner-confirmed **`v0.0.4betatest.9`** (`39c49f1`): IP-literal servers get server-direct `/32` or `/128` only; hostnames get no `ip_cidr` rule, `domain_resolver` `"local"`, `auto_detect_interface` stays true; TUN keeps the existing ULA `/126` plus the existing IPv4 address; `strict_route` stays false; IPv6 reject stays after server-direct and lan-direct, method default, `no_drop` true; YouTube and Twitch were restored by limiting `route_address` to that ULA prefix so `auto_route` does not install an IPv6 default route. **.7** and **.8** did not fix video. test-ipv6.com showing IPv4 only and score 0/10 is the intended closed leak, not a bug. Phone on V2Box was never broken on this work. 0.1.1release later removed the ULA tun address and the ULA `route_address` prefix; `::/0` was not added. See Release 0.1.1. **Stage 4** shipped, then the dead Connect button after disconnect was fixed in **`v0.0.4betatest.11`**: the button shows «Отключение…»; a click during stop shows «Отключение ещё идёт.». Owner accepted. **Stage 5** shipped as **.12**, then counters stuck at 0 and Wi-Fi-off was invisible while connected. Fixed in **`v0.0.4betatest.13`**: Clash `/traffic` is a stream; uplink probe while connected (one miss is a hiccup, three misses show «Сеть пропала. Проверьте Wi‑Fi.»). Owner accepted.

Mobile first page load over the VPN stays slow on purpose. Do not “fix” it. Discord voice and Steam voice worked on prerelease .25 (see Where work stopped). Do not treat them as still broken. On Windows 11 the cascade adapter is seen via Win+R `ncpa.cpl`. The owner confirmed the adapter appears and disappears quickly. That part is fine.

An older reading of the per-user install version file on this PC was **0.0.4betatest.9**. The earlier 2026-12-15 smoke used **v0.0.4betatest.24**. The later voice test used **v0.0.4betatest.25**. Do not treat .9 as the installed client. Do not launch it to check.

Older UI stop (2026-12-08): Discord-like window, tray, update restarter, connect lock. User has not confirmed the tray look or lock hover by eye after .8/.9 of the 0.0.3 line.

Laptop profile name is **mylaptop**. It was installed once over SSH onto **0.0.3betatest.2** so later test prereleases can be taken by the client. That SSH path is closed: do not SSH, install, launch the client, or change the laptop task. The owner tests the laptop by hand. Do not copy builds over the laptop by hand unless the user asks. Next test release must stay a prerelease. Historical host was `user@192.168.1.97`, key `%USERPROFILE%\.ssh\cascade_laptop_ed25519`, hostname WIN-IMG4UO0S11T. RustDesk is only on this PC and is not a work path.

The 0.0.3betatest.9 source already had the Discord-like window, tray menu, update restarter, connect lock, and lock-hover spinner rule. User has not confirmed the tray look or lock hover by eye after that line.

0.0.2fix8 in-app Accept did not install (parent stayed alive; helper timed out). The laptop busy-file install error was leftover `Cascade.exe --engine-helper` holding `%LOCALAPPDATA%\Programs\Cascade`. Source now has helper `op=quit`, GUI `_shutdown_helper_and_tunnel` / `--stop-helper`, and setup `stop_installed_helper` before rmtree. That fix is on the laptop payload (TCP `quit` exited the helper; install files unlocked). Killing the GUI without `quit` still left a helper until `--stop-helper` / TCP quit.

A 10-step laptop load study was **stopped**. Do not treat those rows as results: every sample had `running=False`. `load*` temp peers are not on the live xray list. Keep mylaptop. Do not start another load run unless asked.

Old stop point (crash on connect, admin every launch, Not responding) was this PC on older builds. Do not treat that as the laptop result. The 0.0.2fix4 update button failed because the frozen exe imported nacl and missed `_cffi_backend`. From **0.0.2fix6** the check does not import nacl until a signature verify, and cffi is packed. fix7 includes that.

## Updater

Every VPN user, including the owner, installs with the one installer and then receives builds only through the in-app updater. Full builds are not handed out separately.

A version string that ends in the suffix `test` (example `0.0.3betatest`) is a test version. Words that only contain those letters (`latest`, `contest`) are not. Installed **0.1.1release** is stricter: a test version only when the suffix matches `(?:\d|beta|fix)test(?:\.\d+)?$` (see Session 2026-12-19). `allows_test_update` is an exact casefold match of the active profile name or vless remark: `admin`, `mylaptop`, or `LapTopRazLom`. Panel login `admin` is unrelated. Any other config skips test versions and stays on the newest version that does not end in `test`. When the owner approves, the `test` suffix is removed (`0.0.3beta`) and that version is offered to everyone.

Old clients in the field still use GitHub `/releases/latest`, which ignores prereleases. A test release must be published as a GitHub prerelease (not as latest) so those clients never select it. Do not rely on replacing the asset after publish.

On this PC an older install-version reading was **0.0.4betatest.9** (admin test channel). The earlier 2026-12-15 smoke used **v0.0.4betatest.24**. The later voice test used **v0.0.4betatest.25**. Laptop was put on **0.0.3betatest.2** once over SSH (profile mylaptop). 0.0.2fix8 Accept did not apply on the old client.

**Update apply:** the old client started the payload restarter as a non-detached child and then exited, so Windows killed apply; a leftover install-dir `Cascade.exe --engine-helper` also locked the exe (`Cascade.exe.new` left behind, version unchanged). The payload restarter now detaches, waits, terminates leftover install-dir `Cascade.exe`, copies, and relaunches with `--after-update` and no autoconnect. Git tag and release `v0.0.3betatest.5` were removed because that payload still failed the helper lock. **Do not recreate .5.**

## Decisions already made

- Windows per-user app. Not an Amnezia build. Do not start the tunnel on this PC during tests. Amnezia must stay.
- Public GitHub: https://github.com/aakraykov-maker/cascade-client
- Installer download: https://github.com/aakraykov-maker/cascade-client/releases/latest/download/CascadeSetup.exe. Public installer is still `CascadeSetup.exe` on tag `v0.1.0release`. `v0.1.1release` has no setup asset. The user required that this published installer not be replaced. Setup behavior and the 2026-12-19 first-install dialog are in Session 2026-12-19.
- All versions: https://github.com/aakraykov-maker/cascade-client/releases
- README on the repo home has both links. Public text stays short English and does not say VPN, proxy, VLESS, sing-box, tunnel, or bypass.
- Current published Latest: **0.1.1release** (tag `v0.1.1release`, stable, not a prerelease; see Release 0.1.1). Current test prerelease is `0.1.1releasefixtest.1` (test channel only; see Session 2026-12-19). Stages 1 through R4 are done. Next is R5 only. Do not promote a test build to Latest. Small updates bump only the number after `fix` or the beta label. Label in the app is `ver.` plus that version. Comparer still orders `0.0.2` < `0.0.2fix` < `0.0.2fix2` < `0.0.3`.
- Tray icon is `assets/cascade.ico` plus a state dot about 6.5 px at 16 px. Not the chevron. The menu must update while the window is hidden: connected shows «Отключить», not «Подключиться».
- EqualTabBar: four tabs share the width. At 380–400 px, icons are hidden and the font is about 10 px so the Russian labels are fully visible. Wide windows return to 14 px and icons.
- Contrast: the owner kept the specified hex. Token rule `#1A1F26` on surface and ground is a hairline and is exempt from the 3:1 UI check. Do not recolor it.
- Do not bring the header «Нет» chip back. «Обновлений нет.» stays on the Settings page only. No modal for a no-update result.
- Latest release assets on `v0.1.1release`: `Cascade-payload.zip` and `Cascade-payload.zip.sig` (no setup asset). Public `CascadeSetup.exe` remains on tag `v0.1.0release`. Older tags through `v0.0.2fix4` had their assets removed after a payload was published with a user profile. Published payloads must stay clean: no settings, no pasted link, no private key. Payloads are Ed25519-signed. Installer and updater verify the signature before unpack and reject zip-slip. Download hosts are pinned to GitHub. No GitHub token on the normal path.
- Private signing key file: `%LOCALAPPDATA%\CascadeClient\update-signing.key` (also a release-keys copy). Not in git. Drive upload was asked and not confirmed.
- Install dir default: `%LOCALAPPDATA%\Programs\Cascade`. The installer can pick another folder, writes an HKCU uninstall key so the app shows in Windows Apps, then closes. Checkbox «Открыть клиент, когда установка будет завершена» defaults on and starts the client only if it stays checked. The installer always downloads the newest signed payload from GitHub; the user only runs `CascadeSetup.exe`. Settings, kept across upgrades: `%LOCALAPPDATA%\CascadeClient`. Desktop shortcut: `DarkM cascade-client.lnk`. Start Menu shortcut points at `%LOCALAPPDATA%\Programs\Cascade\Cascade\Cascade.exe`. A leftover 0.1.0release exe at `%LOCALAPPDATA%\Programs\Cascade\Cascade.exe` cannot verify update signatures (see Session 2026-12-19).
- A black console flash on an older installer was `ModuleNotFoundError` for `_cffi_backend`, not Defender. The current installer is windowed.
- Upgrade: a newer installer removes only the older program folder, writes `cascade.version`, keeps settings, recreates shortcuts. `Cascade.exe` with no version file counts as older (the shipped 0.0.2). Same version repairs. A newer installed version is left in place with the Russian line `Уже установлена более новая версия`. If that program is running, setup asks in Russian before stopping only that process.
- Updates talk only to GitHub and must not require the cascade to be connected. Startup check remains. Settings button: `Проверить обновления` / `Check for updates`. No update: `Обновлений нет`. Check failed: `Не удалось проверить обновления`. Newer release dialog, exact: `Вам доступно обновление клиента. Хотите обновиться сейчас?` After yes, files replace when the app is closed.
- Why installed 0.0.2 often showed no update: it did check GitHub on startup, and 0.0.2fix is newer, but autoconnect opened another modal at the same time and the update dialog’s error was swallowed. That 0.0.2 binary cannot be patched in place. User was told to run the 0.0.2fix installer over it.
- English language switch exists. Russian is the default. Language is stored in the settings file.
- Public tree of `engine.py` no longer has the old hardcoded server address. Git history still has it. History was not rewritten. Do not publish that address again.
- Add server with «+» and one pasted line. Do not print the full link. Ctrl+V must use virtual key code **86** so the Russian layout works. Shift+Insert works. Right-click posts a real Tk menu «Вставить».
- Two bypasses, each with a short explanation in settings. «Напрямую, без каскада»: chosen `.exe` goes direct; everything else via the cascade. «Локальная сеть напрямую» (`lan_direct`, default off): 10/8, 172.16/12, and 192.168/16 go direct for every program, except the cascade server host and the TUN subnet. Home and settings say «VPN подключение», not «личный каскад». The line «DNS Windows менять не нужно» is gone. While idle, a lamp by the power button probes the profile server (green/red) and does not mark the app connected. Not all of these were confirmed on the laptop screen (Tk exposes no widget text).
- Autostart and autoconnect remain. Window is not always-on-top (`HWND_NOTOPMOST`).
- Window matches Discord on Windows. Tray icon stays while the process runs. Minimize iconifies to the taskbar and the tray icon stays. X withdraws to the tray only: no taskbar button, no quit, no disconnect. Tray click and double-click restore. No custom Свернуть button. Do **not** subclass the Tk HWND with `SetWindowLongPtrW`.
- Tray right-click is a Discord-like dark flat flyout (`place_tray_menu`), placed on the monitor work area so it opens above the taskbar. Items: Открыть, Подключить or Отключить, Выключить. Выключить is a normal last row, not a red button. Выключить disconnects and exits.
- Engine exited before ready: a leftover sing-box kept the cascade TUN, so the next autoconnect's engine exited immediately. The helper kills leftover sing-box for this install before starting, then drops leftover TUN.
- Connect button: lock for 10s while an attempt has not succeeded. Success clears it. After 10s a click cancels the attempt. Holding the button force-stops at 3s even during the lock: ring appears after 1s and fills over the next 2s. Release before 3s keeps the lock. While the lock is showing, hover hides the spinner (`hide_connect_spinner`) and mouse-leave shows it again.
- A partial recolor exists (obsidian background, cyan power button) but the layout is still the old one. The user rejected that as the finished design.
- Mobile mockups only, not the app: `E:\Projects\cascade-client\design\mobile-ui\` (`00` overview through `05` bypass). Not a Figma file.

## PENDING — R5 not started

Stages 1 through R4 are done. Do not redo them. Next chat starts at R5 only: delete the Tk UI, `--legacy-ui`, the automatic Tk fallback, and the dead `ask_close_choice` / `confirm_vpn_off`. Keep the PySide6 UI. One prerelease. Before starting, the before-stage message still waits for «готово». Do not bring the header «Нет» chip back.

The keep-list below already shipped in R2–R4. Do not rebuild it.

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
4. Tray icon: closing the window must not drop the connection. **Done 2026-12-08** (X withdraws to tray, no disconnect; see Decisions). User has not confirmed the flyout look by eye after .8/.9.
5. Current connection time and a short Russian error if connect fails.
6. Bytes down and up for this session.

Explicitly **not** in the plan unless they ask later: DNS switch, country choice, the panel's user list. No kill-switch on this PC, because Amnezia is also running and they would fight.
