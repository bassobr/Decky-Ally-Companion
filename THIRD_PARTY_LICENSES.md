# Third-party components

Ally Companion itself is licensed under the MIT License (see `LICENSE`). The source tree and the
release zip contain or fetch the following third-party work.

| Component | Use | License | Source |
|---|---|---|---|
| Ally Fix | Vibration, gyro, gamepad layout, CPU boost and fan modules, `uevent.py`, `steam.py`, `hidbpf.py`, `resume.py`, the module interface, `src/layoutPatch.ts`, `src/controllerArt.ts`; ported and adapted (marked in each file) | MIT, Copyright (c) 2026 lonsdaleite (text below) | https://github.com/lonsdaleite/Ally-Fix |
| Rumble packet filter (`bpf/ally_ff.bpf.c`, `bin/ally_ff.bpf.o`) | HID-BPF program loaded into the kernel | GPL-2.0-or-later (`licenses/GPL-2.0.txt`), from Ally Fix | as above |
| Ally DSP | `py_modules/allydsp` (speaker DSP runtime), updater, minisign/Ed25519 verification, `deckyfix.py`, build and release scripts | MIT, same author | https://github.com/bassobr/decky-ally-dsp |
| LSP Plugins (`bin/lv2/lsp-plugins.lv2`, five plugin descriptions) | LV2 DSP stages run by PipeWire | LGPL-3.0-or-later (`licenses/LGPL-3.0.txt` and `licenses/GPL-3.0.txt`) | https://lsp-plug.in; binary taken unmodified from the Arch Linux package `lsp-plugins-lv2` 1.2.22 as mirrored by SteamOS; source at https://github.com/lsp-plugins/lsp-plugins |
| speaker-tuning-to-easyeffects | Converts the Dolby DAX3 tuning XML into a PipeWire filter chain (runs on the device in a private venv) | MIT, Copyright (c) 2026 Antoine Cellerier | https://github.com/antoinecellerier/speaker-tuning-to-easyeffects (git submodule) |
| numpy, scipy | Dependencies of the converter, installed by pip into the private venv on the device | BSD-3-Clause | https://numpy.org, https://scipy.org |
| Decky plugin template & `@decky/api` | Build configuration, type stubs, Decky runtime bindings | BSD-3-Clause, Steam Deck Homebrew | https://github.com/SteamDeckHomebrew/decky-plugin-template |
| `react-icons` & `tslib` | Frontend icon bindings (Font Awesome CC BY 4.0) and TypeScript runtime helpers bundled in `dist/index.js` | MIT / CC BY 4.0 / 0BSD | https://github.com/react-icons/react-icons, https://github.com/microsoft/tslib |
| AutoEq | Headphone parametric EQ database fetched on demand by the user | MIT, Jaakko Pasanen | https://github.com/jaakkopasanen/AutoEq |
| FSR4 Injector (v1.4.0 concepts/recipe) | AMD Adrenalin range-download recipe, GPU family/model table, FFX DLL / anti-cheat / launch-options handling adapted for `py_modules/allyfsr4` | BSD-3-Clause, Copyright (c) 2026 Rayek | https://github.com/Rayekkk/FSR4Injector (tag `1.4.0`) |
| `amdxc64.dll` shim (`shim/`, `bin/amdxc64.dll`) | Open-source stand-in for AMD's D3D12 driver extension DLL under Proton, derived from GE-Proton's Wine `amdxc64` (Copyright 2023 Etaash Mathamsetty; FSR4Injector hooks Copyright 2026 FSR4Injector contributors) | LGPL-2.1-or-later (`licenses/LGPL-2.1.txt` / `shim/COPYING.LIB`) | https://github.com/Rayekkk/FSR4Injector (`shim/`) |

The MCU packet layout for the lighting effects (`5A B3/B4/B5/BA`) follows what Handheld Daemon
documents for the ROG Ally (https://github.com/hhd-dev/hhd); no code was copied from it.

**Not included on purpose:**
- the Dolby/ASUS speaker tuning (`DEV_*_SUBSYS_*.xml`) is proprietary. The plugin downloads ASUS'
  public driver package onto the user's own device during setup and extracts the file there; it is
  never redistributed with this project.
- AMD's `amdxcffx64.dll` (FidelityFX / FSR 4) is proprietary. After the user accepts the AMD
  Software EULA, the plugin downloads the official range from AMD's servers onto the user's device
  and extracts the verified DLL there; it is never redistributed with this project.

## Ally Fix license

```
MIT License

Copyright (c) 2026 lonsdaleite

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
