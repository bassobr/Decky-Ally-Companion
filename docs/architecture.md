# Architecture

Ally Companion is a Decky Loader plugin with a Python backend (`py_modules/allycompanion`, plus the
speaker DSP worker in `py_modules/allydsp` and the FSR 4 user-space worker in `py_modules/allyfsr4`)
and a React frontend (`src/`). It does for SteamOS what
Handheld Daemon does elsewhere, but it does not emulate a controller itself: InputPlumber does that on
SteamOS (and on Bazzite since Bazzite 44), and steamos-manager does power management. The plugin
builds on those two services and on the ASUS kernel drivers; its controller emulation only picks
InputPlumber's target device.

```
Decky Loader ── backend "Ally Companion" (root, flag "root")
                 ├─ registry     modules, other plugins (conflicts.py), lifecycle fan-out
                 ├─ modules      audio, mic, headphones, display, fsr4, emulation, vibration, gyro,
                 │               gamepad_layout, power, cpu_boost, fan, battery, lighting, profiles, news
                 ├─ resume       suspend detection (CLOCK_BOOTTIME − CLOCK_MONOTONIC)
                 ├─ uevent       netlink kobject uevents (charger, hid re-enumeration)
                 ├─ jacksense    headphone jack switch events (SW_HEADPHONE_INSERT) instead of polling
                 ├─ dbus         busctl --json: InputPlumber (system bus), steamos-manager (session bus)
                 ├─ util.run     root by default; as_user=True drops to the Decky user's session
                 ├─ userfs       file operations below the home, done by a child as the user
                 ├─ safefs       reads below the home without following links, as the user could
                 ├─ ally_hid     MCU feature reports on the controller's config interface
                 ├─ hidbpf       rumble packet filter (HID-BPF struct_ops via libbpf)
                 ├─ steam        steam-launcher.service, client process, drop-in helpers
                 ├─ migrate      one-time import of Ally Fix settings
                 ├─ cleanup      deferred uninstall (transient systemd timer)
                 └─ updater      GitHub Releases + minisign, installation through Decky
 allydsp.worker (as the user) ── setup, conversion, presets, systemd user unit of the DSP
 allyfsr4.worker (as the user) ── GPU probe, AMD DLL range download, game scan, hardlink deploy & rollback
Frontend ── Quick Access panel: status, operating mode, controller type, sound preset, brightness
         ── route /ally-companion/<page>: SidebarNavigation (Overview, Audio, Graphics, Controller,
            Lighting, Power & battery, Game profiles, News, System)
         ── layoutPatch.ts / controllerArt.ts: the gamepad layout module's work in Steam's UI
         ── appWatcher.ts: reports the running game (per-game presets and profiles)
         ── settingsEntry.tsx: an entry in Steam's own settings menu (route patch on /settings)
```

## UI rule

The Quick Access panel holds only what changes during a game and depends on the running game.
Everything that is set once lives in the fullscreen view. `SidebarNavigation` keeps the page in the
path (`/ally-companion/<id>`), so the route is registered without `exact`; deep links open a page.

## Modules

