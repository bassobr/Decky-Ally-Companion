# Roadmap

Targets: ROG Xbox Ally X (RC73XA) and ROG Ally X (RC72LA) on SteamOS. Bazzite (same InputPlumber
stack since Bazzite 44) comes along where it costs nothing.

## Done (0.2.0, verified on the RC73XA)

1. **Skeleton**: root backend with user boundary, module registry, resume detection, D-Bus via
   busctl, device probe, Quick Access panel and fullscreen view, signed updates, CI.
2. **Controller** from Ally Fix: vibration strength, Enhanced Vibration, rumble cap and trigger
   mirror (HID-BPF), gyro fix, gamepad layout fix (Steam client shim and UI patch).
3. **Power & battery** from Ally Fix: CPU boost cap, fan curve pinning; new: custom fan curves,
   charge limit through steamos-manager, battery health, MCU power saving, boot sound.
4. **Audio** from Ally DSP: setup, presets, per-game presets, headphone pause, extras.
5. **Lighting**: static colours, MCU effects, battery level display.
6. **News**: SteamOS releases per channel, ASUS BIOS and firmware, known-issues feed.
7. **Game profiles**: per-game lighting and vibration strength.

Takeover from the predecessors is tested: Ally Fix and Ally DSP were uninstalled on the test device,
their settings and data imported, their overrides and drop-ins taken over.

