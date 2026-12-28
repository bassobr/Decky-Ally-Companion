"""Power modes: AC/battery operating-mode switching, manual PPT (SPL/SPPT/FPPT) wattage limits via
asus-armoury, and GPU performance level / clock control via steamos-manager.

Coordinates with the `profiles` module (per-game performance profile, PPT and GPU overrides) and
stays completely passive whenever another TDP/power plugin is installed (`conflicts.py`).
"""
from __future__ import annotations

import asyncio
import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import dbus, sysfs
from ..constants import STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH
from ..log import logger
from ..module import Module

PERF_IFACE = f"{STEAMOS_MANAGER_BUS}.PerformanceProfile1"
GPU_IFACE = f"{STEAMOS_MANAGER_BUS}.GpuPerformanceLevel1"
PLATFORM_PROFILE = "sys/firmware/acpi/platform_profile"
ARMOURY = "sys/class/firmware-attributes/asus-armoury/attributes"
PPT_ATTRS = (("spl", "ppt_pl1_spl"), ("sppt", "ppt_pl2_sppt"), ("fppt", "ppt_pl3_fppt"))
PERF_PROFILE = re.compile(r"^[a-z0-9_-]{1,32}$")
GPU_LEVELS = ("auto", "low", "high", "manual", "profile_peak")
OPERATING_MODES = ("silent", "balanced", "performance", "turbo", "custom")
PPT_FALLBACK_BOUNDS = {"spl": (7, 35, 25), "sppt": (14, 45, 30), "fppt": (19, 55, 35)}
GPU_CLOCK_FALLBACK = (600, 2900)
PROFILE_SETTLE_S = 0.25


def available_profiles() -> List[str]:
    v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE,
                              "AvailablePerformanceProfiles", user_bus=True)
    return [str(x) for x in v if isinstance(x, str) and PERF_PROFILE.match(x)] if isinstance(v, list) else []


def get_perf_profile() -> Optional[str]:
    v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE,
                              "PerformanceProfile", user_bus=True)
    return str(v) if isinstance(v, str) and v else None


def set_perf_profile(profile: str) -> None:
    if not PERF_PROFILE.match(profile):
        raise ValueError(f"invalid performance profile {profile!r}")
    dbus.set_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE,
                      "PerformanceProfile", "s", profile, True)


def ppt_bounds() -> Dict[str, Dict[str, Optional[int]]]:
    """Read min/max/default/current wattage for SPL, SPPT, FPPT from asus-armoury."""
    out: Dict[str, Dict[str, Optional[int]]] = {}
    for key, attr in PPT_ATTRS:
        base = f"{ARMOURY}/{attr}"
        if not os.path.exists(sysfs.p(f"{base}/current_value")):
            continue
        lo_fb, hi_fb, def_fb = PPT_FALLBACK_BOUNDS[key]
        lo = sysfs.read_int(sysfs.p(f"{base}/min_value"), lo_fb)
        hi = sysfs.read_int(sysfs.p(f"{base}/max_value"), hi_fb)
        default = sysfs.read_int(sysfs.p(f"{base}/default_value"), def_fb)
        cur = sysfs.read_int(sysfs.p(f"{base}/current_value"))
        if lo is not None and hi is not None and hi >= lo:
            out[key] = {"min": lo, "max": hi, "default": default, "current": cur}
    return out


def ppt_supported() -> bool:
    return all(os.path.exists(sysfs.p(f"{ARMOURY}/{attr}/current_value")) for _, attr in PPT_ATTRS)


def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return max(lo, min(hi, default))
    return max(lo, min(hi, int(round(value))))


