# Ally Companion

Decky Loader plugin for the **ROG Xbox Ally X** (RC73XA) and **ROG Ally X** (RC72LA) on SteamOS:
one place for the hardware features that Armoury Crate covers on Windows and Handheld Daemon on
other distributions. It builds on what SteamOS already ships (InputPlumber, steamos-manager, the
ASUS kernel drivers) instead of replacing it, and it replaces two earlier plugins:
[Ally DSP](https://github.com/bassobr/decky-ally-dsp) and [Ally Fix](https://github.com/lonsdaleite/Ally-Fix).

Tested on both devices; see [Tested devices](#tested-devices) for the few differences.

| Page | What it does |
|---|---|
| Overview | Device, system interfaces, live sensor values (CPU/GPU/VRAM/GTT/fans/battery/PPT), CPU boost state |
| Audio | Dolby speaker tuning from ASUS' own driver package as a PipeWire filter chain (profiles, voicings, per-game presets, leveler, dialog enhancer, pre-gain, pause on headphones, L/R speaker test); microphone noise suppression (RNNoise); headphone EQ with AutoEQ profiles |
| Graphics | AMD Vari-Bright / Panel Power Saver (with optional AC/battery split), live VRAM & GTT telemetry, and AMD FSR 4.1 upgrade for compatible DX12 games (FSR 3.1+) on RDNA 3.5 handhelds (ROG Xbox Ally X): verified range download of AMD's official `amdxcffx64.dll`, open-source `amdxc64.dll` shim, per-game toggles with anti-cheat warnings, launch option management, session verification and clean SHA-256 rollback |
| Controller | Controller emulation (Steam Deck, Xbox Elite, Xbox, DualSense Edge, Steam Controller; also per game), grip vibration strength with per-motor L/R self-test, Enhanced Vibration, rumble on the impulse triggers, gyro axis fix for Steam Input, Steam Input layout without trackpads and phantom rear buttons, reconnect after a hang |
| Lighting | Joystick rings: static colour, 4-zone per-quadrant RGB, breathing, colour cycle, rainbow, battery level display, sleep ring animation, and automatic dimming/off on battery |
| Power & battery | Operating modes (Silent, Balanced, Performance, Turbo, Custom) with automatic AC/battery switching, manual SPL/SPPT/FPPT wattage limits and GPU level/clock, CPU boost off (on the Xbox Ally X with the frequency cap kept after charger events), fan curve pinning against fans stuck at full speed after sleep (up to SteamOS 3.9.1; 3.9.2 fixes this itself) and custom fan curves per profile (available on all SteamOS versions; from 85 °C never below the factory curve), "charge to 100 % once" on top of Steam's own charge limit, battery health with daily history, controller power saving in sleep, boot sound |
| Game profiles | Unified per-game profile hub: edit any saved game without launching it, one-click capture of current settings, inline speaker preset, controller type, lighting (including 4-zone), vibration strength, performance profile, manual PPT & GPU limits, CPU boost, fan curve and FSR 4 status link |
| News | SteamOS releases of the installed channel with the Ally-related changes, BIOS for the board (EZ Flash download), known issues; new items as a toast |
| System | Plugin updates, settings backup and restore, diagnostics |

The Quick Access panel only holds what changes during a game: a status line, the operating mode,
controller type, sound preset for the running game, battery-aware light brightness and a Steam
restart button when a change needs one. Everything else is in the fullscreen view
(Quick Access → Ally Companion → All settings, or Steam's Settings → Ally Companion).

Coming from Ally Fix or Ally DSP: install Ally Companion, then uninstall the old plugin in Decky.
Until then the matching pages stay passive. Settings, the Dolby tuning and the converter
environment are taken over; nothing has to be set up again.

Ally Companion never writes over another plugin. While a plugin that drives the same hardware is
installed (HueSync, ORIGAMI, SimpleDeckyTDP, PowerControl, Handheld Daemon and others; see
[docs/architecture.md](docs/architecture.md#other-plugins)), the features it covers stay with it,
and the page names it. They come back once that plugin is uninstalled; disabling it is not enough.

## Tested devices

| Device | Board | APU | Tested with |
|---|---|---|---|
| ROG Xbox Ally X | RC73XA | Ryzen AI Z2 Extreme | BIOS 317, SteamOS 3.8.28 / 3.9.10, Decky Loader 4.0.0 |
| ROG Ally X | RC72LA | Ryzen Z1 Extreme | BIOS 312, SteamOS 3.8.28, Decky Loader 3.2.9 (4.0+ required since 0.6.0) |

All pages work on both. Differences:

- **AMD FSR 4 upgrade** is Xbox Ally X only (RDNA 3.5 / Radeon 890M); the Ally X (Z1 Extreme /
  RDNA 3) is detected as unsupported.
- **Rumble on the impulse triggers** is Xbox Ally X only; the Ally X has no trigger motors.
  Enhanced Vibration works on both.
- **CPU boost**: on the Xbox Ally X the firmware drops the frequency cap on every charger plug and
  the plugin re-sends it. On the Ally X the cap holds (measured), so only "keep boost off" is
  offered there.
- **Gyro fix** on the Ally X: InputPlumber presents it with the same controller id and sensor
  orientation as the Xbox Ally X, and the fix applies and reverts the same way.

Other models (the original ROG Ally, the ROG Xbox Ally) are not targeted. Open checks are listed in
[docs/roadmap.md](docs/roadmap.md).

## Install

Requires Decky Loader 4.0 or newer: the stable Steam client of December 2026 builds its UI as ES
modules, which Decky Loader 3 and the plugin's earlier versions cannot reach. In Desktop Mode, open
Konsole:

```bash
curl -sL https://github.com/bassobr/Decky-Ally-Companion/raw/main/install.sh -o /tmp/ally-companion-install.sh && sudo bash /tmp/ally-companion-install.sh
```

Updates are offered in the plugin (System page). The plugin runs as root (Decky flag `root`);
see [SECURITY.md](SECURITY.md).

## Command line

```bash
cd ~/homebrew/plugins/"Ally Companion"
sudo PYTHONPATH=py_modules python3 -m allycompanion.cli info
sudo PYTHONPATH=py_modules python3 -m allycompanion.cli diagnostics
```

## Development

```bash
git submodule update --init                # converter (speaker-tuning-to-easyeffects)
pnpm install && pnpm build                 # frontend
pnpm typecheck && pnpm test                # frontend typecheck & tests
python3 -m pytest tests -q                 # backend (CI: Python 3.11, 3.13, 3.14)
scripts/assemble-converter.sh              # copy the converter from the submodule
scripts/fetch-lsp.sh                       # bundle the LSP LV2 plugins
# Optional: rebuild bin/amdxc64.dll via shim/Containerfile (MinGW-w64)
DECK_SUDO_PASS=... scripts/dev-deploy.sh deck@<ip>   # copy to the handheld, restart Decky
```

Architecture and the interfaces found on the device: [docs/architecture.md](docs/architecture.md).
Plan and open points: [docs/roadmap.md](docs/roadmap.md).

Releases: tag `vX.Y.Z` matching `package.json`. GitHub Actions builds, tests, packages
`ally-companion-X.Y.Z.zip`, signs `SHA256SUMS` with the `MINISIGN_SEED` secret and publishes the
release.

## License

MIT. Third-party code and binaries: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