Lifecycle tested on the RC73XA with the signed releases: uninstall in Decky reverts every module a
minute later (0.2.1; 0.2.0 skipped the layout and the DSP unit), `install.sh` installs and
verifies the latest release, Decky's installer installs 0.2.0, the in-app update moves it to 0.2.1
without reverting anything (the old version's cleanup timer is cancelled by the new backend), and
audio setup from scratch (ASUS download, venv, 15 presets) finishes in about 30 seconds.

## Done (0.3.0, verified on the RC73XA)

8. Entry in Steam's settings menu, live values with CPU boost details, settings backup and
   restore, controller reconnect, charge to 100 % once, daily battery health history, news toasts.
9. Game profiles with performance profile, CPU boost and fan curve.
10. Microphone noise suppression and headphone EQ (AutoEQ). The EQ chain was checked on a test
    target; with real headphones it is still untested.

## Done (0.4.0, verified on the RC72LA)

11. **ROG Ally X**: interface survey (docs/architecture.md). The gyro fix uses the Ally X's own
    InputPlumber config, the gamepad layout fix covers it too (same product id). Tested there:
    `install.sh`, speaker DSP setup, microphone chain, vibration strength, all three gyro modes
    (override, InputPlumber restart, steam_dev.cfg, revert), gamepad layout (shim patched, UI
    patch, art), CPU boost, fan pinning, lighting modes, news with BIOS and MCU firmware, the
    HueSync conflict and the Steam settings entry.

12. **CPU boost on the ROG Ally X** (0.4.1): the frequency cap survives charger events there
    (measured), so only "keep boost off" is offered; the cap refresh is greyed out.
13. **Enhanced Vibration on the ROG Ally X** (0.4.3): felt on the device, so the toggle and the
    rumble cap are offered there too.
14. **Fan fix and SteamOS 3.9.2** (0.4.4): SteamOS 3.9.2 works around the ASUS firmware bug
    that left the fans at high speed after sleep. From that version on (VERSION_ID in
    os-release, SteamOS only) the curve pinning stays off and its switch is greyed out; per-game
    fan curves still work. Checked on the RC73XA under 3.8.28 (pinning unchanged); the 3.9.2
    branch is covered by tests only.
15. **SteamOS 3.9.2 beta** (0.4.5, RC73XA): LED colours through the MCU because Linux 7.2 caps
    the LED class at 255 per zone (rings turned blue after sleep), LV2 check without `lv2ls`,
    converter venv rebuilt for Python 3.14. Setup, reconversion and the fan gate checked there.

16. **Review fixes** (0.5.0): root/user boundary for reads (safefs), checked settings and
    arguments, fan floor at the factory curve from 85 °C, headphone EQ that can only attenuate,
    jack events instead of polling, concurrent resume hooks, pre-checked update zip, hash-pinned
    converter wheels, reproducible shim, Python 3.11/3.13/3.14 in CI. Unit-tested; the device
    checks are listed below.

17. **Boot on the ROG Ally X** (0.5.1, 0.5.2): modules whose hardware appears after the plugin
    started (the controller re-enumerates about 6.5 s after boot) are started on the driver's bind.
    Checked as root on both devices: controller USB device deauthorized, Decky restarted, device
    authorized again; and a re-enumeration while the plugin runs (rings and vibration set again,
    MCU packets traced with a kprobe on the RC73XA).

18. **Second review** (0.5.3): a resume or a cap re-send no longer undoes switching CPU boost or
    fan pinning off, a speaker preset conversion cut off by an unload runs again on the next start,
    a conversion in which every preset fails is an error, unused code removed. Boost after a sleep
    with boost off stayed at the base clock on both devices (the ACPI processor cooling limit, Linux
    7.2 and 6.18); switching boost on now has it recomputed. Checked on both devices: cap writes
    traced with a kprobe, the fan race on the real EC, a conversion cut off by a Decky restart and
    redone, boost back to about 5 GHz after a self-waking sleep (RC73XA 4.56, RC72LA 4.97 GHz on a
    loaded core).

19. **Frontend review** (0.5.4): a game's own vibration strength starts from the current one;
    while a game sets the lighting or vibration, the Quick Access brightness edits that game's
    profile and the pages say so; both grip sliders keep their values when set in quick
    succession; the setup button is greyed out during a reconversion. Checked on the RC73XA with a
    simulated running app over CDP: the profile toggles, the Quick Access slider (clicked), both
    pages, both grip sliders 0.1 s apart, the setup button during a reconversion.

20. **Panel after an in-app update** (0.5.5): the replaced Quick Access panel no longer offers the
    update it has just installed; it shows a hint and switches to the new panel after 3 s.
    Checked on the RC73XA: the fix installed as 0.5.3-test, then the real update to 0.5.4 from the
    Quick Access button and Decky's dialog (hint after 1.5 s, new panel after about 6 s).
    From 0.5.6 the new version replaces the panel itself, so the replaced version does not need
    the change: checked on the RC73XA from the official 0.5.4 to a 0.5.6 build installed through
    Decky's installer (new panel after about 6.5 s).

## Done (0.7.4 – 0.8.0, verified on the RC73XA)

21. **Review hardening & test harness** (0.7.4): 22 security, lifecycle, and frontend fixes, partial
    D-Bus tree resilience for transient InputPlumber source devices, and a Node built-in frontend
    test suite wired into CI and release workflows.
22. **AMD FSR 4 upgrade & Graphics page** (0.8.0): user-space `allyfsr4` worker running under
    system Python as `deck`, vendored LGPL-2.1+ `amdxc64.dll` shim, dual-SHA256 range download from
    AMD Adrenalin, hardlink rollout with SHA-256 manifest rollback, DX12 FSR 3.1+ Steam/non-Steam
    game scan, anti-cheat & Authenticode checks, session verdict, and conflict takeover from
    `FSR4 Injector`.

## Armoury Crate SE Feature Parity (0.9.0)

Verified against live interfaces on the ROG Xbox Ally X (RC73XA, SteamOS 3.9.10, Kernel 7.2.15).

- **Phase 1 – Display, Lighting & AC/DC Automation** *(implemented & device-verified)*
  - AMD Vari-Bright / Panel Power Saver (`display` module, `card*-eDP-*/amdgpu/panel_power_savings`,
    levels 0–4) with optional AC/battery split and graceful `EBUSY` detection when Gamescope holds
    DRM adaptive backlight modulation in `off` mode on Linux 7.2+.
  - VRAM & GTT live telemetry (`mem_info_vram_total/used`, `mem_info_gtt_total/used`) on Overview
    and Graphics (UMA size itself remains BIOS-only on Linux).
  - Lighting parity: sleep ring animation (`sleep_animation`), 4-zone per-quadrant RGB colours
    (MCU `5A D1 08 0C` on Linux 7.2+ and packed `multi_intensity` on older kernels), and optional
    automatic dimming / off on battery (including battery-aware Quick Access brightness slider).
  - Automatic AC/battery performance profile switching (`power` module, driven by `power_supply`
    uevents and coordinated with per-game overrides).

- **Phase 2 – Manual Operating Modes (TDP/PPT) & GPU Control** *(implemented & device-verified)*
  - Manual PPT wattage limits via `asus-armoury` (`ppt_pl1_spl`, `ppt_pl2_sppt`, `ppt_pl3_fppt`)
    with monotonic non-inverting write order, AC/battery split, independent Turbo flag (preserving
    custom PPT sliders), firmware default restore, and per-game overrides, guarded in `conflicts.py`
    against SimpleDeckyTDP, PowerControl, ORIGAMI, Handheld Daemon, Ally Center, and AllyFanControl.
  - GPU performance level & manual clock via `steamos-manager` (`GpuPerformanceLevel1`), global and
    per game.
  - Quick Access operating-mode selector (Silent / Balanced / Performance / Turbo / Custom).

- **Phase 3 – Hardware Self-Test & Unified Game Profile Hub** *(implemented & Steam-audited)*
  - SteamOS 3.9.10 overlap audit confirmed that **HDMI-CEC** (*Settings → Display → HDMI CEC*),
    **Wi-Fi Power Management** (*Settings → Developer*), and **Stick/Button Input Test & Deadzone
    Calibration** (*Settings → Controller*) are already native in Steam; intentionally not duplicated.
  - Ally-specific self-tests Steam does not cover: independent left/right/both grip vibration motor
    test (`vibration.test(side=...)`) and gentle L/R stereo speaker chime (`audio.test_speakers`) via
    PipeWire `pw-cat` as the user.
  - Unified per-game profile hub (`Profiles.tsx` + `profiles.capture_current`): edit any saved game
    without launching it, inline Dolby speaker preset editing, one-click capture of active settings,
    and direct link to FSR 4 status on Graphics.

## Open

- **Decky Loader 4 and the ES module, 64-bit Steam client** (0.6.0): `@decky/ui` 5 and
  `@decky/api` 1.2 (the versions Decky 4 ships), Steam lookups through `steamModules.ts` instead of
  the webpack registry, Steam's own charge limit instead of the plugin's slider, the gamepad layout
  fix UI-only (the 0.5.x shim found nothing in the 64-bit client). Checked on the RC73XA (SteamOS
  3.9.10, client 1797911173, Decky 4.0.0, 2026-12-23): every page, the settings entry, the Quick
  Access panel, the conflict states with Ally DSP and HueSync installed, the Steam lookups, the
  layout UI patch and controller picture in the layout view, their revert. Still open there: the
  UI-only layout fix as deployed (trackpads gone in the layout view, editor pickers), the in-app
  update to a release built from this.

- **0.5.0 on the devices**: checked on the RC73XA (SteamOS 3.9.2 beta, 2026-10-07): install through
  Decky with a local zip, all module states unchanged, jack switch found (`event13`; backend CPU
  1.67 % -> 0.09 % of a core), rebuilt shim patching the real steamclient.so, floored game fan curve
  in the EC and the factory curve back afterwards, backup restore and the cancel button during a
  running setup, hash-pinned wheels with Python 3.14.6, all pages. The RC72LA took 0.5.0 from
  GitHub in-app, the RC73XA 0.5.1 through the System page (zip verified in the backend, handed to
  Decky from `/run`). A sleep/wake cycle (RTC wake) on the RC73XA with 0.5.2: resume detected,
  modules applied again. Checked by hand (2026-10-08): the gyro on the RC72LA in Steam and every
  lighting mode on the rings. Still open: a headphone plug by hand.


## Decided against

- **Stick and trigger tuning through hid_asus_ally**: the driver's response curve code sends a
  broken packet (no command byte, both sticks get the left curve), its deadzone store accepts 0..64
  while its own defaults are 100, and Steam Input already offers deadzones, outer rings, response
  curves and trigger ranges per game. Button remapping at MCU level would also confuse InputPlumber.
- **UMA VRAM allocation resize (`apu_mem`) and Panel Overdrive**: neither is exposed by the Linux
  `asus-armoury` firmware-attributes driver on the Ally; UMA VRAM stays BIOS-only (we show live
  VRAM/GTT telemetry instead).
- **Duplicating native SteamOS controls**: VRR, refresh rate, HDR, Night Mode, battery charge limit,
  HDMI-CEC (*Settings → Display*), Wi-Fi Power Management (*Settings → Developer*), and generic
  stick/button input test & deadzone calibration (*Settings → Controller*) all exist natively in
  SteamOS 3.9 and stay in Steam's own UI. Manual SPL/SPPT/FPPT wattage limits (Phase 2) were
  revisited because Steam's TDP slider only applies in the performance profile and does not expose
  separate SPL/SPPT/FPPT or AC/battery/per-game operating modes.