def clean_ppt(values: Any, bounds: Optional[Dict[str, Dict[str, Optional[int]]]] = None) -> Optional[Dict[str, int]]:
    """Validate and enforce SPL <= SPPT <= FPPT within hardware bounds."""
    if not isinstance(values, dict):
        return None
    if not any(k in values for k in ("spl", "sppt", "fppt")):
        return None
    b = bounds or {}

    def lim(key: str) -> Tuple[int, int, int]:
        lo_fb, hi_fb, def_fb = PPT_FALLBACK_BOUNDS[key]
        entry = b.get(key) or {}
        lo = entry["min"] if isinstance(entry.get("min"), int) else lo_fb
        hi = entry["max"] if isinstance(entry.get("max"), int) else hi_fb
        df = entry["default"] if isinstance(entry.get("default"), int) else def_fb
        return lo, hi, df

    spl_lo, spl_hi, spl_df = lim("spl")
    sppt_lo, sppt_hi, sppt_df = lim("sppt")
    fppt_lo, fppt_hi, fppt_df = lim("fppt")

    spl = _clamp_int(values.get("spl"), spl_lo, spl_hi, spl_df)
    sppt = _clamp_int(values.get("sppt", spl), sppt_lo, sppt_hi, max(sppt_df, spl))
    sppt = max(sppt_lo, min(sppt_hi, max(sppt, spl)))
    fppt = _clamp_int(values.get("fppt", sppt), fppt_lo, fppt_hi, max(fppt_df, sppt))
    fppt = max(fppt_lo, min(fppt_hi, max(fppt, sppt)))
    return {"spl": spl, "sppt": sppt, "fppt": fppt}


def write_ppt(values: Dict[str, int]) -> None:
    """Write SPL, SPPT, FPPT to asus-armoury without ever inverting SPL <= SPPT <= FPPT:
    first raise any increasing caps from FPPT down to SPL, then lower any decreasing caps
    from SPL up to FPPT."""
    bounds = ppt_bounds()
    clean = clean_ppt(values, bounds)
    if clean is None:
        raise ValueError("invalid PPT values")
    current = {key: (bounds.get(key) or {}).get("current") for key, _ in PPT_ATTRS}

    def _apply(key: str, attr: str) -> None:
        path = sysfs.p(f"{ARMOURY}/{attr}/current_value")
        if os.path.exists(path):
            want = str(clean[key])
            if sysfs.read_str(path) != want:
                sysfs.write_str(path, want)

    # Pass 1: raises (FPPT -> SPPT -> SPL)
    for key, attr in reversed(PPT_ATTRS):
        cur = current.get(key)
        if cur is None or clean[key] > cur:
            _apply(key, attr)
    # Pass 2: lowers (SPL -> SPPT -> FPPT)
    for key, attr in PPT_ATTRS:
        cur = current.get(key)
        if cur is not None and clean[key] < cur:
            _apply(key, attr)


def gpu_info() -> Dict[str, Any]:
    levels = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, GPU_IFACE,
                                   "AvailableGpuPerformanceLevels", user_bus=True)
    avail = [str(x) for x in levels if isinstance(x, str) and x in GPU_LEVELS] if isinstance(levels, list) else []
    cur = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, GPU_IFACE,
                                "GpuPerformanceLevel", user_bus=True)
    clk = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, GPU_IFACE,
                                "ManualGpuClock", user_bus=True)
    cmin = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, GPU_IFACE,
                                 "ManualGpuClockMin", user_bus=True)
    cmax = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, GPU_IFACE,
                                 "ManualGpuClockMax", user_bus=True)
    return {
        "supported": bool(avail),
        "availableLevels": avail,
        "currentLevel": str(cur) if isinstance(cur, str) and cur else None,
        "currentClockMHz": int(clk) if isinstance(clk, int) else None,
        "clockMinMHz": int(cmin) if isinstance(cmin, int) and cmin > 0 else GPU_CLOCK_FALLBACK[0],
        "clockMaxMHz": int(cmax) if isinstance(cmax, int) and cmax > 0 else GPU_CLOCK_FALLBACK[1],
    }


