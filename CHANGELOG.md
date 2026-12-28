# Changelog

## 1.0.0 (2026-12-28)

Pre-1.0.0 full-codebase audit, hardening, global custom fan curves on SteamOS 3.9.2+, and license compliance:

- **FSR 4 (`allyfsr4` / `fsr4`)**:
  - Fixed CLI flag parsing for Steam launch options starting with `-` (e.g. `-dx12`, `-novid`) by
    passing `--launch-options=...` / `--options=...` and `--` before positional arguments.
  - Added `Fsr4.uninstall()` to clean up unmodified manifest-tracked files when the plugin is
    removed; `restore_all()` now accepts current Steam launch options per game so user edits made
    after enabling FSR 4 are preserved; `cancel_fetch` targets the active download worker directly;
    background scan and session tasks are cancelled cleanly on unload.
- **Global custom fan curves on SteamOS 3.9.2+**:
  - Decoupled custom fan curves from the SteamOS < 3.9.2 sleep-pinning workaround so custom curves
    per profile can be edited and applied on SteamOS 3.9.2+ too, while keeping sleep-pinning off.
- **Power, Game Profiles & Hardware Modules**:
  - Serialized `Profiles._push()` and ordered performance profile switching before `power` / `fan`
    overrides so `steamos-manager` never resets per-game PPT/GPU/fan settings; fixed mutual
    exclusion between manual PPT and Turbo mode and refreshed GPU clock bounds for both Ally models.
  - Removed sysfs write side effects from `Display.details()` (probed once on start; `EBUSY`
    compositor lock treated cleanly as `info`).
  - Added `Battery.uninstall()` and `on_resume()` wake to restore Steam's charge limit if removed
    or resumed during "charge to 100 % once".
  - Hardened `Audio`, `Headphones`, `Mic`, `Vibration`, `Lighting`, `CpuBoost`, `Gyro`, `Emulation`,
    `GamepadLayout`, and `News` (locked writes, thread-offloaded blocking IO, async `JackWatcher`
    shutdown, cache invalidation, `is_applied()` guards, and `inputplumber.restart()` resuming
    emulation & resetting recovery budgets on manual reconnect).
- **Core, Security, Packaging & Licensing**:
  - Escaped PipeWire SPA-JSON strings with `json.dumps()` (`chains.py`), fixed non-root GID
    resolution in `util.user_groups()`, enforced `safefs.sha256()` limits outside `$HOME`, held
    `settings._lock` around JSON serialization, hardened `updater.py` curl flags (`--proto =https`,
    `--max-filesize`), locked `restore_backup()` and `prepare_update()`, and added `conflicts` +
    `live` telemetry to `diagnostics.txt`.
  - Bundled verbatim `GPL-2.0.txt`, `GPL-3.0.txt`, `LGPL-2.1.txt`, and `LGPL-3.0.txt` license texts
    under `third_party/licenses/` and packaged them into release zips; normalized zip permissions
    (`chmod -R u=rwX,go=rX`), dropped `dist/index.js.map`, verified `src/version.ts` and converter
    submodule freshness, replaced fragile `grep`/`sed` JSON parsing in `install.sh` with Python,
    removed native `gcc` fallback in `shim/build.sh`, and added CI MinGW compile checks + release
    changelog validation.
- **Frontend UX & Stability**:
  - Fixed `audio_progress` error/cancel stuck spinner, added global error toasts in `mod.*`, guarded
    async unmounts and debounced slider cancellations across `Power`, `Profiles`, `Graphics`,
    `Controller`, `Audio`, `Lighting`, `News`, `System`, `QuickAccess`, `Fullscreen`,
    `settingsEntry`, `layoutPatch`, `controllerArt`, `steamRestart`, `appWatcher`, and `useLive`.
  - Added full 4-zone/speed/secondary-colour lighting controls to per-game profiles, Vari-Bright
    turn-off when locked, and game-override banners on CPU Boost and Fan sections.

## 0.9.0 (2026-12-28)

Armoury Crate SE feature parity (Phases 1–3), verified on the ROG Xbox Ally X (SteamOS 3.9.10):
- **Display & Graphics**: AMD Vari-Bright / Panel Power Saver (`display` module, levels 0–4,
  optional AC/battery split, Gamescope `EBUSY` lock detection) and live VRAM / GTT telemetry on
  Overview and Graphics.
