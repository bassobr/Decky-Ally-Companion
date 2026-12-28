"""Game profiles: per-game controller emulation, lighting, vibration strength, performance profile, CPU
boost and fan curve.

Each entry holds optional parts. When the game starts, the parts go to the matching modules as
overrides (emulation, lighting, vibration, cpu_boost, fan); when it ends, the overrides are cleared. The
performance profile is set through steamos-manager: Steam keeps a single global platform profile,
so the one active at game start is restored when the game ends. Per-game speaker presets stay
with the audio module (its perApp list), which the UI shows next to these. Every part is checked
like the module's own setting when it is stored, whether it comes from the UI or a file.

A part whose target another plugin drives (conflicts.py) is neither stored nor pushed; for the
performance profile that is PERFORMANCE, and a game's profile then ends without restoring the one
from its start (the other plugin sets the profile it wants).
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional

from .. import conflicts, dbus
from ..constants import STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH
from ..log import logger
from ..module import Module
from .emulation import MODES as EMULATION_MODES
from .fan import sanitize as sanitize_curve
from .lighting import clean_values as clean_light
from .power import PROFILE_SETTLE_S, clean_gpu, clean_ppt, ppt_bounds
from .vibration import clamp

# part name -> module that takes it as an override
OVERRIDES = {"controller": "emulation", "lighting": "lighting", "vibration": "vibration", "cpuBoost": "cpu_boost",
             "fan": "fan"}
PARTS = (*OVERRIDES, "performance", "ppt", "gpu")
PERFORMANCE = "performance"  # the part another plugin may drive (conflicts.py)
# part -> (module, part of it) another plugin may drive instead
TARGETS = {"controller": ("emulation", None), "lighting": ("lighting", None), "vibration": ("vibration", "strength"),
           "cpuBoost": ("cpu_boost", None),
           "fan": ("fan", None), "performance": ("profiles", PERFORMANCE),
           "ppt": ("power", None), "gpu": ("power", None)}
PERF_IFACE = f"{STEAMOS_MANAGER_BUS}.PerformanceProfile1"
APP_ID = re.compile(r"^\d{1,20}$")
PERF_PROFILE = re.compile(r"^[a-z0-9_-]{1,32}$")


def clean_part(part: str, values: Any) -> Optional[Dict[str, Any]]:
    """One part of a game profile, checked like the module's own setting; None: not usable."""
    if not isinstance(values, dict):
        return None
    if part == "lighting":
        return clean_light(values) or None
    if part == "vibration":
        left = clamp(values.get("left", 50))
        return {"left": left, "right": clamp(values.get("right", left))}
    if part == "controller":
        mode = values.get("mode")
        return {"mode": mode} if mode in EMULATION_MODES else None
    if part == "cpuBoost":
        return {"boost": values["boost"]} if isinstance(values.get("boost"), bool) else None
    if part == "fan":
        try:
            return {"curve": sanitize_curve(values.get("curve"))}
        except (TypeError, ValueError):
            return None
    if part == "performance":
        p = values.get("profile")
        return {"profile": p} if isinstance(p, str) and PERF_PROFILE.match(p) else None
    if part == "ppt":
        return clean_ppt(values, ppt_bounds())
    if part == "gpu":
        return clean_gpu(values)
    return None


def clean_apps(apps: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for app_id, entry in (apps.items() if isinstance(apps, dict) else []):
        if not isinstance(app_id, str) or not APP_ID.match(app_id) or not isinstance(entry, dict):
            continue
        clean = {p: v for p in PARTS if (v := clean_part(p, entry.get(p))) is not None}
        if clean:
            if isinstance(entry.get("name"), str):
                clean["name"] = entry["name"][:80]
            out[app_id] = clean
    return out


def get_perf_profile() -> Optional[str]:
    v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE, "PerformanceProfile", user_bus=True)
    return str(v) if v else None


def set_perf_profile(profile: str) -> None:
    dbus.set_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE, "PerformanceProfile", "s", profile, True)