def clean_gpu(values: Any, clock_min: int = GPU_CLOCK_FALLBACK[0],
              clock_max: int = GPU_CLOCK_FALLBACK[1]) -> Optional[Dict[str, Any]]:
    if not isinstance(values, dict):
        return None
    level = values.get("level")
    if level not in GPU_LEVELS:
        return None
    out: Dict[str, Any] = {"level": level}
    if level == "manual":
        out["clockMHz"] = _clamp_int(values.get("clockMHz"), clock_min, clock_max, 1600)
    return out


def apply_gpu(level: str, clock_mhz: Optional[int] = None) -> None:
    if level not in GPU_LEVELS:
        raise ValueError(f"invalid GPU performance level {level!r}")
    dbus.set_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, GPU_IFACE,
                      "GpuPerformanceLevel", "s", level, True)
    if level == "manual" and clock_mhz is not None:
        dbus.set_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, GPU_IFACE,
                          "ManualGpuClock", "u", str(int(clock_mhz)), True)


class Power(Module):
    id = "power"
    title = "Power modes"
    toggle = False
    defaults: Dict[str, Any] = {
        "autoProfile": False,
        "acProfile": "performance",
        "batteryProfile": "balanced",
        "turbo": False,
        "manualPpt": False,
        "splitPptAcBattery": False,
        "ppt": {"spl": 25, "sppt": 30, "fppt": 35},
        "pptAc": {"spl": 30, "sppt": 40, "fppt": 50},
        "pptBattery": {"spl": 17, "sppt": 22, "fppt": 28},
        "gpuControl": False,
        "gpuLevel": "auto",
        "gpuClockMHz": 1600,
    }

    def __init__(self) -> None:
        super().__init__()
        self._profiles: List[str] = []
        self._gpu_bounds: Tuple[int, int] = GPU_CLOCK_FALLBACK
        self._last_ac: Optional[bool] = None
        self._override: Dict[str, Any] = {}  # {"ppt": {...}, "gpu": {...}} from profiles module

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["autoProfile"] = bool(cfg.get("autoProfile", False))
        for k in ("acProfile", "batteryProfile"):
            v = cfg.get(k)
            cfg[k] = v if isinstance(v, str) and PERF_PROFILE.match(v) else self.defaults[k]
        cfg["turbo"] = bool(cfg.get("turbo", False))
        cfg["manualPpt"] = bool(cfg.get("manualPpt", False))
        if cfg["manualPpt"]:
            cfg["turbo"] = False
        cfg["splitPptAcBattery"] = bool(cfg.get("splitPptAcBattery", False))
        bounds = ppt_bounds()
        for k in ("ppt", "pptAc", "pptBattery"):
            cleaned = clean_ppt(cfg.get(k), bounds)
            cfg[k] = cleaned if cleaned is not None else dict(self.defaults[k])
        cfg["gpuControl"] = bool(cfg.get("gpuControl", False))
        gl = cfg.get("gpuLevel")
        cfg["gpuLevel"] = gl if gl in GPU_LEVELS else "auto"
        cfg["gpuClockMHz"] = _clamp_int(cfg.get("gpuClockMHz"), self._gpu_bounds[0], self._gpu_bounds[1], 1600)

    def actions(self):
        return {
            "set_mode": self.set_mode,
            "restore_ppt_defaults": self.restore_ppt_defaults,
        }

    def set_options(self, opts: Dict[str, Any]) -> bool:
        changed = False
        for k in ("autoProfile", "turbo", "manualPpt", "splitPptAcBattery", "gpuControl"):
            if k in opts and isinstance(opts[k], bool) and opts[k] != self.cfg.get(k):
                self.cfg[k] = opts[k]
                changed = True
        if opts.get("manualPpt") is True:
            if self.cfg.get("turbo"):
                self.cfg["turbo"] = False
                changed = True
        elif opts.get("turbo") is True and self.cfg.get("manualPpt"):
            self.cfg["manualPpt"] = False
            changed = True
        for k in ("acProfile", "batteryProfile"):
            v = opts.get(k)
            if isinstance(v, str) and PERF_PROFILE.match(v) and v != self.cfg.get(k):
                self.cfg[k] = v
                changed = True
        bounds = ppt_bounds()
        for k in ("ppt", "pptAc", "pptBattery"):
            if k in opts:
                cleaned = clean_ppt(opts[k], bounds)
                if cleaned is not None and cleaned != self.cfg.get(k):
                    self.cfg[k] = cleaned
                    changed = True
        if "gpuLevel" in opts and opts["gpuLevel"] in GPU_LEVELS and opts["gpuLevel"] != self.cfg.get("gpuLevel"):
            self.cfg["gpuLevel"] = opts["gpuLevel"]
            changed = True
        if "gpuClockMHz" in opts:
            clk = _clamp_int(opts["gpuClockMHz"], self._gpu_bounds[0], self._gpu_bounds[1], self.cfg.get("gpuClockMHz", 1600))
            if clk != self.cfg.get("gpuClockMHz"):
                self.cfg["gpuClockMHz"] = clk
                changed = True
        if changed:
            self.save()
        return changed

    async def set_override(self, values: Optional[Dict[str, Any]]) -> None:
        """Per-game PPT and/or GPU overrides from the profiles module; None clears them."""
        new: Dict[str, Any] = {}
        if isinstance(values, dict):
            bounds = ppt_bounds()
            if "ppt" in values:
                p = clean_ppt(values["ppt"], bounds)
                if p:
                    new["ppt"] = p
            if "gpu" in values:
                g = clean_gpu(values["gpu"], self._gpu_bounds[0], self._gpu_bounds[1])
                if g:
                    new["gpu"] = g
        if new != self._override:
            had_ppt = "ppt" in self._override
            had_gpu = "gpu" in self._override
            self._override = new
            await self._apply_current(restore_ppt_if_inactive=had_ppt and "ppt" not in new,
                                      restore_gpu_if_inactive=had_gpu and "gpu" not in new)

    def supported(self) -> Tuple[bool, str]:
        if not os.path.exists(sysfs.p(PLATFORM_PROFILE)) and not ppt_supported():
            return False, "ACPI platform_profile and asus-armoury PPT not found"
        return True, ""

    def _game_owns_profile(self) -> bool:
        if not self.ctx:
            return False
        prof = self.ctx.modules.get("profiles")
        if prof is None:
            return False
        running = getattr(prof, "running_app", None)
        if not running:
            return False
        apps = prof.cfg.get("apps") if isinstance(prof.cfg, dict) else None
        entry = apps.get(running) if isinstance(apps, dict) else None
        return isinstance(entry, dict) and bool(entry.get("performance"))

    def desired_profile(self, on_ac: Optional[bool] = None) -> Optional[str]:
        if not self.cfg.get("autoProfile"):
            return None
        ac = sysfs.on_ac() if on_ac is None else on_ac
        if ac is None:
            return None
        wanted = str(self.cfg.get("acProfile" if ac else "batteryProfile") or "")
        if self._profiles and wanted not in self._profiles:
            return None
        return wanted or None

    def _turbo_ppt(self, bounds: Optional[Dict[str, Dict[str, Optional[int]]]] = None) -> Dict[str, int]:
        b = ppt_bounds() if bounds is None else bounds
        return {
            "spl": int((b.get("spl") or {}).get("max") or PPT_FALLBACK_BOUNDS["spl"][1]),
            "sppt": int((b.get("sppt") or {}).get("max") or PPT_FALLBACK_BOUNDS["sppt"][1]),
            "fppt": int((b.get("fppt") or {}).get("max") or PPT_FALLBACK_BOUNDS["fppt"][1]),
        }

    def desired_ppt(self, on_ac: Optional[bool] = None,
                    bounds: Optional[Dict[str, Dict[str, Optional[int]]]] = None) -> Optional[Dict[str, int]]:
        if "ppt" in self._override:
            return dict(self._override["ppt"])
        if self._game_owns_profile():
            return None  # a running game's performance profile must not be overwritten by global PPT/Turbo
        if self.cfg.get("turbo"):
            return self._turbo_ppt(bounds)
        if not self.cfg.get("manualPpt"):
            return None
        if self.cfg.get("splitPptAcBattery"):
            ac = sysfs.on_ac() if on_ac is None else on_ac
            key = "pptBattery" if ac is False else "pptAc"
            return dict(self.cfg.get(key) or self.defaults[key])
        return dict(self.cfg.get("ppt") or self.defaults["ppt"])

    def desired_gpu(self) -> Optional[Dict[str, Any]]:
        if "gpu" in self._override:
            return dict(self._override["gpu"])
        if not self.cfg.get("gpuControl"):
            return None
        level = self.cfg.get("gpuLevel", "auto")
        out: Dict[str, Any] = {"level": level}
        if level == "manual":
            out["clockMHz"] = int(self.cfg.get("gpuClockMHz", 1600))
        return out

    def active_mode(self, current_profile: Optional[str], bounds: Dict[str, Dict[str, Optional[int]]]) -> str:
        """Map current profile + PPT state to an Armoury Crate SE operating mode label."""
        if "ppt" in self._override:
            return "custom"
        if self.cfg.get("turbo"):
            return "turbo"
        if self.cfg.get("manualPpt"):
            return "custom"
        if current_profile == "low-power":
            return "silent"
        if current_profile == "balanced":
            return "balanced"
        if current_profile == "performance":
            return "performance"
        return current_profile or "balanced"

    async def set_mode(self, mode: str) -> None:
        """Quick-switch operating mode (Silent / Balanced / Performance / Turbo / Custom)."""
        self.check_feature()
        if mode not in OPERATING_MODES:
            raise ValueError(f"unknown operating mode {mode!r}")
        if mode in ("turbo", "custom") and not ppt_supported():
            raise RuntimeError("manual PPT (asus-armoury) is not available on this device")
        async with self._lock:
            bounds = await asyncio.to_thread(ppt_bounds)
            profile_map = {"silent": "low-power", "balanced": "balanced", "performance": "performance",
                           "turbo": "performance", "custom": "performance"}
            target_profile = profile_map[mode]
            if not self._profiles:
                self._profiles = await asyncio.to_thread(available_profiles)
            if self._profiles and target_profile not in self._profiles:
                raise RuntimeError(f"performance profile {target_profile!r} is not available on this device")
            if not self._profiles:
                raise RuntimeError("steamos-manager performance profiles are unavailable")
            profile_changed = False
            cur = await asyncio.to_thread(get_perf_profile)
            if cur != target_profile:
                await asyncio.to_thread(set_perf_profile, target_profile)
                profile_changed = True
                await asyncio.sleep(PROFILE_SETTLE_S)
            was_custom_or_turbo = bool(self.cfg.get("manualPpt") or self.cfg.get("turbo"))
            if mode in ("silent", "balanced", "performance"):
                self.update_cfg({"manualPpt": False, "turbo": False})
                if was_custom_or_turbo and not profile_changed and "ppt" not in self._override:
                    await self._write_ppt_defaults()
                logger.info("[power] operating mode -> %s (profile %s)", mode, target_profile)
            elif mode == "turbo":
                self.update_cfg({"turbo": True, "manualPpt": False})
                turbo_ppt = self._turbo_ppt(bounds)
                if "ppt" not in self._override:
                    await asyncio.to_thread(write_ppt, turbo_ppt)
                    logger.info("[power] operating mode -> turbo (%s)", turbo_ppt)
            elif mode == "custom":
                self.update_cfg({"turbo": False, "manualPpt": True})
                ppt = self.desired_ppt(bounds=bounds)
                if ppt:
                    await asyncio.to_thread(write_ppt, ppt)
                    logger.info("[power] operating mode -> custom (%s)", ppt)

    async def restore_ppt_defaults(self) -> None:
        self.check_feature()
        async with self._lock:
            self.update_cfg({"manualPpt": False, "turbo": False})
            await self._write_ppt_defaults()

    async def _write_ppt_defaults(self) -> None:
        if not ppt_supported():
            return
        bounds = await asyncio.to_thread(ppt_bounds)
        defaults = {k: int(bounds[k]["default"]) for k in ("spl", "sppt", "fppt")
                    if k in bounds and isinstance(bounds[k].get("default"), int)}
        if len(defaults) == 3:
            await asyncio.to_thread(write_ppt, defaults)
            logger.info("[power] PPT restored to firmware defaults (%s)", defaults)

    async def apply(self) -> None:
        await self._apply_current(restore_ppt_if_inactive=False, restore_gpu_if_inactive=False)

    async def change_options(self, opts: Dict[str, Any]) -> None:
        was_ppt = bool(self.cfg.get("manualPpt") or self.cfg.get("turbo"))
        was_gpu = bool(self.cfg.get("gpuControl"))
        if self.set_options(opts or {}):
            if not self.supported()[0] or self.blocked_by():
                return
            try:
                await self._apply_current(
                    restore_ppt_if_inactive=was_ppt and not (self.cfg.get("manualPpt") or self.cfg.get("turbo")) and "ppt" not in self._override,
                    restore_gpu_if_inactive=was_gpu and not self.cfg.get("gpuControl") and "gpu" not in self._override,
                )
                self.last_error = ""
            except Exception as e:  # noqa: BLE001
                logger.exception("[power] apply failed")
                self.last_error = str(e)

    async def _apply_current(self, restore_ppt_if_inactive: bool = False,
                             restore_gpu_if_inactive: bool = False) -> None:
        async with self._lock:
            if self.blocked_by():
                return
            ac = await asyncio.to_thread(sysfs.on_ac)
            self._last_ac = ac
            profile_changed = False
            if self.cfg.get("autoProfile") and not self._game_owns_profile():
                if not self._profiles:
                    self._profiles = await asyncio.to_thread(available_profiles)
                wanted = self.desired_profile(ac)
                if wanted:
                    current = await asyncio.to_thread(get_perf_profile)
                    if current != wanted:
                        await asyncio.to_thread(set_perf_profile, wanted)
                        profile_changed = True
                        logger.info("[power] AC/battery profile -> %s (%s)", wanted, "AC" if ac else "battery")

            ppt = self.desired_ppt(ac)
            if ppt is not None and ppt_supported():
                if profile_changed:
                    await asyncio.sleep(PROFILE_SETTLE_S)
                await asyncio.to_thread(write_ppt, ppt)
                logger.info("[power] PPT -> %d/%d/%d W", ppt["spl"], ppt["sppt"], ppt["fppt"])
            elif restore_ppt_if_inactive:
                await self._write_ppt_defaults()

            gpu = self.desired_gpu()
            if gpu is not None:
                await asyncio.to_thread(apply_gpu, gpu["level"], gpu.get("clockMHz"))
                logger.info("[power] GPU -> %s%s", gpu["level"],
                            f" {gpu['clockMHz']} MHz" if gpu["level"] == "manual" else "")
            elif restore_gpu_if_inactive:
                await asyncio.to_thread(apply_gpu, "auto", None)
                logger.info("[power] GPU restored to auto")

    def details(self) -> Dict[str, Any]:
        if not self._profiles:
            self._profiles = available_profiles()
        ac = sysfs.on_ac()
        bounds = ppt_bounds()
        ginfo = gpu_info()
        self._gpu_bounds = (ginfo["clockMinMHz"], ginfo["clockMaxMHz"])
        cur_prof = get_perf_profile()
        return {
            "autoProfile": bool(self.cfg.get("autoProfile", False)),
            "acProfile": self.cfg.get("acProfile", "performance"),
            "batteryProfile": self.cfg.get("batteryProfile", "balanced"),
            "availableProfiles": list(self._profiles),
            "currentProfile": cur_prof,
            "activeMode": self.active_mode(cur_prof, bounds),
            "onAc": ac,
            "gameOverride": self._game_owns_profile(),
            "pptSupported": ppt_supported(),
            "pptBounds": bounds,
            "manualPpt": bool(self.cfg.get("manualPpt", False)),
            "splitPptAcBattery": bool(self.cfg.get("splitPptAcBattery", False)),
            "ppt": dict(self.cfg.get("ppt") or self.defaults["ppt"]),
            "pptAc": dict(self.cfg.get("pptAc") or self.defaults["pptAc"]),
            "pptBattery": dict(self.cfg.get("pptBattery") or self.defaults["pptBattery"]),
            "pptEffective": self.desired_ppt(ac),
            "pptOverride": "ppt" in self._override,
            "gpuSupported": ginfo["supported"],
            "gpuAvailableLevels": ginfo["availableLevels"],
            "gpuCurrentLevel": ginfo["currentLevel"],
            "gpuCurrentClockMHz": ginfo["currentClockMHz"],
            "gpuClockMinMHz": ginfo["clockMinMHz"],
            "gpuClockMaxMHz": ginfo["clockMaxMHz"],
            "gpuControl": bool(self.cfg.get("gpuControl", False)),
            "gpuLevel": self.cfg.get("gpuLevel", "auto"),
            "gpuClockMHz": int(self.cfg.get("gpuClockMHz", 1600)),
            "gpuEffective": self.desired_gpu(),
            "gpuOverride": "gpu" in self._override,
        }

    async def start(self) -> None:
        ginfo = await asyncio.to_thread(gpu_info)
        self._gpu_bounds = (ginfo["clockMinMHz"], ginfo["clockMaxMHz"])
        clamped = _clamp_int(self.cfg.get("gpuClockMHz"), self._gpu_bounds[0], self._gpu_bounds[1], 1600)
        if clamped != self.cfg.get("gpuClockMHz"):
            self.update_cfg({"gpuClockMHz": clamped})
        if self.cfg.get("autoProfile") or self.cfg.get("manualPpt") or self.cfg.get("turbo") or self.cfg.get("gpuControl"):
            await self.reapply_if_enabled(force=True)
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("power_supply", self._on_power)

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("power_supply", self._on_power)

    async def on_resume(self, slept_s: float) -> None:
        if self.cfg.get("autoProfile") or self.cfg.get("manualPpt") or self.cfg.get("turbo") or self.cfg.get("gpuControl") or self._override:
            await self.reapply_if_enabled(force=True)

    async def uninstall(self) -> None:
        if self.blocked_by():
            return
        if self.cfg.get("manualPpt") or self.cfg.get("turbo") or "ppt" in self._override:
            try:
                await self._write_ppt_defaults()
            except OSError as e:
                logger.warning("[power] uninstall PPT restore failed: %s", e)
        if self.cfg.get("gpuControl") or "gpu" in self._override:
            try:
                await asyncio.to_thread(apply_gpu, "auto", None)
            except Exception as e:  # noqa: BLE001
                logger.warning("[power] uninstall GPU restore failed: %s", e)

    async def _on_power(self, event: Dict[str, str]) -> None:
        if self.blocked_by():
            return
        if not (self.cfg.get("autoProfile") or self.cfg.get("manualPpt") or self.cfg.get("turbo") or "ppt" in self._override):
            return
        ac = await asyncio.to_thread(sysfs.on_ac)
        if ac is None or ac == self._last_ac:
            return
        self._last_ac = ac
        await self.reapply_if_enabled(force=True)
        await self.notify()