`module.Module` (adapted from Ally Fix's `Fix`): one settings section under `modules.<id>`,
`supported()`, and for toggle modules `apply()` / `revert()` / `is_applied()`. Status states:
applied, not_applied, error, stale, restart_pending, not_supported, info, blocked. Hooks:
`prepare(blocked_by)` (also while blocked), `start`, `stop`, `on_resume`, `on_app_changed`,
`uninstall`, `normalize(cfg)` (checks the module's settings section from a file or a backup), and
named `actions()` the UI calls through `module_action`. `details()` and `is_applied()` run in a
worker thread; `on_resume` and `on_app_changed` run for all modules at once, so the fan's settling
time after resume does not hold up the lighting. The frontend talks to all
modules through four calls: `get_state`, `set_module_enabled`, `set_module_options`,
`module_action`; the backend pushes `module_status`, `modules`, `audio_progress`, `fsr4_progress`,
`fsr4_session`, `update_state` and `news` events.

| Module | Source | Touches |
|---|---|---|
| audio | Ally DSP | `~/homebrew/data/Ally Companion/audio` (`settings.json` written by the backend, `setup.json` by the worker), `~/.config/systemd/user/ally-companion-dsp.service` |
| display | new | `/sys/class/drm/card*-eDP-*/amdgpu/panel_power_savings` (AMD Vari-Bright levels 0–4, optional AC/battery split; detects `EBUSY` compositor lock on Linux 7.2+) |
| fsr4 | FSR4 Injector (v1.4.0 / LGPL shim) | `~/homebrew/data/Ally Companion/fsr4/` (`amdxcffx64.dll` downloaded from AMD as the user, `manifest.json`), per-game `amdxc64.dll` + hardlinked `amdxcffx64.dll` + `fsr4injector.gpu` (SHA-256 tracked) and Steam launch options via `SteamClient.Apps` |
| mic | new | `audio/mic.conf`, `ally-companion-mic.service`: RNNoise (NoiseTorch's `nt-filter` LADSPA build that SteamOS ships) in its own PipeWire process; the cleaned source has session priority 2500, above Valve's loopback source (2010), so it becomes the default |
| headphones | new | `audio/hp.conf`, `ally-companion-hp.service`: AutoEQ ParametricEQ as built-in biquads (bounded, preamp so the summed response stays at or below 0 dB), smart filter on the headphone sink; runs only while the headphone route (wired) or the chosen sink (Bluetooth, USB) is in use |
| emulation | Handheld Daemon (idea) | InputPlumber `CompositeDevice.SetTargetDevices` of the built-in controller's device (see Controller emulation) |
| vibration | Ally Fix | MCU `5A D1 06` / `5A D1 1F`, `vibration_intensity`, HID-BPF on the gamepad interface |
| gyro | Ally Fix | `/etc/inputplumber/devices.d/50-rog_xbox_ally.yaml`, Steam's `steam_dev.cfg` (complex mode) |
| gamepad_layout | Ally Fix | Steam's UI in memory (`src/layoutPatch.ts`: button table, controller store); removes the 0.5.x shim files (`~/.local/lib/ally-companion/`, drop-in `zz-ally-companion-gamepad-layout.conf` of steam-launcher.service) |
| power | new | steamos-manager `PerformanceProfile1` (AC/battery automatic switching), `GpuPerformanceLevel1` (level & manual clock), asus-armoury `ppt_pl1_spl`/`ppt_pl2_sppt`/`ppt_pl3_fppt` (monotonic write order, Turbo toggle, global & per-game overrides) |
| cpu_boost | Ally Fix | `cpufreq/boost`, `scaling_max_freq` of every policy; when boost goes back on, the `cur_state` of every ACPI `Processor` cooling device is written again (see SteamOS 3.9.2) |
| fan | Ally Fix + new | `asus_custom_fan_curve` hwmon (`pwm*_enable`, auto points); sleep curve pinning on SteamOS < 3.9.2, global custom curves per profile on all SteamOS versions; from 85 °C on never below the factory curve of the active profile, read from the EC with `pwm_enable=3` |
| battery | new | steamos-manager `BatteryChargeLimit1` (read; written only for "charge to 100 % once", the limit itself is Steam's setting), asus-armoury `mcu_powersave`, `boot_sound` |
| lighting | new | `ally:rgb:joystick_rings` LED class (`sleep_animation`, `multi_intensity`), MCU `5A B3/B4/B5/BA` effects & `5A D1 08 0C` 4-zone RGB, battery dim/off |
| profiles | new | overrides of controller emulation, lighting, vibration, performance profile (steamos-manager), manual PPT & GPU clock (`power`), CPU boost and fan while a game runs; unified editor with inline speaker preset and one-click capture |
| news | new | Steam news API, ASUS support API, `news/known-issues.json` of this repository |

## Controller emulation

InputPlumber presents the Ally's controller as a virtual one, its target device. The device configs
of both Allys name `xbox-elite`, but steamos-manager (`src/inputplumber.rs`, `DeckService`) calls
`SetTargetDevices(["deck-uhid"])` on every InputPlumber device when it appears (at its own start and
on `InterfacesAdded`), unless the device already has exactly one `deck-uhid` target. It does not
watch later changes: a target set over D-Bus holds until the device is created again (measured on
the Xbox Ally X: 15 s and longer, also through Steam).

| Mode | Targets (InputPlumber 0.78) | Steam sees | Rear buttons | Gyro | Quick Access |
|---|---|---|---|---|---|
| deck | `deck-uhid` | ROG Xbox Ally / ROG Ally X Controller | L4/R4 or L5/R5 | yes | own button |
| xbox-elite | `xbox-elite`, mouse, keyboard | Xbox One Elite 2 Controller (045e:0b00) | Elite paddles | no | Xbox + A (profile chord below 0.79.1) |
| xbox | `xbox-series`, mouse, keyboard | Xbox Series X Controller | none | no | Xbox + A (profile chord below 0.79.1) |
| dualsense-edge | `ds5-edge`, mouse, keyboard | DualSense Edge (054c:0df2, HIDAPI) | Edge back buttons (aly2: paddles; aly1: Fn buttons) | yes | PS + A |
| steam-controller | `hori-steam`, mouse, keyboard | Wireless HORIPAD For Steam (0f0d:01ab, HIDAPI) | L4/R4 or M1/M2 | yes | own button |

The module finds the built-in controller's device by its name (`ASUS ROG ...`), so external
controllers are never touched. It writes only when the mode is not Steam Deck, or once to go back to
Steam Deck after it had switched away (`applied` in its settings; also on uninstall). It checks again
2, 5 and 10 s after resume and after a `hid` bind uevent, and every 10 s while a mode other than
Steam Deck is in force; after an InputPlumber restart the Elite target was back within 3 s. A game
profile's `controller` part overrides the mode while that game runs.

InputPlumber 0.78's Xbox targets (uinput, `xpad.rs`) end their poll loop when `UI_BEGIN_FF_UPLOAD` or `UI_BEGIN_FF_ERASE` fails
(`process_ff_upload(..)?`, `process_ff_erase(..)?`). The kernel answers EINVAL there when the
request is already gone, and SteamOS's uinput (`wait_for_completion_interruptible_timeout`) lets a
requester abandon its request as soon as it gets a signal. A game without Steam Input opens the Xbox
target directly (Proton's `winedevice.exe`, evdev); when the game ends, that process is killed,
closing the device erases its rumble effect, and the erase request is abandoned while queued.
Traced with kprobes after Mafia III: erase submitted, `-ERESTARTSYS` 3 µs later, InputPlumber's
`BEGIN_FF_ERASE` 7 ms later returns `-22`. A process that holds an uploaded effect and gets
SIGKILL reproduces it in a second. The dead target stays in `TargetDevices` but is gone from the
bus, the controller sends nothing, and `SetTargetDevices` fails ("device no longer exists", from
`target_kinds_running`). Reported as ShadowBlip/InputPlumber#859.

Recovery: a uevent for a removed virtual input device makes the module look 0.3 s later. A listed
target without a `DeviceType` (seen twice, 0.5 s apart) is replaced through the manager:
`CreateTargetDevice` takes the lowest free path number of the target's class, and
`AttachTargetDevice` stores the new target under that path in the device's list, overwriting the
dead entry when the paths match. They match because `switch` stops the old gamepad target before
it starts a new one (InputPlumber starts new targets before it stops old ones, so a one-call switch
leaves the new gamepad on the next number). On the RC73XA the Elite controller was back in Steam
0.9 s after the game exit. If the new target lands on another path or anything fails, it is stopped
and InputPlumber restarted the way the Reconnect button does (`inputplumber.restart`: restart, then
vibration and lighting sent again). Limits: 10 replacements and 3 restarts in 15 minutes; it also
checks 2, 5 and 10 s after every game start and end.

Quick Access in the Xbox modes: the Ally reports a short press of its Quick Access (Library /
Armoury Crate) button as a pulse, press and release at once. InputPlumber 0.78's Xbox target turns
the button into Steam's Guide + A chord with A at press + 160 ms and A's release at release + 160 ms,
so A lasts 0-8 ms; when both land in one 8 ms poll Steam sees only Guide and opens the main menu.
On the RC73XA that was about every second press (key log of the target's evdev node against Steam's
`MenuStore.m_eOpenSideMenu`). Fixed upstream in 0.79.1 (ShadowBlip/InputPlumber#657, #661).
DualSense Edge and Steam Controller opened Quick Access 8 of 8 times. InputPlumber emits a profile
mapping with several target events as a chord, 80 ms apart, and delays the release past it (the
same path as the default profile's Keyboard -> Guide + North). So with InputPlumber older than 0.79.1
the module loads the device's live Default profile (`GetProfileYaml`) renamed to `Ally Companion`,
with QuickAccess -> Guide + South added (`LoadProfileFromYaml`): A then lasts about 85 ms, and 10 of
10 simulated presses opened Quick Access, in Steam's interface and in a running game. In the other
modes, on revert and once InputPlumber has the fix, it loads InputPlumber's `default.yaml` again. A
profile with another name is someone else's and stays. A Ctrl+2 mapping (Steam's keyboard shortcut)
works only outside games, where Steam has the keyboard focus.

The gyro fix and the gamepad layout are made for `deck-uhid`: the gyro page says so when another target is active, and the
layout patch is reverted in Steam's memory while the effective mode is not Steam Deck.

## Headphone jack

The HDA codec exposes the jack as an input device, `HD-Audio Generic Headphone` (`event13` on the
RC73XA), with `SW_HEADPHONE_INSERT`. `jacksense` reads its switch events on the event loop; the
speaker DSP's jack watcher and the headphone EQ check PipeWire's route right after an event (a few
times over three seconds, because the route follows the jack a moment later) and otherwise once a
minute. Before 0.5.0 both polled `pw-dump` every three seconds: about 390 KB of JSON per dump,
which made the backend and its children use 1.6 % of a core all the time (38.6 s of CPU in 41
minutes, measured on the RC73XA). Without the input device both fall back to polling. A status
round shares one `pw-dump` and one `systemctl is-active` answer between modules.

## Smart filters and Valve's loopback source

WirePlumber smart filters work for the speaker DSP and the headphone EQ (sinks), but not in front
of the internal microphone: Valve's WirePlumber puts a loopback source (`alsa_loopback_device.*`,
itself a filter with its own link group) in front of it, and for a target that is a filter
WirePlumber only looks for smart filters of that link group. The microphone module therefore
publishes its output as a higher-priority source instead.

## Other plugins

Ally Companion never writes over another plugin. `conflicts.py` lists the Decky plugins that drive
the same hardware (from their sources: the predecessors, FSR4 Injector, ORIGAMI, Handheld Daemon,
Ally Center, SimpleDeckyTDP, PowerControl, HueSync and the single-purpose Ally plugins) and what
they cover: a whole module (`fan`, `power`, `fsr4`) or a part of one (`battery.charge_limit`,
`battery.mcu_powersave`, `vibration.strength`, `vibration.triggers`, `profiles.performance`). A
plugin is recognised by the name in its `plugin.json`, whatever its folder is called.

While such a plugin is installed, enabled in Decky or not, the feature stays with it: no apply, no
re-send after resume or charger events, no revert, also not when Ally Companion is uninstalled; the
page shows which plugin drives it. A module only takes back what is its own and would keep acting
next to the other plugin (`release`): the speaker DSP unit is stopped and no longer autostarted, the
gamepad layout drop-in removed (Ally Fix's is left alone), the gyro override removed if it carries
this plugin's marker (without restarting InputPlumber, which would reset the controller the other
plugin set up), the rumble filter detached. The feature comes back once the other plugin is
uninstalled; disabling it is not enough, because its own drop-ins and overrides stay in place and it
can be enabled again at any time.

The registry checks `~/homebrew/plugins` at the start, every 2 s (one `scandir`; `plugin.json`
files are read only when the folder or a plugin folder changed) and whenever a module asks before a
background write (`Module.blocked_by`), so a plugin installed while Ally Companion runs is noticed
before the next fan watchdog round, charger event or game start writes anything.

## Predecessors

Ally Fix and Ally DSP are handled like any other plugin above while installed. Once Ally Fix is gone, `migrate.py` imports its
settings into module sections that still have their defaults; the gyro module takes over overrides
marked `managed-by: ally-fix`, the layout module removes Ally Fix's drop-in and shim copy. The audio
module takes Ally DSP's settings, tuning XML and converter venv already while Ally DSP is installed
(`prepare`), because Ally DSP deletes its data a minute after it is uninstalled; setup then only
converts the presets again. Decky v3.2.9/3.2.10-pre1 often skip the uninstall hook of plugins
without the socket workaround (Ally Fix), so their changes are still in place when the takeover runs.

## Steam's UI code (Decky Loader 4)

The stable Steam client of December 2026 (1797911173) builds its UI with Vite as ES modules
(`library.js` loaded as `type="module"`, chunks `chunk~<hash>.js`); `window.webpackChunksteamui`
is gone. Decky Loader 4.0 supports only this client: it imports Steam's modules and resolves their
module-level scopes through its backend (CDP), and `@decky/ui` 5, which Decky provides at runtime
as `window.DFL`, searches exports (`findModuleDetailsByExport`) and module-level variables
(`findScopeDetailsByVar`). Export and variable names are minified and change with every build.

`steamModules.ts` looks values up by shape, exports first, then variables:

| What | Where in 1797911173 | Found by |
|---|---|---|
| button metadata table (`LeftGrip`, `RightGrip`, `*_Upper`) | module-level variable of the main chunk | `{0: {id: "None"}}` and all four grip ids |
| controller store | module-level instance of the store class | `m_unboundControllerList`, `m_controllerList`, `GetControllers` |
| handheld outline (`LegionGoS`) | key of Steam's icon set, exported under a minified name | an object with `LegionGoS` and `ABXYButton` components |

What the layout patch relies on is unchanged in that build: the capability bits (GRIPS 10, TRACKPAD
12, UPPERGRIPS 22, CAPJOYSTICK 24), the visibility test (`caps_filter`, plus `controller_filter` and
`controller_exclude`, which only name Joy-Cons for these entries), the source test (`source_filter`,
-1 hides everywhere), the layout editor's list of bound inputs (shown whatever the filters say,
except entries marked `dupe`) and the rear-button section gated on the LeftGrip entry (55). New is
`subheader_caps_filter` on LeftGrip: with GRIPS and UPPERGRIPS both present the grips header comes
from LeftGrip_Upper, so the patch drops that filter when it hides the upper pair and keeps the lower.

Which rear buttons the Ally's two reach is InputPlumber's choice (its capability map), per model and
version:

| Device | Map | Rear buttons go to | In Steam |
|---|---|---|---|
| ROG Xbox Ally X, InputPlumber 0.78 (SteamOS 3.9.10) | `aly2` | `LeftPaddle2`/`RightPaddle2` | L5/R5 (`LeftGrip`/`RightGrip`) |
| ROG Xbox Ally X, InputPlumber 0.79+ | `aly2` | `LeftPaddle1`/`RightPaddle1`; Armoury Crate long press on `LeftPaddle2` | L4/R4, L5 |
| ROG Ally X | `aly1` | `LeftPaddle1`/`RightPaddle1` | L4/R4 (`*_Upper`) |

The layout module reads the map InputPlumber uses for the device (the gyro override in
`/etc/inputplumber/devices.d` or the stock device config, its `capability_map_id`, the map with that
`id` in `/etc/inputplumber/capability_maps.d` or `/usr/share/inputplumber/capability_maps`) and
reports Steam's entries it reaches (`details.rear.used`); the patch hides each other one with
`source_filter = -1` and `dupe = true` and leaves the GRIPS and UPPERGRIPS bits alone. Up to 0.6.1
it always kept L4/R4 and cleared GRIPS, which hid the Xbox Ally X's rear buttons on SteamOS 3.9.

That client is also 64-bit (`steamrt64/steam`, `steamrt64/steamclient.so`; the 32-bit
`ubuntu12_32/steamclient.so` is still on disk but not loaded). There the Ally's capability mask
0x160bfff is an immediate in code (`mov eax, imm32`, three sites), not the 16-byte read-only constant
the 0.5.x shim patched through LD_PRELOAD, so the shim found nothing. The layout fix is now UI-only:
it clears TRACKPAD and CAPJOYSTICK on the controller objects, which hides the trackpad sections and
pickers the same way (checked on the RC73XA: the layout summary lists no trackpads with the two bits
cleared), takes effect without a Steam restart and removes the shim's files left by 0.5.x.

Decky 4 keeps `utilities/install_plugin`, `DeckyPluginLoader.deckyState` (`publicState`,
`setActivePlugin`) and `routerHook.addPatch`; Steam still sets `SteamUIStore`, `appStore` and
`g_PopupManager` as globals, and the settings pages still have `/settings/...` routes.

## Root and user

The backend runs as root because the modules write sysfs, `/etc/inputplumber`, HID feature reports
and load BPF programs. Everything that belongs to the user session goes through
`util.run(..., as_user=True)`: the child gets the uid/gid of the home directory's owner, the user's
supplementary groups and `XDG_RUNTIME_DIR` / `DBUS_SESSION_BUS_ADDRESS` of that session. Root
children never inherit the backend environment (Decky's PyInstaller runtime sets `LD_LIBRARY_PATH`
to its own libraries). Files root writes below the home directory are handed to the user.

Reads below the home go through `safefs`: every path component below the home is opened without
following symlinks, and only regular files the user may read are read in-process; anything else
(a link, a FIFO, a file only root may read) goes to the user's child process, which reads it with
the user's permissions or fails. The one file root writes below the home is its own
`settings.json`, through a directory opened the same way.

The speaker DSP is the exception to "root writes": everything it writes (download, venv,
conversion, presets, unit, `audio/setup.json`) runs in `allydsp.worker` with the system Python as
the user, which keeps the ownership Ally DSP had. The backend reads its state, starts and stops the
unit through `systemctl --user` (headphones) and writes `audio/settings.json` through `userfs`.
Each of the two audio settings files has one writer, so the two processes cannot overwrite each
other's changes.

steamos-manager runs twice: a root daemon on the system bus and a user daemon on the session bus.
The public API (what `steamosctl` uses) is the session one.

## Decky Python

Decky runs backends in its bundled Python 3.11 (PyInstaller). It lacks `xml.etree`, which the
pure-Python D-Bus libraries need, hence `busctl`. `glob`, `ctypes`, `fcntl`, `zipfile` work
(verified on the device). It also lacks `cmath` (0.5.0 first failed to start on it). Check new stdlib
imports on the device before relying on them; `tests/test_hardening.py` lists the modules known to
be there and fails on any other import in the backend. The DSP
worker, the `userfs` helper and the uninstall cleanup run in SteamOS' system Python (3.13 on 3.8,
3.14 on 3.9); CI runs the tests on 3.11, 3.13 and 3.14.

## Interfaces found on the ROG Xbox Ally X

RC73XA, BIOS 317, SteamOS 3.8.28 (20260922.1), kernel 6.18.50-valve2, InputPlumber 0.78.0,
steamos-manager 26.4.1, Decky v3.2.10-pre1 (2026-10-04). The ROG Ally X differs only where the
next section says.

| Area | Interface | Notes |
|---|---|---|
| steamos-manager (session bus) | `CpuBoost1`, `BatteryChargeLimit1`, `FanControl1`, `PerformanceProfile1` (low-power, balanced, performance), `GpuPerformanceLevel1`, `CpuScaling1`, `CpuScheduler1`, `Manager2.DeviceModel` = (`rog_xbox_ally_x`, `RC73XA`) | TDP only in the performance profile (`rog-ally-series.toml`); charge limit through `acpi_sb` |
| InputPlumber (system bus) | `org.shadowblip.InputManager`, `CompositeDevice0` (`LoadProfileFromYaml`, `SetTargetDevices`, `TargetDevices`, ...) | manages the LED ring as source device `ally_rgb_joystick_rings` |
| hid_asus_ally (config interface `0003:0B05:1B4C.*`) | `btn_*/{remap,macro_remap,turbo}`, `axis_xy_*/{deadzone,anti_deadzone,curve_*}`, `axis_z_*/deadzone`, `gamepad_mode`, `vibration_intensity`, `mcu_version`, `apply_all`, `reset_btn_mapping` | `mcu_version` reads 0; deadzone store accepts 0..64; response curve apply is broken in the driver |
| LED | `/sys/class/leds/ally:rgb:joystick_rings/`: `brightness` (0–255), `multi_index` = 4 × rgb, `multi_intensity` (packed 0xRRGGBB), `sleep_animation` | the driver restores colours after resume |
| asus-armoury | `ppt_pl1_spl` (7–35), `ppt_pl2_sppt`, `ppt_pl3_fppt`, `mcu_powersave`, `charge_mode`, `boot_sound`, `pending_reboot` | `charge_mode` reads 10 although `possible_values` is 0;1;2 |
| DRM (`amdgpu`) | `card*-eDP-*/amdgpu/panel_power_savings`, `card*/device/mem_info_{vram,gtt}_{total,used}` | Vari-Bright (returns `EBUSY` when Gamescope holds ABM `off`), live VRAM/GTT telemetry |
| Fans | hwmon `asus_custom_fan_curve`: `pwm{1,2}_auto_point{1..8}_{pwm,temp}`, `pwm*_enable` | the profile comes from `throttle_thermal_policy` |
| Platform | `/sys/firmware/acpi/platform_profile` | Steam switches it |
| SteamOS channel | `steamos-select-branch -c` (`rel`, `beta`, `preview`, `bc`, `pc`, `main`) | |

## Differences on the ROG Ally X

RC72LA, BIOS 312, same SteamOS, kernel, InputPlumber and steamos-manager, Decky v3.2.9
(2026-10-05). Everything in the table above is there as well, except:

| Area | ROG Ally X |
|---|---|
| steamos-manager | `Manager2.DeviceModel` = (`rog_ally_x`, `RC72LA`) |
| InputPlumber | config `50-rog_ally_x.yaml`: same IMU mount matrix as the Xbox Ally, capability map `aly1`; the `deck-uhid` target has the same product id 0x12FD ("ROG Ally X Controller"), so Steam tilts the gyro and builds the capability mask the same way; the gyro fix's deck mode gives 0x12F0 |
| Audio | Realtek ALC294, subsystem 0x10431eb3 (in the DSP device registry) |
| CPU | Z1 Extreme, amd-pstate active; boost off caps at 3301 MHz (on: 5135 MHz). With boost off and four loaded cores, unplugging and replugging the charger left the cap, CPPC max_perf (126) and the core clocks unchanged, so the cap refresh of the CPU boost module is not needed and not offered |
| Boot | about 6.5 s after boot the controller re-enumerates: the driver removes the LED rings and the gamepad attributes and creates them again (`0003:0B05:1B4C.0003` -> `.000B`). Decky may start the backend in that gap; the registry starts every module that was not supported at the start once a `hid` bind uevent (or a check after 10, 30, 60 s) finds its hardware, and the lighting module sets the rings again after the bind of the rings' own device. The bind is the cue because `hid_asus_ally` creates the rings early in its probe and the MCU interface about 1.6 s later, at its end (`hid-asus` binds the keyboard interfaces before that) |
| Controller | no impulse triggers. Enhanced Vibration (`5A D1 1F`) works: the difference is noticeable by hand (the MCU echoes unknown commands too, so its echo proves nothing). The rumble filter attaches to the gamepad interface (`0003:0B05:1B4C.0006`) the same way |

## SteamOS 3.9.2 (beta)

RC73XA on 3.9.2 beta (build 20260925.101, 2026-10-06): kernel 7.2.7-valve1, Python 3.14.6,
lilv 0.28, InputPlumber 0.78.0, steamos-manager 26.4.1. What changed for the plugin:

| Area | 3.9.2 | Handling |
|---|---|---|
| LED class | `multi_max_intensity` (read-only, 255 per zone) caps `multi_intensity`, so the driver's packed 0xRRGGBB values lose everything but blue; the driver restores that after resume | static colours go to the MCU like the effects, brightness folded into the colour; the driver's copy is set to `0 0 0 0` |
| lilv | no tools (`lv2ls` is gone) | the LV2 check reads the bundles' `manifest.ttl` directly |
| Python | 3.14 | the converter venv no longer matches and is rebuilt by the setup on plugin start (pinned numpy 2.5.3 and scipy 1.18.1 install) |
| Fans | SteamOS works around the firmware bug after sleep | curve pinning off (`pwm*_enable` stays 2) |
| CPU boost | the ACPI `Processor` cooling devices (one per core) hold their frequency limit as a share of `cpuinfo_max_freq` taken when their state was last set, and boost does not update it. Every resume sets them (16× state 0, traced with a kprobe on `processor_set_cur_state`), so after a sleep with boost off, `boost=1` stays at 2.0 GHz (a loaded core ran at 1.99 GHz; 5.01 GHz once the limit was recomputed) | turning boost on writes each `Processor` device's `cur_state` again, which recomputes the limit; the throttling level stays the same |
| Package rename steamos → holo | `steamos-select-branch` and `holo-select-branch` both exist; steamos-manager keeps its D-Bus names | nothing to do yet |

## Files on the device

| Path | Content |
|---|---|
| `~/homebrew/plugins/Ally Companion/` | plugin code, `bin/` (BPF object, LV2 bundle, `amdxc64.dll` shim), `defaults/` (converter, unit template), `licenses/` |
| `~/homebrew/settings/Ally Companion/settings.json` | `update`, `migrated` and one section per module under `modules` |
| `~/homebrew/data/Ally Companion/audio/` | DSP settings, tuning XML, venv, presets, active preset (user-owned) |
| `~/homebrew/data/Ally Companion/fsr4/` | AMD `amdxcffx64.dll`, `manifest.json` (user-owned) |
| `~/homebrew/logs/Ally Companion/` | backend log, `diagnostics.txt` |

## Updates and uninstall

`updater.check` reads `releases/latest` (cached six hours, retried after 30 minutes on failure; a
repository without releases is not an error), `verify_release` checks `SHA256SUMS.minisig` against
the pinned `minisign.pub`, `download_verified` downloads the zip into `/run/ally-companion-update`
(root, 0700) and checks it against the signed hash, and the frontend hands that `file://` path and
the hash to Decky's `utilities/install_plugin`. Decky uninstalls the old version before it checks
a zip; checked beforehand, a bad download never removes the plugin.

Decky calls `_uninstall` also while it replaces the plugin during an update. So `_uninstall` copies
all three Python packages (`allycompanion`, `allydsp`, `allyfsr4`) to `/run/ally-companion-cleanup`
(root, 0700) and starts the transient timer `ally-companion-cleanup` (60 s); `cli cleanup` then
reverts every module, but only if `plugin.json` is still gone, and deletes the data directory. A
starting backend stops the timer.