- **Lighting**: sleep ring animation (`sleep_animation`), 4-zone per-quadrant RGB colours (MCU
  `5A D1 08 0C` on Linux 7.2+ and packed `multi_intensity` on older kernels), and automatic
  dimming/off on battery (with battery-aware Quick Access brightness slider).
- **Power & Operating Modes**: new `power` module with automatic AC/battery performance profile
  switching, manual SPL/SPPT/FPPT wattage limits via `asus-armoury`, Turbo toggle, GPU performance
  level & manual clock via `steamos-manager`, per-game PPT & GPU overrides, Quick Access operating
  mode selector, and conflict guards against SimpleDeckyTDP / PowerControl / ORIGAMI / HHD / Ally
  Center / AllyFanControl.
- **Hardware Self-Tests & Unified Game Profile Hub**: independent left/right/both grip vibration
  motor self-test (`vibration.test`), gentle L/R stereo speaker chime (`audio.test_speakers` via
  `pw-cat`), and unified Game Profiles page allowing editing any saved game without launching it,
  inline Dolby speaker preset selection, one-click capture of active settings, and FSR 4 status
  link.

## 0.8.0 (2026-12-28)

- Graphics — AMD FSR 4 upgrade for compatible DirectX 12 games (FSR 3.1+) on RDNA 3.5 handhelds
  (ROG Xbox Ally X / Radeon 890M):
  - New **Graphics** page and `fsr4` module with a user-space worker (`py_modules/allyfsr4`) running
    in SteamOS' system Python.
  - Detects the GPU's real family and external revision via `AMDGPU_INFO_DEV_INFO` and selects only
    the official model AMD's library supports (`INT8 Lite` on RDNA 3.5; reports unsupported on the
    Z1 Extreme / RDNA 3).
  - Downloads AMD's unmodified `amdxcffx64.dll` (FSR 4.1.2) on demand after accepting the AMD
    Software EULA via a pinned ~45 MB HTTP range request from AMD's Adrenalin 26.10.1 installer,
    verifying SHA-256 digests of both the compressed range and the decoded DLL.
  - Bundles the open-source LGPL-2.1 `amdxc64.dll` shim (`shim/`, reproducible MinGW container
    build), hardlinks `amdxcffx64.dll` per game, records SHA-256 digests in a manifest for safe
    rollback (never overwriting foreign files), manages Steam launch options live via
    `SteamClient.Apps`, warns on anti-cheat files and non-AMD-signed FidelityFX DLLs, supports
    repair/restore all, and reports session results as a toast after a game exits.
  - Coexists cleanly with `FSR4 Injector` (`conflicts.py`) and imports an already verified
    `amdxcffx64.dll` (hardlinked) and manifest on takeover.
  - Status summary shown on the **Game profiles** page while a compatible game is running.

## 0.7.4 (2026-12-28)

- Controller emulation: insert the Quick Access chord mapping inside InputPlumber's `mapping:` block
  matching its indentation, isolate profile D-Bus errors, remove the profile when another controller
  plugin takes over (`release`), and wait for absolute post-event recheck delays (2, 5 and 10 s).
- D-Bus: keep partial object paths from `busctl tree` when a transient InputPlumber source device
  disappears mid-introspection (seen after resume on SteamOS 3.9.10).
- Hardware safety and concurrency:
  - Shared MCU HID lock (`ally_hid.transaction`) so vibration and lighting packets cannot interleave
    after resume; InputPlumber restarts from the gyro fix now re-send vibration and lighting too.
  - Lock re-checks in the fan watchdog and lighting power handler, exact factory curve breakpoints
    in the 85 °C fan floor, finite-number and bool validation in fan curves and vibration strength,
    locked and fault-tolerant battery full-charge monitor, vibration rebind/uninstall cleanup, and
    `restart_pending` reporting when `steam_dev.cfg` changes.
  - Offload synchronous sysfs/ioctl/subprocess writes from the asyncio event loop across modules.
- Security, DSP and CLI: root-safe `xml_name` validation and partial-download recovery in the speaker
  DSP, proper `Cancelled` propagation in `convert_all`, URL path basename parsing, `safefs` size
  limits outside `$HOME`, unzip size limit, backup `TRANSIENT` entries for `emulation.applied` and
  `gyro.steamCfgPrev`, `SUDO_USER` resolution for CLI commands, prerelease version comparison and
  staging cleanup in the updater, tag-pinned verifier and exact checksum matching in `install.sh`,
  and an explicit `bin/` allowlist in `scripts/package.sh`.
