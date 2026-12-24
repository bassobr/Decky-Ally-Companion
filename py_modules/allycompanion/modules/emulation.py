"""Controller emulation: which controller the Ally presents to Steam and to games, like Handheld Daemon's
modes.

InputPlumber turns the Ally's controller into a virtual one, its "target device". Its device config
names xbox-elite, but steamos-manager switches every InputPlumber device to deck-uhid (the Steam Deck
controller) once, when the device appears (steamos-manager src/inputplumber.rs, DeckService: at its
start and on InterfacesAdded, unless the device already has exactly one deck-uhid target). It does
not watch later changes. So this module sets another target through InputPlumber's D-Bus API and sets
it again whenever the device appears anew (plugin start, resume, re-enumeration, an InputPlumber
restart), after steamos-manager did: a check after those events and every CHECK_S.

In Steam Deck mode nothing is written, unless this module had switched the device away from it
before (then it goes back once). It never fights steamos-manager over the default.

Quick Access: the Xbox and DualSense targets of InputPlumber 0.78 send Guide + A for the Ally's Quick
Access button, Steam's chord for the menu; the Steam Controller target has the button itself.

A target can die: InputPlumber 0.78's Xbox targets (uinput, xpad.rs) end their poll loop on any
error of a rumble upload or erase, as when a game exits while an upload timed out. The dead target
stays in the device's list, the controller sends nothing, and every SetTargetDevices fails ("device
no longer exists", from target_kinds_running). Only an InputPlumber restart helps, so a target that
is listed but no longer answers on D-Bus (seen twice, DEAD_RECHECK_S apart) restarts InputPlumber like
the Reconnect button does, at most MAX_RESTARTS times in RESTART_WINDOW_S; steamos-manager then
makes it a Steam Deck controller and the next check sets the mode again. Checked also after every
game start and end, where it happens.

A game profile may pick a mode for one game (set_override); when the game ends the global mode
returns.
"""
from __future__ import annotations

import asyncio
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import dbus, device, inputplumber
from ..constants import INPUTPLUMBER_BUS
from ..log import logger
from ..module import Module, cancel_task

COMPOSITE_IFACE = "org.shadowblip.Input.CompositeDevice"
TARGET_IFACE = "org.shadowblip.Input.Target"
DECK = "deck"
EXTRA = ["mouse", "keyboard"]  # what InputPlumber's own device configs pair with a gamepad target
# mode -> InputPlumber target devices (0.78)
MODES: Dict[str, List[str]] = {
    DECK: ["deck-uhid"],
    "xbox-elite": ["xbox-elite", *EXTRA],
    "xbox": ["xbox-series", *EXTRA],
    "dualsense-edge": ["ds5-edge", *EXTRA],
    "steam-controller": ["hori-steam", *EXTRA],
}
LABELS = {DECK: "Steam Deck", "xbox-elite": "Xbox Elite", "xbox": "Xbox", "dualsense-edge": "DualSense Edge",
          "steam-controller": "Steam Controller"}
KEEP = object()  # _sync: leave the stored value as it is
DEAD = object()  # _sync: a target died, InputPlumber needs a restart
CHECK_S = 10.0  # steamos-manager may turn a re-created device back into a Deck: look again this often
AFTER_EVENT_S = (2.0, 5.0, 10.0)  # after resume or a re-enumeration, when the device may be new
DEAD_RECHECK_S = 2.0  # a target listed but gone: look again before restarting (not a switch in progress)
MAX_RESTARTS = 3
RESTART_WINDOW_S = 900.0


def kind(mode: str) -> str:
    """'Xbox Elite controller', 'Steam Controller'."""
    label = LABELS.get(mode, mode)
    return label if label.endswith("Controller") else f"{label} controller"


def composite_path() -> Optional[str]:
    """The InputPlumber device of the built-in controller (never an external controller's)."""
    paths = [p for p in dbus.tree(INPUTPLUMBER_BUS) if re.fullmatch(r"/org/shadowblip/InputPlumber/CompositeDevice\d+", p)]
    for p in paths:
        name = str(dbus.try_get_property(INPUTPLUMBER_BUS, p, COMPOSITE_IFACE, "Name") or "").lower()
        if "rog" in name and "ally" in name:
            return p
    return None


