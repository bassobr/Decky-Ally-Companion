"""Vibration: grip-motor intensity, Enhanced Vibration and the rumble packet filter.

Ported from the Vibration Fix of Ally Fix (https://github.com/lonsdaleite/Ally-Fix, MIT).

The MCU takes intensity as 0..100 per motor (firmware default 100/100) via `5A D1 06`. The
driver's sysfs attribute rejects values above 64 and forwards its copy to the MCU on write, so
the sysfs mirror is written first and the real value goes out last. The controller resets during
suspend (and loses intensity and Enhanced Vibration), at an unpredictable moment after resume,
so after resume and re-enumeration the settings are re-sent as a spaced series.

Enhanced Vibration (Armoury Crate's "Xbox-recommended waveform", `5A D1 1F`) is independent of the
intensity switch. While it is on, a HID-BPF program caps the driver's rumble magnitudes at the
MCU's 100 (the driver sends up to 127, which rattles). "Mirror to triggers" (Xbox Ally X only)
copies grip rumble onto the impulse triggers through the same program.

Another plugin may drive the grip strength (STRENGTH) or the trigger rumble (TRIGGERS) alone; the
module then leaves that part to it and keeps the rest. Enhanced Vibration goes with the module.
"""
from __future__ import annotations

import asyncio
import fcntl
import glob
import math
import os
import struct
import time
from typing import Any, Dict, Optional, Tuple

from .. import ally_hid, device, hidbpf, sysfs
from ..log import logger
from ..module import Module, cancel_task

MAX_INTENSITY = 100
SYSFS_MAX = 64  # kernel store handler limit
FACTORY = (MAX_INTENSITY, MAX_INTENSITY)
REBIND_DELAYS_S = (1.0, 2.0, 3.0, 4.0, 5.0)  # cumulative ~1/3/6/10/15 s after the trigger

CMD_SET_INTENSITY = 0x06
CMD_SET_ENHANCED = 0x1F
STRENGTH = "strength"  # parts another plugin may drive (conflicts.py)
TRIGGERS = "triggers"

EVIOCGBIT_FF = 0x80204535
EVIOCSFF = 0x40304580
EVIOCRMFF = 0x40044581
EV_FF = 0x15
FF_RUMBLE = 0x50
ASUS_VENDOR = ":0B05:"


def clamp(v: Any, lo: int = 0, hi: int = MAX_INTENSITY) -> int:
    if isinstance(v, bool):
        return lo
    try:
        x = float(v)
    except (TypeError, ValueError):
        return lo
    if not math.isfinite(x):
        return lo
    return max(lo, min(hi, int(x)))