- Frontend and tests: single live poller on Power, blocked-module guard on Headphones, debounce
  cancellation on Game profiles, stale-bundle guard in Fullscreen, accurate CPU boost override
  status in Live values, popup-hook and app-end timer cleanup on unload, `pyproject.toml` for
  `pytest`, and a frontend unit test suite run in CI.

## 0.7.3 (2026-12-27)

- Controller emulation: in the Xbox Elite and Xbox modes the Quick Access button (Library) opened
  Steam's main menu about every second press, and Quick Access only on the next one. The Ally sends a
  short press of that button as press and release at once, and InputPlumber 0.78 then holds the A of
  Steam's Xbox + A chord for 0 to 8 ms, too short for Steam (fixed in InputPlumber 0.79.1, which
  SteamOS 3.9.10 does not have yet). While InputPlumber is older than that, the plugin adds one mapping
  to InputPlumber's profile in these modes: Quick Access -> Xbox + A, which InputPlumber sends as a
  timed chord. Quick Access opened 10 of 10 times, also in a game. The other modes and a profile you
  loaded yourself stay as they are; switching away or uninstalling puts the default profile back.

## 0.7.2 (2026-12-24)

- Controller emulation: when InputPlumber's Xbox or Xbox Elite controller dies after a game, the
  plugin now puts a new one in its place within about a second, instead of restarting InputPlumber
  after up to 12 s (a detour through the Steam Deck controller, about 16 s in all). The cause, traced
  in the kernel after Mafia III: a game without Steam Input opens the Xbox controller itself through
  Proton. When the game ends, Proton's device process is killed while it still holds a rumble
  effect, and the kernel's request to erase that effect is abandoned while it waits for InputPlumber
  (SteamOS's uinput waits interruptibly). InputPlumber 0.78 then reads a request that no longer
  exists and stops the controller. The plugin notices the controller's input device going away,
  creates the same target anew on the same InputPlumber path and attaches it. To keep that path
  free, it now stops the old controller before it starts the new one when it switches the type.
  InputPlumber is still restarted if the new controller cannot take the old one's place, and the
  limits stay (10 replacements, 3 restarts in 15 minutes). DualSense Edge, Steam Controller and
  Steam Deck were never affected.

## 0.7.1 (2026-12-24)

- Controller emulation: the controller no longer stays dead after a game in the Xbox Elite or Xbox
  mode. InputPlumber 0.78's Xbox targets stop for good on a rumble error, as when a game exits while
  rumble requests are backed up; the controller then sends nothing and InputPlumber refuses every
  new controller type until it restarts (seen after Mafia III on the Xbox Ally X). The plugin now
  notices a controller target that is listed but no longer answers (checked twice, 2 s apart, also
  right after every game start and end) and restarts InputPlumber like the Reconnect button does,
  then sets the chosen type again. At most three times in 15 minutes; after that the Controller page
  says so instead of restarting again. In Steam Deck mode nothing changes.

## 0.7.0 (2026-12-24)

- Controller emulation, as Handheld Daemon offers it: the Controller page picks which controller the
  Ally presents to Steam and to games. Steam Deck (the default SteamOS sets up), Xbox Elite, Xbox,
  DualSense Edge or Steam Controller (InputPlumber's HORIPAD Steam). Xbox Elite gives Xbox button
  prompts in games that draw blanks for the Steam Deck controller; DualSense Edge and Steam
  Controller keep the gyro. A game profile can pick a type for one game, and the Quick Access panel
  sets it for the running game (or globally when none runs). The plugin switches InputPlumber's
  target device over D-Bus and sets it again when steamos-manager turns a re-created device back
  into a Steam Deck controller (resume, controller reconnect, InputPlumber restart). In Steam Deck
  mode it writes nothing. Handheld Daemon blocks the feature while installed.
- Gamepad layout: the fix pauses while another controller type is active, because it only fits the
  Steam Deck controller's layout.

## 0.6.2 (2026-12-24)

- Gamepad layout: the fix hid the wrong rear buttons on the ROG Xbox Ally X. It always kept L4/R4
  and hid L5/R5, but InputPlumber 0.78 (SteamOS 3.9) sends the Xbox Ally X's rear buttons to the
  Deck's L5/R5, so Steam showed only the two unused buttons. Which rear buttons are reached now comes
  from InputPlumber's own capability map for the device (L5/R5 on the Xbox Ally X with InputPlumber
  0.78, L4/R4 on the ROG Ally X; InputPlumber 0.79 moves the Xbox Ally X to L4/R4 and puts the
  Armoury Crate key's long press on L5), and only the others are hidden. The Controller page shows
  which rear buttons Steam keeps.

## 0.6.1 (2026-12-23)

- Speaker DSP: the converter (speaker-tuning-to-easyeffects) is updated to v2026.11.1 (f37f847),
  as in Ally DSP 0.1.11. The plugin passes the flags it needs now: `--pipewire-confd-dir` for its
  folder and `--speaker-port-hook off`, because the converter otherwise wants to install a
  WirePlumber hook for headphones and refuses the plugin's folder (the plugin handles headphones
  itself); and `--enable dialog` for the Dialog enhancer setting, because the converter now ships
  the dialog enhancer bypassed. The setting stays on by default and works as before (a dialog stage
  in the Dynamic, Movie and Voice presets; the tuning has none for Game and Music).
- The presets change slightly: 20 ms regulator attack, the tuning's left/right level difference
  kept in the FIR, loud bass held at the final limiter instead of distorting.
- Presets made by another converter count as out of date: after this update the plugin converts
  them again by itself on the first start (in the background, about 10 s), instead of keeping the
  old ones until a sound option changes or the setup runs again.
- Build: `@types/webpack` removed (unused since 0.6.0) and `cross-spawn` pinned to 7.1.x, which
  clears eight of the security alerts on build tools; rollup 5.1.0 and newer GitHub Actions.

## 0.6.0 (2026-12-23)

Decky Loader 4 and Steam's December 2026 client:
- Requires Decky Loader 4.0. The stable Steam client of December 2026 builds its UI as ES modules;
  Decky Loader 4 supports only that client, and the plugin now finds what the gamepad layout fix
  changes in Steam (the button table, the controller store, the handheld picture) through
  @decky/ui 5 instead of Steam's former webpack registry. Before, the layout fix's UI half and the
  controller picture failed on that client.
- @decky/ui 5.0.4 and @decky/api 1.2.0, the versions Decky Loader 4 ships.
- Gamepad layout: the fix works in Steam's UI alone now and takes effect at once, without a Steam
  restart. The Steam client of December 2026 is 64-bit and keeps the controller's capability mask in
  code, where the Steam client shim (an LD_PRELOAD library through a drop-in of
  steam-launcher.service) found nothing; trackpads and touch-sensitive sticks stayed in Steam's
  controller settings and the module reported an error. Trackpads, touch-sensitive sticks and the
  lower rear pair are now hidden by clearing their capability bits where Steam's UI reads them. The
  shim is gone from the plugin; its drop-in and files from 0.5.x are removed on the first start.
- Battery: the charge limit slider is gone; the limit is Steam's own setting (Settings > Power),
  which the page shows. "Charge to 100 % once" stays and puts Steam's limit back afterwards.

Other Decky plugins: Ally Companion never writes over them.
- Recognises far more plugins that drive the same hardware: ORIGAMI, Handheld Daemon,
  SimpleDeckyTDP, PowerControl, Ally Vibe Control, Ally Impulse, Ally CPU Boost Disabler,
  AllyFanControl, Ambideck, Decky Ally RGB, Ally RGB, Ally Audio, AllyDeckyCompanion, ROG Ally,
  besides Ally Fix, Ally DSP, HueSync and Ally Center (which also drives the charge limit and the
  controller power saving). They are found by the name in their plugin.json, not by folder name.
- Where another plugin drives only a part, only that part is left to it: the charge limit or the
  controller power saving (battery health and the boot sound stay), the grip vibration strength or
  the trigger rumble, a game profile's performance profile. The page says which plugin drives it.
- A plugin disabled in Decky still counts: the feature comes back once it is uninstalled.
- A plugin installed while Ally Companion runs is noticed within 2 s, and before any write from the
  background (fan watchdog, cap refresh after charger events, battery lighting, vibration after a
  re-enumeration, "charge to 100 % once"). The modules it takes over stop at once.
- What is Ally Companion's own stops acting next to the other plugin: the speaker DSP unit is
  stopped and no longer autostarted, the gamepad layout drop-in and the gyro override are removed
  (not Ally Fix's), the rumble filter is detached.
- Uninstalling Ally Companion no longer reverts what another plugin drives. Before, the cleanup
  reverted every module, and with Ally Fix installed it removed Ally Fix's layout drop-in and gyro
  override.
- Pages showed a blocked module as active after some events; every status now says so.

## 0.5.6 (2026-10-08)

- In-app updates: the new version now replaces the old Quick Access panel itself, about 3 s after
  Decky has loaded it. This works for updates from any version, also from those without the
  0.5.5 change, so the panel no longer offers the update it has just installed.

## 0.5.5 (2026-10-08)

- In-app updates: after an update, Decky keeps the old Quick Access panel on screen. It went on
  offering the update it had just installed, and pressing the button again failed with "not newer".
  The old panel now shows only "Updated: press B and reopen Ally Companion" and switches to the new
  one by itself after 3 s. This takes effect from the update after 0.5.5 on, because the panel that
  is replaced has to have it.

## 0.5.4 (2026-10-08)

- Game profiles: switching on a game's own vibration strength started at 50 % instead of the
  strength set now.
- While a game with its own lighting runs, the brightness in the Quick Access panel changes that
  game's profile. Before, it changed the default, which the game's profile overrides, so nothing
  happened. The Lighting page says that the game sets the lighting and hides its controls; the
  Controller page says that the game has its own vibration strength.
- The pages show a game profile's changes right away: lighting, vibration, CPU boost and fans
  report their state after a profile edit.
- Vibration with separate grips: setting the right grip right after the left one no longer drops
  the left value.
- Audio: "Run setup again" is greyed out while the presets are regenerated; it did nothing then.
- Unused code removed.

## 0.5.3 (2026-10-08)

- CPU boost: switching "CPU boost off" off, or a game profile with boost on, while the cap was
  being re-sent after a charger event could leave the cores capped at the boost-off maximum. The
  switch now waits for the re-send to end before it lifts the cap.
- CPU boost on the Xbox Ally X with SteamOS 3.9.2: after a sleep with boost off, switching boost
  back on (the switch, a game profile with boost on, uninstalling) left the cores at the base clock,
  2.0 instead of up to 5.1 GHz. The kernel's ACPI processor cooling limit is taken from the clock at
  the wake-up and does not follow boost; the plugin now has it recomputed when boost goes back on.
- Fans: in the first seconds after a wake-up, the resume could pin a curve again although pinning
  had just been switched off or the game with its own curve had ended.
- Speaker DSP: a preset conversion cut off by the plugin's unload (reboot, Decky restart, plugin
  update) left presets with mixed extras and the old sound in place; it now runs again on the next
  start. A conversion in which every preset failed is reported as an error instead of "Presets
  regenerated".
- Speaker DSP: if the headphone jack switch goes away, the headphone check goes back to every 3 s
  instead of once a minute.
- Unused code removed.

## 0.5.2 (2026-10-07)

- Lighting on SteamOS 3.9: when the controller came back after the plugin had started (a boot on
  the ROG Ally X, or any re-enumeration), the rings could stay at the driver's default with an
  error in the log. The driver creates the rings about 1.6 s before the interface to the
  controller's MCU, which on Linux 7.2 carries every colour; modules now wait for the driver's
  bind, which comes once both are there.
- Hardware that appears while a late start is running gets a check of its own.
- Unloading the plugin ends running speaker DSP workers; before, they could outlive it and keep
  writing presets.
- Quieter logs: no error about a pending task on every unload, and no warning for the vibration
  re-apply tries that come while the controller driver is still starting.

## 0.5.1 (2026-10-07)

- ROG Ally X: vibration strength and lighting could stay off after a boot. About 6.5 s after
  boot its controller re-enumerates (the driver removes and re-creates the LED rings and the
  gamepad attributes), and Decky can start the plugin right in that gap; the modules then counted
  as unsupported and were not started until the plugin restarted. A module whose hardware is
  missing at the start is now started as soon as it appears.
- Lighting: the rings are set again whenever the driver re-creates them.

## 0.5.0 (2026-10-07)

From a full code review.

Safety limits (they hold for the UI, game profiles, settings files, backups and any local process
calling the plugin through Decky):
- Fans: from 85 °C on, no curve goes below the factory curve of the active thermal profile; below
  that a curve may still be as quiet as wanted. The curve editor says so.
- Headphone EQ: only profiles from AutoEQ's index are fetched; filter values are bounded and the
  preamp is lowered so that a profile can attenuate but never boost (no more than 0 dB anywhere).
- Charge limit: never below steamos-manager's suggested minimum.

Security:
- The root backend no longer reads files below the home that the user could not read: links,
  FIFOs and root-only files planted there are read with the user's permissions (they could copy a
  root-only file into steam_dev.cfg through the gyro fix, or into the audio settings).
