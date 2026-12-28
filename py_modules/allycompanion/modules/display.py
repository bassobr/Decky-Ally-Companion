"""Display and panel power management (AMD Vari-Bright / ABM) plus VRAM/GTT readout.

Controls `/sys/class/drm/card*-eDP-*/amdgpu/panel_power_savings` (0 = Off, 1 = Minimal, 2 = Normal,
3 = High, 4 = Maximum), optionally applying a higher level on battery and turning it off on AC
power when charger plug/unplug uevents arrive.
"""
from __future__ import annotations

import asyncio
import errno
import math
from typing import Any, Dict, Optional, Tuple

from .. import sysfs
from ..log import logger
from ..module import Module

PANEL_POWER_GLOB = "sys/class/drm/card[0-9]-eDP-*/amdgpu/panel_power_savings"
MIN_LEVEL = 0
MAX_LEVEL = 4
EBUSY_REASON = "Locked by compositor (Gamescope holds DRM adaptive backlight modulation in 'off' mode)"


def panel_power_path() -> Optional[str]:
    paths = sysfs.sorted_glob(PANEL_POWER_GLOB)
    return paths[0] if paths else None


def probe_panel_power_locked(path: Optional[str]) -> bool:
    """True when the kernel returns EBUSY for panel_power_savings (DRM ABM property != sysfs)."""
    if path is None:
        return False
    cur = sysfs.read_str(path)
    if cur is None:
        return False
    try:
        sysfs.write_str(path, cur)
        return False
    except OSError as e:
        return e.errno == errno.EBUSY


def clamp_level(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return max(MIN_LEVEL, min(MAX_LEVEL, int(round(value))))


class Display(Module):
    id = "display"
    title = "Display"
    toggle = True
    defaults: Dict[str, Any] = {
        "enabled": False,
        "variBright": 0,
        "splitAcBattery": False,
        "variBrightAc": 0,
        "variBrightBattery": 2,
    }

    def __init__(self) -> None:
        super().__init__()
        self._last_ac: Optional[bool] = None
        self._locked: bool = False

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["variBright"] = clamp_level(cfg.get("variBright"), 0)
        cfg["splitAcBattery"] = bool(cfg.get("splitAcBattery", False))
        cfg["variBrightAc"] = clamp_level(cfg.get("variBrightAc"), 0)
        cfg["variBrightBattery"] = clamp_level(cfg.get("variBrightBattery"), 2)

    def set_options(self, opts: Dict[str, Any]) -> bool:
        changed = False
        for key in ("variBright", "variBrightAc", "variBrightBattery"):
            if key in opts:
                v = clamp_level(opts[key], self.cfg.get(key, self.defaults[key]))
                if v != self.cfg.get(key):
                    self.cfg[key] = v
                    changed = True
        if "splitAcBattery" in opts and isinstance(opts["splitAcBattery"], bool):
            if opts["splitAcBattery"] != self.cfg.get("splitAcBattery"):
                self.cfg["splitAcBattery"] = opts["splitAcBattery"]
                changed = True
        if changed:
            self.save()
        return changed

    def supported(self) -> Tuple[bool, str]:
        if panel_power_path() is None:
            return False, "AMD panel power savings interface (eDP) not found"
        return True, ""

    def target_level(self, on_ac: Optional[bool] = None) -> int:
        if not self.cfg.get("splitAcBattery"):
            return clamp_level(self.cfg.get("variBright"), 0)
        ac = sysfs.on_ac() if on_ac is None else on_ac
        if ac is False:
            return clamp_level(self.cfg.get("variBrightBattery"), 2)
        return clamp_level(self.cfg.get("variBrightAc"), 0)

    def is_applied(self) -> Optional[bool]:
        path = panel_power_path()
        if path is None:
            return False
        return sysfs.read_int(path) == self.target_level()

    def refine(self, state: str, message: str, details: Dict[str, Any]) -> Tuple[str, str]:
        if state == "error":
            return state, message
        if details.get("variBrightLocked"):
            return "info", "Vari-Bright locked by Gamescope"
        return state, message

    async def apply(self) -> None:
        async with self._lock:
            if self.blocked_by():
                return
            path = panel_power_path()
            if path is None:
                raise OSError("AMD panel power savings interface not available")
            ac = await asyncio.to_thread(sysfs.on_ac)
            self._last_ac = ac
            level = self.target_level(ac)
            cur = await asyncio.to_thread(sysfs.read_int, path)
            try:
                if cur != level or self._locked:
                    await asyncio.to_thread(sysfs.write_str, path, str(level))
                self._locked = False
            except OSError as e:
                if e.errno == errno.EBUSY:
                    self._locked = True
                    self.last_error = ""
                    logger.info("[display] Vari-Bright skipped: %s", EBUSY_REASON)
                    return
                raise
            if cur != level:
                logger.info("[display] Vari-Bright level -> %d (%s)", level, "AC" if ac else "battery" if ac is False else "fixed")

    async def revert(self) -> None:
        async with self._lock:
            if self.blocked_by():
                return
            path = panel_power_path()
            if path is None:
                return
            cur = await asyncio.to_thread(sysfs.read_int, path)
            if cur != 0:
                try:
                    await asyncio.to_thread(sysfs.write_str, path, "0")
                    self._locked = False
                except OSError as e:
                    if e.errno == errno.EBUSY:
                        self._locked = True
                        logger.info("[display] Vari-Bright revert skipped: %s", EBUSY_REASON)
                        return
                    raise
                logger.info("[display] Vari-Bright reverted to 0")

    def details(self) -> Dict[str, Any]:
        path = panel_power_path()
        ac = sysfs.on_ac()
        return {
            "variBrightSupported": path is not None,
            "variBrightLocked": self._locked,
            "variBrightReason": EBUSY_REASON if self._locked else "",
            "variBrightCurrent": sysfs.read_int(path) if path else None,
            "variBrightTarget": self.target_level(ac),
            "variBright": self.cfg.get("variBright", 0),
            "splitAcBattery": bool(self.cfg.get("splitAcBattery", False)),
            "variBrightAc": self.cfg.get("variBrightAc", 0),
            "variBrightBattery": self.cfg.get("variBrightBattery", 2),
            "onAc": ac,
            "vram": sysfs.vram_info(),
        }

    async def start(self) -> None:
        if not self.blocked_by():
            path = panel_power_path()
            if path is not None:
                self._locked = await asyncio.to_thread(probe_panel_power_locked, path)
        await self.reapply_if_enabled()
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("power_supply", self._on_power)

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("power_supply", self._on_power)

    async def on_resume(self, slept_s: float) -> None:
        await self.reapply_if_enabled()

    async def _on_power(self, event: Dict[str, str]) -> None:
        if not self.enabled or not self.cfg.get("splitAcBattery") or self.blocked_by():
            return
        ac = await asyncio.to_thread(sysfs.on_ac)
        if ac is None or ac == self._last_ac:
            return
        await self.reapply_if_enabled()
        await self.notify()