def find_ff_device() -> Optional[str]:
    """An evdev node with FF_RUMBLE, preferring the ASUS gamepad."""
    candidates = []
    for path in sorted(glob.glob("/dev/input/event*")):
        try:
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            buf = bytearray(32)
            fcntl.ioctl(fd, EVIOCGBIT_FF, buf)
            if not (buf[FF_RUMBLE // 8] >> (FF_RUMBLE % 8)) & 1:
                continue
        except OSError:
            continue
        finally:
            os.close(fd)
        name = sysfs.read_str(f"/sys/class/input/{os.path.basename(path)}/device/name", "") or ""
        score = 2 if ("ASUS" in name.upper() or "ALLY" in name.upper()) else 1
        candidates.append((score, path))
    return sorted(candidates, reverse=True)[0][1] if candidates else None


def gamepad_hid_id() -> Optional[int]:
    """Numeric hid id of the interface owning the FF evdev node (`0003:0B05:1B4C.0006` -> 6)."""
    ev = find_ff_device()
    if ev is None:
        return None
    name = os.path.basename(os.path.realpath(f"/sys/class/input/{os.path.basename(ev)}/device/device"))
    if ASUS_VENDOR not in name.upper():
        return None  # a virtual pad (uhid) would take the attach and filter nothing
    try:
        return int(name.rsplit(".", 1)[1], 16)
    except (IndexError, ValueError):
        return None


class Vibration(Module):
    id = "vibration"
    title = "Vibration"
    toggle = True
    defaults = {"enabled": False, "left": 50, "right": 50, "linked": True, "enhanced": False, "mirror_triggers": False}

    def __init__(self) -> None:
        super().__init__()
        self._rebind_task: Optional[asyncio.Task] = None
        self._hw: Optional[Tuple[int, int]] = None  # last value sent to the MCU
        self._ff: Optional[hidbpf.FfFilter] = None
        self._ff_error = ""
        self._ff_stale = False  # the hid device was re-created; re-attach even if the id repeats
        self._next_ff_flags: Optional[int] = None
        self._override: Optional[Tuple[int, int]] = None  # per-game strength (profiles module)

    # ------------------------------------------------------------- options
    def normalize(self, cfg: Dict[str, Any]) -> None:
        for k in ("left", "right"):
            cfg[k] = clamp(cfg.get(k, 50))

    @property
    def intensity(self) -> Tuple[int, int]:
        if self._override is not None:
            return self._override
        return clamp(self.cfg.get("left", 50)), clamp(self.cfg.get("right", 50))

    async def set_override(self, values: Optional[Dict[str, Any]]) -> None:
        """Per-game strength from the profiles module; None goes back to the setting."""
        values = values if isinstance(values, dict) else None
        new = (clamp(values.get("left", 50)), clamp(values.get("right", values.get("left", 50)))) if values else None
        if new != self._override:
            self._override = new
            await self.reapply_if_enabled()

    @property
    def enhanced(self) -> bool:
        return bool(self.cfg.get("enhanced")) and device.has_enhanced_vibration()

    @property
    def mirror_triggers(self) -> bool:
        return bool(self.cfg.get("mirror_triggers")) and device.has_impulse_triggers()

    async def set_enabled(self, on: bool) -> None:
        self.check_feature(STRENGTH)  # the switch is the strength's
        await super().set_enabled(on)

    async def change_options(self, opts: Dict[str, Any]) -> None:
        self.check_feature(STRENGTH)
        await super().change_options(opts)

    def set_options(self, opts: Dict[str, Any]) -> bool:
        values: Dict[str, Any] = {}
        if "linked" in opts:
            values["linked"] = bool(opts["linked"])
        for k in ("left", "right"):
            if k in opts:
                values[k] = clamp(opts[k])
        if values.get("linked", self.cfg.get("linked", True)):
            if "left" in values:
                values["right"] = values["left"]
            elif "right" in values:
                values["left"] = values["right"]
            elif values.get("linked") is True:
                values["right"] = clamp(self.cfg.get("left", 50))
        if values:
            self.update_cfg(values)
        return bool(values)

    def actions(self):
        return {"set_enhanced": self.set_enhanced, "set_mirror": self.set_mirror, "test": self.test}

    # ------------------------------------------------------------- module interface
    def supported(self) -> Tuple[bool, str]:
        if ally_hid.attr("vibration_intensity") is None:
            return False, "hid_asus_ally driver not found"
        return True, ""

    def is_applied(self) -> bool:
        return self._read_hw() == self.intensity

    async def apply(self) -> None:
        if self.blocked_by(STRENGTH):
            return
        await asyncio.to_thread(self._write_hw, *self.intensity)
        logger.info("[vibration] intensity %d/%d", *self.intensity)

    async def revert(self) -> None:
        if self.blocked_by(STRENGTH):
            return
        await asyncio.to_thread(self._write_hw, *FACTORY)
        logger.info("[vibration] intensity back to factory %d/%d", *FACTORY)

    def details(self) -> Dict[str, Any]:
        hw = self._read_hw()
        ff = self._ff
        return {
            "left": clamp(self.cfg.get("left", 50)), "right": clamp(self.cfg.get("right", 50)),
            "linked": bool(self.cfg.get("linked", True)), "override": list(self._override) if self._override else None,
            "enhanced": self.enhanced, "enhancedSupported": device.has_enhanced_vibration(),
            "mirrorTriggers": self.mirror_triggers, "mirrorSupported": device.has_impulse_triggers(),
            "hw": list(hw) if hw else None,
            "ffFilter": hidbpf.flags_name(ff.flags) if ff else "off",
            "ffError": self._ff_error,
        }

    async def start(self) -> None:
        await self.reapply_if_enabled()
        await self._resend_enhanced_async()
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("hid", self._on_hid_event)
        await self._sync_ff_filter_async()

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("hid", self._on_hid_event)
        await cancel_task(self._rebind_task)
        self._rebind_task = None
        async with self._lock:
            await asyncio.to_thread(self._close_ff)

    async def release(self, by: str) -> None:
        async with self._lock:
            await asyncio.to_thread(self._close_ff)  # the packet filter is this plugin's; intensity and the flag are the MCU's

    async def on_conflicts_changed(self) -> None:
        await self._sync_ff_filter_async()  # the trigger mirror goes or comes back
        await self.reapply_if_enabled()  # the strength, if it became free again

    async def on_resume(self, slept_s: float) -> None:
        if self._wants_controller():
            self._hw = None
            self._schedule_rebind("resume")

    async def uninstall(self) -> None:
        try:
            await super().uninstall()
            # The flag lives in the controller; without the plugin nothing could turn it off.
            if self.cfg.get("enhanced") and device.has_enhanced_vibration():
                await asyncio.to_thread(ally_hid.send_xpad, CMD_SET_ENHANCED, b"\x00")
        except OSError as e:
            logger.warning("[vibration] uninstall cleanup skipped (controller unavailable): %s", e)
        finally:
            self._close_ff()

    # ------------------------------------------------------------- actions
    async def set_enhanced(self, on: bool) -> None:
        if not device.has_enhanced_vibration():
            raise RuntimeError("Enhanced Vibration is not available on this device")
        confirmed = await asyncio.to_thread(ally_hid.send_xpad, CMD_SET_ENHANCED, bytes([1 if on else 0]))
        self.update_cfg({"enhanced": bool(on)})
        logger.info("[vibration] enhanced %s%s", "on" if on else "off", "" if confirmed else " (echo unconfirmed)")
        await self._sync_ff_filter_async()

    async def set_mirror(self, on: bool) -> None:
        self.check_feature(TRIGGERS)
        if not device.has_impulse_triggers():
            raise RuntimeError("Trigger rumble needs a ROG Xbox Ally X")
        self.update_cfg({"mirror_triggers": bool(on)})
        await self._sync_ff_filter_async()
        if on and self._ff_error:
            error = self._ff_error
            self.update_cfg({"mirror_triggers": False})
            await self._sync_ff_filter_async()
            raise OSError(error)

    async def test(self, duration_ms: int = 500, side: str = "both") -> None:
        """A short FF_RUMBLE so the current intensity can be felt. 0xC800 goes out as magnitude
        100, the MCU's full scale; 0xFFFF would be sent as 127 and buzz with Enhanced Vibration.
        `side`: 'both', 'left' (strong/low-freq grip motor) or 'right' (weak/high-freq grip motor)."""
        if side not in ("both", "left", "right"):
            raise ValueError(f"unknown vibration test side {side!r}")
        duration = clamp(duration_ms, 100, 2000)
        strong = 100 * 512 if side in ("both", "left") else 0
        weak = 100 * 512 if side in ("both", "right") else 0

        def _ev(effect_id: int, value: int) -> bytes:
            t = time.time()
            return struct.pack("<qqHHi", int(t), int((t % 1) * 1e6), EV_FF, effect_id, value)

        def _start() -> Tuple[int, int]:
            ff_path = find_ff_device()
            if ff_path is None:
                raise OSError("no rumble-capable input device found")
            fd = os.open(ff_path, os.O_RDWR | getattr(os, "O_CLOEXEC", 0))
            try:
                effect = bytearray(struct.pack("<HhHHHHHxxHH28x", FF_RUMBLE, -1, 0, 0, 0, duration, 0, strong, weak))
                fcntl.ioctl(fd, EVIOCSFF, effect)
                effect_id = struct.unpack_from("<h", effect, 2)[0]
                os.write(fd, _ev(effect_id, 1))
                return fd, effect_id
            except BaseException:
                os.close(fd)
                raise

        def _finish(fd: int, effect_id: int) -> None:
            try:
                try:
                    os.write(fd, _ev(effect_id, 0))
                    fcntl.ioctl(fd, EVIOCRMFF, effect_id)  # takes the id by value
                except OSError:
                    pass
            finally:
                os.close(fd)

        fd, effect_id = await asyncio.to_thread(_start)
        try:
            await asyncio.sleep(duration / 1000.0)
        finally:
            await asyncio.to_thread(_finish, fd, effect_id)

    # ------------------------------------------------------------- hardware
    def _read_hw(self) -> Optional[Tuple[int, int]]:
        if self._hw is not None:
            return self._hw
        path = ally_hid.attr("vibration_intensity")
        raw = sysfs.read_str(path) if path else None
        try:
            left, right = (int(x) for x in (raw or "").split()[:2])
            return left, right
        except ValueError:
            return None

    def _write_hw(self, left: int, right: int) -> None:
        path = ally_hid.attr("vibration_intensity")
        if path is None:
            raise OSError("vibration_intensity attribute not found")
        try:
            sysfs.write_str(path, f"{left} {right}\n")
        except OSError:
            sysfs.try_write(path, "%d %d\n" % (min(left, SYSFS_MAX), min(right, SYSFS_MAX)), "[vibration]")
        confirmed = ally_hid.send_xpad(CMD_SET_INTENSITY, bytes([left, right]))
        self._hw = (left, right)
        if not confirmed:
            logger.warning("[vibration] intensity %d/%d sent, echo unconfirmed", left, right)

    def _resend_enhanced(self) -> None:
        if not self.enhanced or not self.supported()[0] or self.blocked_by():
            return
        try:
            if not ally_hid.send_xpad(CMD_SET_ENHANCED, b"\x01"):
                logger.warning("[vibration] enhanced re-send, echo unconfirmed")
        except OSError as e:
            logger.warning("[vibration] enhanced re-send failed: %s", e)

    def _wants_controller(self) -> bool:
        return self.enabled or self.enhanced or self.mirror_triggers

    # ------------------------------------------------------------- FF packet filter
    def _ff_flags(self) -> int:
        if self.blocked_by():
            return 0
        mirror = self.mirror_triggers and not self.blocked_by(TRIGGERS)
        return (hidbpf.FLAG_CLAMP if self.enhanced else 0) | (hidbpf.FLAG_MIRROR if mirror else 0)

    async def _resend_enhanced_async(self) -> None:
        if not self.enhanced or not self.supported()[0] or self.blocked_by():
            return
        await asyncio.to_thread(self._resend_enhanced)

    async def _sync_ff_filter_async(self, force: bool = False) -> None:
        flags = self._ff_flags()
        async with self._lock:
            self._next_ff_flags = flags
            try:
                await asyncio.to_thread(self._sync_ff_filter, force)
            finally:
                self._next_ff_flags = None

    def _sync_ff_filter(self, force: bool = False) -> None:
        flags = self._ff_flags() if self._next_ff_flags is None else self._next_ff_flags
        hid_id = gamepad_hid_id() if flags else None
        cur = self._ff
        force = force or self._ff_stale
        if cur is not None and not force and cur.flags == flags and cur.hid_id == hid_id:
            return
        self._close_ff()
        if not flags:
            self._ff_stale = False
            self._ff_error = ""
            return
        if hid_id is None:
            self._ff_error = "gamepad hid device not found"
            return
        try:
            self._ff = hidbpf.attach(hid_id, flags)
        except Exception as e:  # noqa: BLE001
            self._ff_error = f"rumble filter not loaded: {e}"
            logger.warning("[vibration] %s", self._ff_error)
            return
        self._ff_stale = False
        self._ff_error = ""
        logger.info("[vibration] rumble filter on hid %d (%s)", hid_id, hidbpf.flags_name(flags))

    def _close_ff(self) -> None:
        if self._ff is not None:
            self._ff.close()
            self._ff = None

    # ------------------------------------------------------------- re-enumeration and resume
    async def _on_hid_event(self, event: Dict[str, str]) -> None:
        if not self._wants_controller() or event.get("ACTION") not in ("add", "bind"):
            return
        if "asus" not in event.get("DRIVER", "").lower() and "0B05" not in event.get("HID_ID", "").upper():
            return
        self._hw = None
        self._ff_stale = True
        self._schedule_rebind(f"hid {event.get('ACTION')}")

    def _schedule_rebind(self, reason: str) -> None:
        if self._rebind_task is None or self._rebind_task.done():
            self._rebind_task = asyncio.get_running_loop().create_task(self._rebind(reason))

    async def _rebind(self, reason: str) -> None:
        sent = failed = 0
        error = ""
        for delay in REBIND_DELAYS_S:
            await asyncio.sleep(delay)
            if not self._wants_controller() or self.blocked_by():
                return
            await self._sync_ff_filter_async()
            strength = self.enabled and not self.blocked_by(STRENGTH)
            if not (strength or self.enhanced):
                continue
            try:
                if strength:
                    await asyncio.to_thread(self._write_hw, *self.intensity)
                if self.enhanced:
                    await asyncio.to_thread(ally_hid.send_xpad, CMD_SET_ENHANCED, b"\x01")
                sent += 1
            except OSError as e:  # the first tries often come while the driver is still probing
                failed += 1
                error = str(e)
        if sent:
            self.last_error = ""
            logger.info("[vibration] re-applied after %s (%d/%d sends ok)", reason, sent, sent + failed)
        elif failed:
            self.last_error = f"could not re-apply vibration settings after {reason}: {error}"
            logger.warning("[vibration] %s", self.last_error)
        await self.notify()