- settings.json is written into the real settings directory even if a link replaces it; the data
  directory is deleted as the user on uninstall.
- Every value from settings.json, a backup or a predecessor's settings is checked before use;
  broken values fall back to their defaults instead of stopping the plugin.
- Updates: the zip is checked against the signed hash before Decky's installer gets it (Decky
  removes the installed version before its own check).
- Downloads: ASUS packages and BIOS files without a published SHA-256 are not downloaded;
  numpy/scipy for the converter are hash-pinned wheels without an unpinned fallback.
- install.sh runs its verifier isolated from the directory it was started in.

Fixes:
- Speaker DSP: restoring a backup during setup or a conversion no longer leaves the page stuck at
  "Setting up"; the setup state has its own file, so the worker and the plugin cannot overwrite
  each other's changes.
- Speaker DSP: cancelling the setup really stops it. The conversion used to carry on in the
  background (and could run next to a new setup); now the worker and its download end at once.
- News: a check that finds no network (right after waking up, for instance) is repeated after 30
  minutes instead of six hours, a source that does not answer keeps its last items, and the check
  also runs while the device stays awake.
- Fans: switching the pinning off (or a game's curve ending) also loads the factory curve back into
  the fan curve registers.
- After sleep all modules re-apply at once: the rings no longer wait for the fan to settle.
- Lighting: changes arriving together (resume, game profile, slider) no longer mix their packets.
- A slider moved right before the Quick Access panel closes keeps its value.
- Steam is only restarted when the change that needs it succeeded.
- Removing a game's settings or sound preset asks first.
- A slow ASUS download no longer stalls the setup.

Efficiency:
- The headphone jack is followed through the codec's switch events instead of reading PipeWire's
  graph every three seconds (that alone used 1.6 % of a CPU core all the time); the headphone EQ
  likewise. A status refresh starts far fewer processes.

Maintenance:
- CI runs the backend tests on Python 3.11, 3.13 and 3.14 and rebuilds the Steam client shim in a
  pinned container to check the committed binary. The shim only touches read-only data pages.
- Typed module details in the frontend; Steam's loaded modules are searched before any factory is
  run.

## 0.4.5 (2026-10-06)

SteamOS 3.9.2 (beta):
- Lighting: Linux 7.2 caps each LED value at 255, which cut the packed ring colours down to their
  blue part; after sleep the driver painted the rings blue. Static colours now go to the controller
  directly (like the effects) whenever the kernel has that cap.
- Speaker DSP: the setup no longer needs `lv2ls`, which SteamOS 3.9 dropped; it reads the LV2
  manifests itself. With that, the setup rebuilds the converter environment for Python 3.14 on its
  own, so changing the extras works again.

## 0.4.4 (2026-10-05)

- Fans: SteamOS 3.9.2 fixes the high fan speed after sleep on ASUS devices itself. From that
  version on the plugin no longer pins the fan curve, and the switch is greyed out with a note;
  the setting is kept for older versions. A game profile's own fan curve is still pinned while
  the game runs. The curve editor on the Power page goes with the pinning.

## 0.4.3 (2026-10-05)

- Enhanced Vibration on the ROG Ally X: its controller has it too (the difference is noticeable),
  so the toggle and the rumble cap are available there. Rumble on the impulse triggers stays Xbox
  Ally X only.

## 0.4.2 (2026-10-05)

- README: tested devices with firmware and software versions, and what differs between the ROG
  Xbox Ally X and the ROG Ally X.

## 0.4.1 (2026-10-05)

- CPU boost on the ROG Ally X: the frequency cap survives charger events there (measured with
  loaded cores across unplug and replug), so the cap refresh is greyed out and no longer runs.
  Keeping boost off still works (base clock 3.3 GHz instead of up to 5.1 GHz).

## 0.4.0 (2026-10-05)

- ROG Ally X (RC72LA): the gyro fix and the gamepad layout fix are available there too. The gyro
  fix overrides the Ally X's own InputPlumber config (`50-rog_ally_x.yaml`); deck emulation keeps
  the device's name with "(Deck Emulation)" appended. Everything else was already enabled and is
  now tested on the device.

## 0.3.2 (2026-10-04)

- Power & battery: charge, battery power, fan speed, CPU temperature and thermal profile follow the
  live values (every 2 s while the page is open) instead of the state from when the plugin
  loaded. The battery power is labelled by what it is: charging power while charging, power draw
  while on battery.
- Every page of the fullscreen view fetches the plugin state when it opens.

## 0.3.1 (2026-10-04)

Security (found in a review; a process running as the Decky user could gain root):
- The uninstall cleanup code is staged in /run (root only) instead of the user-owned data
  directory it was executed from as root.
- The root backend no longer writes into the user's directories itself (Steam client shim and
  drop-in, steam_dev.cfg, backups, diagnostics, audio configs and units, BIOS download): a child
  process running as the user does, so symlinks planted there cannot redirect root's writes.