def targets(path: str) -> Tuple[List[str], List[str]]:
    """(types of the targets that answer, paths of listed targets that do not)."""
    types, dead = [], []
    for t in dbus.try_get_property(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, "TargetDevices") or []:
        v = dbus.try_get_property(INPUTPLUMBER_BUS, t, TARGET_IFACE, "DeviceType")
        if v:
            types.append(str(v))
        else:
            dead.append(str(t))
    return types, dead


def target_types(path: str) -> List[str]:
    return targets(path)[0]


def set_targets(path: str, targets: List[str]) -> None:
    dbus.call(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, "SetTargetDevices", "as", len(targets), *targets)


class Emulation(Module):
    id = "emulation"
    title = "Controller emulation"
    defaults: Dict[str, Any] = {"mode": DECK, "applied": None}

    def __init__(self) -> None:
        super().__init__()
        self._override: Optional[str] = None  # a game profile's mode
        self._watch: Optional[asyncio.Task] = None
        self._after: Optional[asyncio.Task] = None
        self._last = ""  # last change, for the page
        self._restarts: List[float] = []  # monotonic times of recovery restarts
        self._gave_up = ""  # set when a target kept dying: shown instead of restarting again

    def normalize(self, cfg: Dict[str, Any]) -> None:
        if cfg.get("mode") not in MODES:
            cfg["mode"] = DECK
        applied = cfg.get("applied")
        cfg["applied"] = applied if isinstance(applied, list) and all(isinstance(t, str) for t in applied) else None

    @property
    def effective(self) -> str:
        return self._override or str(self.cfg.get("mode", DECK))

    def supported(self) -> Tuple[bool, str]:
        if not device.supported():
            return False, f"needs a ROG Xbox Ally X or ROG Ally X (board {device.board() or 'unknown'})"
        if not shutil.which("busctl") or not shutil.which("inputplumber"):
            return False, "InputPlumber not found"
        return True, ""

    def set_options(self, opts: Dict[str, Any]) -> bool:
        mode = opts.get("mode")
        if mode in MODES and mode != self.cfg.get("mode"):
            self.update_cfg({"mode": mode})
            return True
        return False

    async def set_override(self, values: Optional[Dict[str, Any]]) -> None:
        """A game profile's mode; None goes back to the global one."""
        mode = values.get("mode") if isinstance(values, dict) else None
        new = mode if mode in MODES else None
        if new != self._override:
            self._override = new
            await self.reapply_if_enabled(force=True)

    # ------------------------------------------------------------- state
    def details(self) -> Dict[str, Any]:
        path = None
        types: List[str] = []
        try:
            path = composite_path()
            types = target_types(path) if path else []
        except dbus.DBusError:
            pass
        return {"mode": self.cfg.get("mode", DECK), "override": self._override, "effective": self.effective,
                "targets": types, "wanted": MODES[self.effective], "device": path, "last": self._last,
                "modes": list(MODES)}

    def refine(self, state: str, message: str, details: Dict[str, Any]) -> Tuple[str, str]:
        if self._gave_up:
            return "error", self._gave_up
        if state == "error":
            return state, message
        if not details.get("device"):
            return "info", "InputPlumber has no device for the built-in controller"
        wanted, have = details.get("wanted") or [], details.get("targets") or []
        label = LABELS[self.effective]
        if self.effective != DECK and sorted(wanted) != sorted(have):
            return "info", f"Switching to {label}…"
        return state, f"{kind(self.effective)}{' for the running game' if self._override else ''}"

    # ------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        await self.reapply_if_enabled(force=True)
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("hid", self._on_hid)
        self._watch = asyncio.get_running_loop().create_task(self._watchdog())

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("hid", self._on_hid)
        await cancel_task(self._watch)
        await cancel_task(self._after)
        self._watch = self._after = None

    async def on_resume(self, slept_s: float) -> None:
        self._check_soon()

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        # a game's exit is where InputPlumber's Xbox targets die (see the module docstring)
        if self.effective != DECK or self.cfg.get("applied"):
            self._check_soon()

    async def _on_hid(self, event: Dict[str, str]) -> None:
        if event.get("ACTION") == "bind":
            self._check_soon()

    def _check_soon(self) -> None:
        if self._after is None or self._after.done():
            self._after = asyncio.get_running_loop().create_task(self._after_event())

    async def _after_event(self) -> None:
        for delay in AFTER_EVENT_S:
            await asyncio.sleep(delay)
            await self.reapply_if_enabled(force=True)

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(CHECK_S)
            # only while this module has something to keep up: the Deck default is steamos-manager's
            if self.effective != DECK or self.cfg.get("applied"):
                await self.reapply_if_enabled(force=True)

    async def apply(self) -> None:
        async with self._lock:
            if self.blocked_by():
                return
            applied, last = await asyncio.to_thread(self._sync, self.effective, self.cfg.get("applied"))
            if applied is DEAD:
                await self._recover(last)
                return
            self._gave_up = ""
            self._record(applied, last)

    async def _recover(self, what: str) -> None:
        """A dead target: restart InputPlumber, unless that already happened too often."""
        now = time.monotonic()
        self._restarts = [t for t in self._restarts if now - t < RESTART_WINDOW_S]
        if len(self._restarts) >= MAX_RESTARTS:
            if not self._gave_up:
                logger.error("[emulation] %s; not restarting InputPlumber again (%d restarts in %d min)", what,
                             len(self._restarts), RESTART_WINDOW_S // 60)
            self._gave_up = (f"InputPlumber's {kind(self.effective)} keeps stopping. Use Reconnect the controller, "
                             "or pick another controller type.")
            return
        self._restarts.append(now)
        logger.warning("[emulation] %s: restarting InputPlumber", what)
        ok, error = await inputplumber.restart(self.ctx.modules if self.ctx else {}, self.ctx.blocked if self.ctx else {})
        self._last = f"InputPlumber restarted: {what}" if ok else f"InputPlumber restart failed: {error}"
        if not ok:
            raise RuntimeError(f"InputPlumber restart failed: {error}")
        self._check_soon()  # steamos-manager turns the new device into a Steam Deck controller first

    def _record(self, applied: Any, last: str) -> None:
        """On the event loop: settings are saved there."""
        if applied is not KEEP and applied != self.cfg.get("applied"):
            self.update_cfg({"applied": applied})
        if last:
            self._last = last
            logger.info("[emulation] %s", last)

    @staticmethod
    def _sync(mode: str, applied: Optional[List[str]]) -> Tuple[Any, str]:
        """Bring InputPlumber in line (worker thread); returns (applied to store, KEEP or DEAD, what
        changed or which target is dead)."""
        path = composite_path()
        if path is None:
            return KEEP, ""
        if mode == DECK and not applied:
            return KEEP, ""  # the default is steamos-manager's: never written, not even repaired, here
        have, dead = targets(path)
        if dead:
            time.sleep(DEAD_RECHECK_S)
            have, dead = targets(path)
            if dead:
                return DEAD, f"{path}: target {', '.join(dead)} stopped (still listed: {have})"
        if mode == DECK:
            if not applied:
                return KEEP, ""  # the default is steamos-manager's: never written here
            if sorted(have) != sorted(MODES[DECK]):
                set_targets(path, MODES[DECK])
                return None, f"{path}: back to the Steam Deck controller"
            return None, ""
        wanted = MODES[mode]
        if sorted(have) == sorted(wanted):
            return wanted, ""
        set_targets(path, wanted)
        return wanted, f"{path}: {have} -> {wanted} ({mode})"

    async def revert(self) -> None:
        """Back to the Deck controller if this module switched it away."""
        if not self.cfg.get("applied") or self.blocked_by():
            return
        async with self._lock:
            applied, last = await asyncio.to_thread(self._sync, DECK, self.cfg.get("applied"))
            if applied is DEAD:  # a restart brings the Steam Deck controller back by itself
                applied, last = None, f"{last}; InputPlumber restarted"
                await inputplumber.restart(self.ctx.modules if self.ctx else {}, self.ctx.blocked if self.ctx else {})
            self._record(applied, last or "back to the Steam Deck controller")

    async def uninstall(self) -> None:
        await self.revert()