class Profiles(Module):
    id = "profiles"
    title = "Game profiles"
    defaults = {"apps": {}, "perfBaseline": None}

    def __init__(self) -> None:
        super().__init__()
        self.running_app: Optional[str] = None
        self._perf_profiles: Optional[list] = None

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["apps"] = clean_apps(cfg.get("apps"))
        b = cfg.get("perfBaseline")
        cfg["perfBaseline"] = b if isinstance(b, str) and PERF_PROFILE.match(b) else None

    def actions(self):
        return {"set_app": self.set_app, "remove_app": self.remove_app, "capture_current": self.capture_current}

    def apps(self) -> Dict[str, Any]:
        a = self.cfg.get("apps")
        return dict(a) if isinstance(a, dict) else {}

    def details(self) -> Dict[str, Any]:
        if not self._perf_profiles:  # steamos-manager may not be up yet: ask again next time
            v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE,
                                      "AvailablePerformanceProfiles", user_bus=True)
            self._perf_profiles = [str(x) for x in v] if isinstance(v, list) else []
        return {"apps": self.apps(), "runningApp": self.running_app, "performanceProfiles": self._perf_profiles,
                "performanceProfile": get_perf_profile()}

    def part_blocked_by(self, part: str) -> Optional[str]:
        """The plugin that drives what a part of a game profile would change."""
        if not self.ctx:
            return None
        self.ctx.check_conflicts()
        mid, feature = TARGETS[part]
        return conflicts.blocked_by(self.ctx.blocked, mid, feature)

    async def start(self) -> None:
        if self.running_app:
            await self._push(self.apps().get(self.running_app))
        elif self.cfg.get("perfBaseline"):
            # a game's profile may still be active from before a restart of the plugin
            await self._performance(None)

    async def on_conflicts_changed(self) -> None:
        await self._push(self.apps().get(self.running_app) if self.running_app else None)

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        self.running_app = app_id
        await self._push(self.apps().get(app_id) if app_id else None)

    async def _push(self, entry: Optional[Dict[str, Any]]) -> None:
        async with self._lock:
            mods = self.ctx.modules if self.ctx else {}
            perf_changed = False
            try:
                perf_changed = await self._performance((entry or {}).get("performance"))
            except Exception:  # noqa: BLE001
                logger.exception("[profiles] performance profile failed")
            if perf_changed:
                # Let steamos-manager / asus-wmi settle before applying PPT and fan overrides
                await asyncio.sleep(PROFILE_SETTLE_S)
            power_mod = mods.get("power")
            if power_mod is not None and power_mod.supported()[0]:
                try:
                    power_ov: Dict[str, Any] = {}
                    if entry and not self.part_blocked_by("ppt") and entry.get("ppt"):
                        power_ov["ppt"] = entry["ppt"]
                    if entry and not self.part_blocked_by("gpu") and entry.get("gpu"):
                        power_ov["gpu"] = entry["gpu"]
                    await power_mod.set_override(power_ov if power_ov else None)  # type: ignore[attr-defined]
                    if perf_changed and not power_ov and not power_mod.blocked_by():
                        # When a game with a performance profile ends, re-apply global PPT/Turbo if active
                        if not (entry and entry.get("performance")):
                            await power_mod.reapply_if_enabled(force=True)
                    await power_mod.notify()
                except Exception:  # noqa: BLE001
                    logger.exception("[profiles] power override failed")
            for part, mid in OVERRIDES.items():
                m = mods.get(mid)
                if m is None or not m.supported()[0]:
                    continue
                # a part another plugin drives is cleared, so nothing stale comes back when it is gone;
                # the module writes nothing while that plugin is there
                values = None if self.part_blocked_by(part) else (entry or {}).get(part)
                try:
                    await m.set_override(values if values else None)  # type: ignore[attr-defined]
                    await m.notify()  # the pages show the values in force; a profile edit changes them too
                except Exception:  # noqa: BLE001
                    logger.exception("[profiles] %s override failed", part)

    async def _performance(self, values: Optional[Dict[str, Any]]) -> bool:
        """Set the game's platform profile, remembering the one to go back to; True if profile changed."""
        wanted = (values or {}).get("profile")
        baseline = self.cfg.get("perfBaseline")
        by = self.part_blocked_by(PERFORMANCE)
        if by:
            if baseline:
                self.update_cfg({"perfBaseline": None})
                logger.info("[profiles] %s drives the performance profile: not restoring %s", by, baseline)
            return False
        if wanted:
            current = await asyncio.to_thread(get_perf_profile)
            if baseline is None:
                self.update_cfg({"perfBaseline": current})
            if current != wanted:
                await asyncio.to_thread(set_perf_profile, wanted)
                logger.info("[profiles] performance profile %s", wanted)
                return True
            return False
        elif baseline:
            target = baseline
            power_mod = self.ctx.modules.get("power") if self.ctx else None
            if power_mod is not None and not power_mod.blocked_by():
                desired = await asyncio.to_thread(power_mod.desired_profile)  # type: ignore[attr-defined]
                if desired:
                    target = desired
            current = await asyncio.to_thread(get_perf_profile)
            changed = current != target
            if changed:
                await asyncio.to_thread(set_perf_profile, target)
            self.update_cfg({"perfBaseline": None})
            logger.info("[profiles] performance profile back to %s", target)
            return changed
        return False

    async def set_app(self, appId: str, part: str, values: Optional[Dict[str, Any]] = None, name: str = "") -> None:  # noqa: N803
        """Set (values) or clear (None) one part of a game's profile."""
        app_id = str(appId)
        if not APP_ID.match(app_id):
            raise ValueError(f"unexpected app id {appId!r}")
        if part not in PARTS:
            raise ValueError(f"unknown part {part!r}")
        apps = self.apps()
        entry = dict(apps.get(app_id) or {})
        if name:
            entry["name"] = str(name)[:80]
        if values:
            by = self.part_blocked_by(part)
            if by:
                raise RuntimeError(f"{by} is installed and drives this; uninstall it in Decky first")
            if part == "gpu" and self.ctx and "power" in self.ctx.modules:
                lo, hi = getattr(self.ctx.modules["power"], "_gpu_bounds", (600, 2900))
                clean = clean_gpu(values, lo, hi)
            else:
                clean = clean_part(part, values)
            if clean is None:
                raise ValueError(f"invalid {part} settings")
            entry[part] = clean
        else:
            entry.pop(part, None)
        if any(p in entry for p in PARTS):
            apps[app_id] = entry
        else:
            apps.pop(app_id, None)
        self.update_cfg({"apps": apps})
        if app_id == self.running_app:
            await self._push(apps.get(app_id))

    async def remove_app(self, appId: str) -> None:  # noqa: N803
        apps = self.apps()
        apps.pop(str(appId), None)
        self.update_cfg({"apps": apps})
        if str(appId) == self.running_app:
            await self._push(None)

    async def capture_current(self, appId: str, name: str = "") -> Dict[str, Any]:  # noqa: N803
        """Snapshot the currently active global settings into a game's profile (Armoury Crate-style)."""
        app_id = str(appId)
        if not APP_ID.match(app_id):
            raise ValueError(f"unexpected app id {appId!r}")
        mods = self.ctx.modules if self.ctx else {}
        apps = self.apps()
        entry = dict(apps.get(app_id) or {})
        if name:
            entry["name"] = str(name)[:80]

        def _put(part: str, val: Any) -> None:
            if self.part_blocked_by(part):
                return
            cleaned = clean_part(part, val)
            if cleaned is not None:
                entry[part] = cleaned

        emu = mods.get("emulation")
        if emu is not None and emu.supported()[0]:
            _put("controller", {"mode": emu.cfg.get("mode")})

        light = mods.get("lighting")
        if light is not None and light.supported()[0] and light.enabled:
            mode = light.cfg.get("mode", "static")
            if mode != "battery":
                _put("lighting", {k: light.cfg.get(k) for k in ("mode", "color", "color2", "perZone", "zones", "brightness", "speed")})

        vib = mods.get("vibration")
        if vib is not None and vib.supported()[0] and vib.enabled:
            _put("vibration", {"left": vib.cfg.get("left", 50), "right": vib.cfg.get("right", 50)})

        boost = mods.get("cpu_boost")
        if boost is not None and boost.supported()[0]:
            _put("cpuBoost", {"boost": not boost.enabled})

        cur_perf = await asyncio.to_thread(get_perf_profile)
        if cur_perf:
            _put("performance", {"profile": cur_perf})

        pw = mods.get("power")
        if pw is not None and pw.supported()[0]:
            ppt = await asyncio.to_thread(pw.desired_ppt)  # type: ignore[attr-defined]
            if ppt:
                _put("ppt", ppt)
            gpu = pw.desired_gpu()  # type: ignore[attr-defined]
            if gpu:
                _put("gpu", gpu)

        if any(p in entry for p in PARTS):
            apps[app_id] = entry
            self.update_cfg({"apps": apps})
            if app_id == self.running_app:
                await self._push(apps.get(app_id))
        return entry

    async def uninstall(self) -> None:
        if self.cfg.get("perfBaseline"):
            await self._performance(None)