- BIOS download entries are checked before they become paths or URLs.
- Updates: signatures are checked in memory, the release is asked for afresh before installing, and
  only a newer version from this repository's releases is accepted (no downgrade through a planted
  cache entry).
- install.sh verifies with a pinned public key and a verifier from the repository, not with key and
  code from the zip it checks.
- Fan curves from the settings file are range-checked before they reach sysfs.

Fixes:
- Restoring a backup keeps a running "charge to 100 % once", the battery history and the
  performance profile to restore after a game.
- The CPU boost and fan switches respect a running game's profile.
- A charge limit set by hand (or in Steam) ends "charge to 100 % once" instead of being
  overwritten when the battery is full; the full charge is only marked once the limit is lifted.
- The list of performance profiles is asked again when steamos-manager was not up at start.

## 0.3.0 (2026-10-04)

- Steam's settings menu has an "Ally Companion" entry that opens the fullscreen view.
- Overview: live values (CPU and GPU temperature and clocks, APU power, battery, fans, power
  profile, PPT) and a CPU boost block (state, frequency cap, cores above the cap, last re-send);
  polled only while the page is open.
- Audio: microphone noise suppression (RNNoise, the cleaned microphone becomes the default source)
  and a headphone EQ with AutoEQ profiles for wired, Bluetooth or USB headphones.
