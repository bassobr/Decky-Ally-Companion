"""Lighting: the RGB rings around the sticks.

Static colours go through the kernel's multicolour LED class (`ally:rgb:joystick_rings`, four
zones, packed 0xRRGGBB intensities, brightness 0..255); the driver restores them after resume.
Linux 7.2 (SteamOS 3.9) caps every intensity at `multi_max_intensity` (255), which leaves only the
blue byte of a packed colour. There static colours go to the MCU like the effects, with the
brightness folded into the colour, and the driver's own copy is set to black so that its restore
after resume cannot paint the rings blue.
Animated modes use the MCU's own effects: `5A B3 <zone> <mode> R G B <speed> <dir> 00 R2 G2 B2`,
then `5A B4` (apply) and `5A B5` (set), with the brightness level 0..3 from `5A BA C5 C4 <level>`.
That packet layout is the one Handheld Daemon documents for the Ally.

The battery mode colours the rings by charge level (red pulse below 15 %) and follows power
supply events.
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from .. import ally_hid, sysfs
from ..log import logger
from ..module import Module, cancel_task
from .battery import BAT

LED_DIR = "sys/class/leds/ally:rgb:joystick_rings"
SLEEP_ANIM = f"{LED_DIR}/sleep_animation"
ZONES = 4
XPAD_RGB_SET = 0x08
MODES = ("off", "static", "breathing", "cycle", "rainbow", "battery")
EC_MODES = {"static": 0x00, "breathing": 0x01, "cycle": 0x02, "rainbow": 0x03}
SPEEDS = {"low": 0xE1, "medium": 0xEB, "high": 0xF5}
LOW_BATTERY = 15
BATTERY_POLL_S = 60.0
RESUME_DELAYS_S = (2.0, 4.0)
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def parse_color(value: Any, fallback: str = "#ffffff") -> Tuple[int, int, int]:
    m = _HEX.match(str(value or "")) or _HEX.match(fallback)
    assert m
    n = int(m.group(1), 16)
    return (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF


def clean_values(values: Any) -> Dict[str, Any]:
    """Lighting values from the UI, a game profile or settings.json; invalid ones are dropped."""
    out: Dict[str, Any] = {}
    if not isinstance(values, dict):
        return out
    if values.get("mode") in MODES:
        out["mode"] = values["mode"]
    for k in ("color", "color2"):
        m = _HEX.match(values[k]) if isinstance(values.get(k), str) else None
        if m:
            out[k] = "#" + m.group(1).lower()
    if isinstance(values.get("perZone"), bool):
        out["perZone"] = values["perZone"]
    zones = values.get("zones")
    if isinstance(zones, list) and len(zones) == ZONES:
        cleaned_zones: List[str] = []
        for z in zones:
            m = _HEX.match(z) if isinstance(z, str) else None
            if m:
                cleaned_zones.append("#" + m.group(1).lower())
        if len(cleaned_zones) == ZONES:
            out["zones"] = cleaned_zones
    for k in ("brightness", "batteryBrightness"):
        b = values.get(k)
        if isinstance(b, (int, float)) and not isinstance(b, bool) and math.isfinite(b):
            out[k] = max(0, min(100, int(b)))
    if isinstance(values.get("dimOnBattery"), bool):
        out["dimOnBattery"] = values["dimOnBattery"]
    if values.get("speed") in SPEEDS:
        out["speed"] = values["speed"]
    return out


def packed_rgb_supported() -> bool:
    """Whether multi_intensity can hold packed 0xRRGGBB values (no cap below 24 bits)."""
    raw = sysfs.read_str(sysfs.p(f"{LED_DIR}/multi_max_intensity"))
    if not raw:
        return True  # before Linux 7.2: no cap
    try:
        return min(int(x) for x in raw.split()) >= 0xFFFFFF
    except ValueError:
        return True


def scale(rgb: Tuple[int, int, int], brightness: int) -> Tuple[int, int, int]:
    return tuple(round(c * max(0, min(100, brightness)) / 100) for c in rgb)  # type: ignore[return-value]


def battery_color(capacity: int, charging: bool) -> Tuple[Tuple[int, int, int], str]:
    """Colour and EC mode for the battery display: red -> yellow -> green with the charge."""
    c = max(0, min(100, capacity))
    if c <= LOW_BATTERY and not charging:
        return (255, 0, 0), "breathing"
    if c < 50:
        rgb = (255, int(255 * c / 50), 0)
    else:
        rgb = (int(255 * (100 - c) / 50), 255, 0)
    return rgb, ("breathing" if charging else "static")


class Lighting(Module):
    id = "lighting"
    title = "Lighting"
    toggle = True
    defaults: Dict[str, Any] = {
        "enabled": False,
        "mode": "static",
        "color": "#ff0040",
        "color2": "#000000",
        "perZone": False,
        "zones": ["#ff0040", "#ff0040", "#ff0040", "#ff0040"],
        "brightness": 60,
        "dimOnBattery": False,
        "batteryBrightness": 20,
        "speed": "medium",
        "sleepAnimation": None,
    }

    def __init__(self) -> None:
        super().__init__()
        self._battery_task: Optional[asyncio.Task] = None
        self._battery_wake: Optional[asyncio.Event] = None
        self._battery_force = False
        self._resume_task: Optional[asyncio.Task] = None
        self._override: Dict[str, Any] = {}  # per-game values from the profiles module
        self._shown = ""
        self._last_ac: Optional[bool] = None
        self._hw_lock = threading.Lock()  # one packet sequence to the MCU at a time, whichever thread

    # ------------------------------------------------------------- settings
    def normalize(self, cfg: Dict[str, Any]) -> None:
        clean = clean_values(cfg)
        for k in ("mode", "color", "color2", "perZone", "zones", "brightness", "dimOnBattery", "batteryBrightness", "speed"):
            default = list(self.defaults[k]) if isinstance(self.defaults[k], list) else self.defaults[k]
            cfg[k] = clean.get(k, default)
        sa = cfg.get("sleepAnimation")
        cfg["sleepAnimation"] = sa if isinstance(sa, bool) else None

    def actions(self):
        return {"set_sleep_animation": self.set_sleep_animation}

    def effective(self) -> Dict[str, Any]:
        out = {k: (list(self.cfg.get(k, v)) if isinstance(v, list) else self.cfg.get(k, v)) for k, v in self.defaults.items()}
        out.update(self._override)
        return out

    def effective_brightness(self, eff: Dict[str, Any], on_ac: Optional[bool] = None) -> int:
        if not self._override and eff.get("dimOnBattery"):
            ac = sysfs.on_ac() if on_ac is None else on_ac
            if ac is False:
                return int(eff.get("batteryBrightness", 20))
        return int(eff.get("brightness", 60))

    async def set_sleep_animation(self, on: bool) -> None:
        self.check_feature()
        path = sysfs.p(SLEEP_ANIM)
        if not os.path.exists(path):
            raise OSError("sleep_animation attribute not available")
        val = bool(on)
        await asyncio.to_thread(sysfs.write_str, path, "1" if val else "0")
        self.update_cfg({"sleepAnimation": val})
        logger.info("[lighting] sleep animation %s", "on" if val else "off")

    def _apply_sleep_animation(self) -> None:
        sa = self.cfg.get("sleepAnimation")
        path = sysfs.p(SLEEP_ANIM)
        if isinstance(sa, bool) and os.path.exists(path):
            want = "1" if sa else "0"
            if sysfs.read_str(path) != want:
                sysfs.try_write(path, want, "[lighting]")

    def set_options(self, opts: Dict[str, Any]) -> bool:
        values = clean_values(opts)
        if values:
            self.update_cfg(values)
        return bool(values)

    async def set_override(self, values: Optional[Dict[str, Any]]) -> None:
        """Per-game values (profiles module); None clears them."""
        new = clean_values(values)
        if new != self._override:
            self._override = new
            await self.reapply_if_enabled()

    # ------------------------------------------------------------- module interface
    def supported(self) -> Tuple[bool, str]:
        if not os.path.isdir(sysfs.p(LED_DIR)):
            return False, "joystick LED rings not found (hid_asus_ally)"
        if not packed_rgb_supported() and ally_hid.hidraw_node() is None:
            # Linux 7.2: every colour goes to the MCU, whose interface the driver adds after the rings
            return False, "controller config interface not found (hid_asus_ally)"
        return True, ""

    def is_applied(self) -> bool:
        return bool(self._shown)

    async def apply(self) -> None:
        async with self._lock:  # resume, game profiles and the UI may apply at the same time
            if self.blocked_by():
                return
            eff = self.effective()
            mode = eff["mode"]
            ac = await asyncio.to_thread(sysfs.on_ac)
            self._last_ac = ac
            brightness = self.effective_brightness(eff, ac)
            await self._stop_battery()
            await asyncio.to_thread(self._apply_sleep_animation)
            if mode == "battery":
                self._battery_task = asyncio.get_running_loop().create_task(self._battery_loop())
                return
            zones = [parse_color(z, eff["color"]) for z in eff["zones"]] if eff.get("perZone") else None
            await asyncio.to_thread(self._show, mode, parse_color(eff["color"]), parse_color(eff["color2"], "#000000"),
                                    brightness, str(eff["speed"]), zones)

    async def revert(self) -> None:
        async with self._lock:
            await self._stop_battery()
            self._shown = ""  # the rings keep their last state; nothing to restore

    def details(self) -> Dict[str, Any]:
        eff = self.effective()
        ac = sysfs.on_ac()
        sa_path = sysfs.p(SLEEP_ANIM)
        sa_supported = os.path.exists(sa_path)
        sa_raw = sysfs.read_str(sa_path) if sa_supported else None
        return {**eff, "shown": self._shown, "override": bool(self._override),
                "effectiveBrightness": self.effective_brightness(eff, ac),
                "onAc": ac,
                "sleepAnimationSupported": sa_supported,
                "sleepAnimation": None if sa_raw is None else sa_raw == "1",
                "brightnessRaw": sysfs.read_int(sysfs.p(f"{LED_DIR}/brightness")),
                "intensity": sysfs.read_str(sysfs.p(f"{LED_DIR}/multi_intensity"))}

    async def start(self) -> None:
        if not self.blocked_by():
            await asyncio.to_thread(self._apply_sleep_animation)
        await self.reapply_if_enabled()
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("power_supply", self._on_power)
            self.ctx.uevent.subscribe("hid", self._on_bind)

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("power_supply", self._on_power)
            self.ctx.uevent.unsubscribe("hid", self._on_bind)
        await self._stop_battery()
        await cancel_task(self._resume_task)

    async def _on_bind(self, event: Dict[str, str]) -> None:
        """The controller re-enumerated: the driver re-created the rings with its default colour.
        The bind of the rings' own device ends the probe; the MCU interface is there by then."""
        devpath = event.get("DEVPATH", "")
        if event.get("ACTION") != "bind" or not devpath.startswith("/devices/"):
            return
        rings = os.path.realpath(sysfs.p(LED_DIR))
        if rings.startswith(os.path.realpath(sysfs.p("sys" + devpath)) + "/"):
            await self.on_resume(0.0)  # re-applied a moment later, as after sleep

    async def on_resume(self, slept_s: float) -> None:
        if (self.enabled or isinstance(self.cfg.get("sleepAnimation"), bool)) and (
            self._resume_task is None or self._resume_task.done()
        ):
            self._resume_task = asyncio.get_running_loop().create_task(self._after_resume())

    async def _after_resume(self) -> None:
        for delay in RESUME_DELAYS_S:  # the MCU comes back at an unpredictable moment
            await asyncio.sleep(delay)
            if self.blocked_by():
                return
            await asyncio.to_thread(self._apply_sleep_animation)
            if not self.enabled:
                continue
            if self.effective()["mode"] == "battery":
                self._battery_force = True
                if self._battery_wake is not None:
                    self._battery_wake.set()
                elif self._battery_task is None or self._battery_task.done():
                    await self.reapply_if_enabled()
            else:
                await self.reapply_if_enabled()

    # ------------------------------------------------------------- hardware
    def _write_static(self, rgb: Tuple[int, int, int], brightness: int) -> None:
        if not packed_rgb_supported():
            path = sysfs.p(f"{LED_DIR}/multi_intensity")
            if sysfs.read_str(path) != " ".join(["0"] * ZONES):
                sysfs.write_str(path, " ".join(["0"] * ZONES))
            self._write_ec("static", scale(rgb, brightness), (0, 0, 0), 100 if brightness > 0 else 0, "medium")
            return
        if self._shown and not self._shown.startswith(("static", "off")):
            # stop the MCU animation before the driver takes over again
            try:
                self._write_ec("static", rgb, (0, 0, 0), brightness, "medium")
            except OSError as e:
                logger.warning("[lighting] could not stop the MCU effect: %s", e)
        packed = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]
        sysfs.write_str(sysfs.p(f"{LED_DIR}/multi_intensity"), " ".join([str(packed)] * ZONES))
        sysfs.write_str(sysfs.p(f"{LED_DIR}/brightness"), str(round(255 * brightness / 100)))

    def _write_zones(self, zones: List[Tuple[int, int, int]], brightness: int) -> None:
        if not packed_rgb_supported():
            path = sysfs.p(f"{LED_DIR}/multi_intensity")
            if sysfs.read_str(path) != " ".join(["0"] * ZONES):
                sysfs.write_str(path, " ".join(["0"] * ZONES))
            payload = bytearray()
            for rgb in zones[:ZONES]:
                payload.extend(scale(rgb, brightness))
            level = 0 if brightness <= 0 else 3
            with ally_hid.transaction():
                if not self._shown or not self._shown.startswith(("static", "off")):
                    ally_hid.send_raw(bytes([ally_hid.REPORT_ID, 0xB3, 0x00, EC_MODES["static"], 0, 0, 0, 0xEB, 0, 0, 0, 0, 0]))
                    ally_hid.send_raw(bytes([ally_hid.REPORT_ID, 0xB4]))
                    ally_hid.send_raw(bytes([ally_hid.REPORT_ID, 0xB5]))
                ally_hid.send_raw(bytes([ally_hid.REPORT_ID, 0xBA, 0xC5, 0xC4, level]))
                ally_hid.send_raw(bytes([ally_hid.REPORT_ID, ally_hid.XPAD_CONFIG, XPAD_RGB_SET, len(payload)]) + bytes(payload))
            return
        if self._shown and not self._shown.startswith(("static", "off")):
            try:
                self._write_ec("static", zones[0], (0, 0, 0), brightness, "medium")
            except OSError as e:
                logger.warning("[lighting] could not stop the MCU effect: %s", e)
        packed = [str((r << 16) | (g << 8) | b) for r, g, b in zones[:ZONES]]
        sysfs.write_str(sysfs.p(f"{LED_DIR}/multi_intensity"), " ".join(packed))
        sysfs.write_str(sysfs.p(f"{LED_DIR}/brightness"), str(round(255 * brightness / 100)))

    def _write_ec(self, mode: str, rgb: Tuple[int, int, int], rgb2: Tuple[int, int, int], brightness: int,
                  speed: str) -> None:
        level = 0 if brightness <= 0 else min(3, 1 + brightness * 3 // 101)
        packet = bytes([ally_hid.REPORT_ID, 0xB3, 0x00, EC_MODES[mode], *rgb, SPEEDS.get(speed, 0xEB), 0x00, 0x00, *rgb2])
        with ally_hid.transaction():
            ally_hid.send_raw(bytes([ally_hid.REPORT_ID, 0xBA, 0xC5, 0xC4, level]))
            ally_hid.send_raw(packet)
            ally_hid.send_raw(bytes([ally_hid.REPORT_ID, 0xB4]))
            ally_hid.send_raw(bytes([ally_hid.REPORT_ID, 0xB5]))

    def _show(self, mode: str, rgb: Tuple[int, int, int], rgb2: Tuple[int, int, int], brightness: int, speed: str,
              zones: Optional[List[Tuple[int, int, int]]] = None) -> None:
        # A cancelled caller leaves its thread running: the lock keeps two sequences from interleaving.
        with self._hw_lock:
            if mode == "off" or brightness <= 0:
                self._write_static((0, 0, 0), 0)
                shown = f"off #000000 {brightness}%"
            elif mode == "static" and zones and len(zones) == ZONES:
                self._write_zones(zones, brightness)
                zstr = "/".join(f"#{r:02x}{g:02x}{b:02x}" for r, g, b in zones)
                shown = f"static zones {zstr} {brightness}%"
            elif mode == "static":
                self._write_static(rgb, brightness)
                shown = f"static #{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x} {brightness}%"
            else:
                self._write_ec(mode, rgb, rgb2, brightness, speed)
                shown = f"{mode} #{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x} {brightness}%"
            if shown != self._shown:
                logger.info("[lighting] %s", shown)
            self._shown = shown

    # ------------------------------------------------------------- battery mode
    def _battery_state(self) -> Tuple[int, bool]:
        cap = sysfs.read_int(sysfs.p(f"{BAT}/capacity"), 50) or 0
        status = sysfs.read_str(sysfs.p(f"{BAT}/status"), "") or ""
        return cap, status in ("Charging", "Full") and cap < 100

    async def _battery_loop(self) -> None:
        self._battery_wake = asyncio.Event()
        last = None
        while True:
            self._battery_wake.clear()
            cap, charging = await asyncio.to_thread(self._battery_state)
            ac = await asyncio.to_thread(sysfs.on_ac)
            rgb, mode = battery_color(cap, charging)
            eff = self.effective()
            brightness = self.effective_brightness(eff, ac)
            key = (rgb, mode, brightness)
            if self.blocked_by():
                return
            force = self._battery_force
            self._battery_force = False
            if force or key != last:
                try:
                    await asyncio.to_thread(self._show, mode, rgb, (0, 0, 0), brightness, "low")
                    last = key
                except OSError as e:
                    logger.warning("[lighting] battery display failed: %s", e)
            try:
                await asyncio.wait_for(self._battery_wake.wait(), BATTERY_POLL_S)
            except asyncio.TimeoutError:
                pass

    async def _stop_battery(self) -> None:
        await cancel_task(self._battery_task)
        self._battery_task = None
        self._battery_wake = None

    async def _on_power(self, event: Dict[str, str]) -> None:
        if not self.enabled or self.blocked_by():
            return
        eff = self.effective()
        if eff["mode"] == "battery":
            if self._battery_wake is not None:
                self._battery_wake.set()
            elif self._battery_task is None or self._battery_task.done():
                await self.reapply_if_enabled()
            return
        if eff.get("dimOnBattery") and not self._override:
            ac = await asyncio.to_thread(sysfs.on_ac)
            if ac is not None and ac != self._last_ac:
                await self.reapply_if_enabled()
                await self.notify()