- Game profiles: performance profile, CPU boost and fan curve per game, besides lighting and
  vibration.
- Battery: charge to 100 % once (the limit comes back when full) and a daily health history.
- News: new SteamOS releases, BIOS versions and known issues show up as a toast once.
- System: back up all settings to ~/Documents/Ally Companion and restore them.
- Controller: "Reconnect the controller" restarts InputPlumber and re-sends vibration and lighting.
- Fix: values like -1 (no charge limit) reach steamos-manager; busctl took them for options.

## 0.2.2 (2026-10-04)

- Fullscreen view: the D-pad moves one menu entry per press again; the separators in the side menu
  made Steam's navigation skip every other entry and show the page behind the focus.

## 0.2.1 (2026-10-04)

- Uninstall also reverts the gamepad layout and the speaker DSP unit: the cleanup no longer skips
  modules whose support check looks for plugin files that are already gone.

## 0.2.0 (2026-10-04)

- Audio: Dolby speaker tuning from Ally DSP (setup, profiles and voicings, per-game presets,
  extras, pre-gain, pause on headphones); writes run in a worker as the Decky user.
- Controller (from Ally Fix): grip vibration strength, Enhanced Vibration, rumble cap and trigger
  rumble (HID-BPF), gyro fix for Steam Input, Steam Input layout without trackpads and the
  phantom rear buttons.
- Power & battery: CPU boost off with the cap kept after charger events, fan curve pinning (from
  Ally Fix) and custom curves, charge limit through steamos-manager, battery health, controller
  power saving in sleep, boot sound.
- Lighting: static colours, breathing, colour cycle, rainbow, battery level display.
- Game profiles: per-game lighting and vibration strength.
- News: SteamOS releases of the installed channel, BIOS and firmware for the board with an EZ Flash
  download, known issues.
- Takeover from Ally Fix and Ally DSP: their pages stay passive while they are installed; settings,
  tuning, venv, overrides and drop-ins are taken over once they are gone.
- Uninstall reverts the modules from a transient timer, so updates do not revert anything.

## 0.1.0 (unreleased)

- Skeleton: root backend with a user-session boundary, module registry, resume detection, D-Bus
  access through busctl, device and interface probe, Quick Access panel and fullscreen view, signed
  updates, diagnostics, CLI.
