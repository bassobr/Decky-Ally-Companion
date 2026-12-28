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
Access button, Steam's chord for the menu; the Steam Controller target has the button itself. The
Ally reports a short press of that button as a pulse (press and release at once), and 0.78's Xbox
target (xpad.rs) schedules A for press + 160 ms and its release for release + 160 ms, so A lasts 0-8 ms
and Steam misses it whenever both land in one 8 ms poll: about every second press opened Steam's main
menu instead (fixed upstream in 0.79.1, issues #657 and #661). InputPlumber sends a profile mapping
with several target events as a chord, 80 ms apart, and holds the release back past it, which Steam
reads reliably. So in the Xbox modes, with InputPlumber older than QAM_FIXED_IN, this module loads the
device's current Default profile with one mapping added, QuickAccess -> Guide + South, named
PROFILE_NAME; it puts InputPlumber's default profile back in the other modes and on revert. A profile
someone else loaded is left alone.

A target can die. InputPlumber 0.78's Xbox targets (uinput, xpad.rs) end their poll loop when
UI_BEGIN_FF_UPLOAD or UI_BEGIN_FF_ERASE fails (`process_ff_upload(..)?`). That happens whenever a
rumble request is already gone when InputPlumber reads it: SteamOS's uinput waits for the answer
with wait_for_completion_interruptible_timeout, so a requesting thread that gets a signal abandons
its request at once and the kernel answers InputPlumber's BEGIN with EINVAL. A game without Steam
Input opens the Xbox target itself (Proton's winedevice.exe); when the game ends, winedevice.exe is
killed, closing the device erases its rumble effect, and that erase request is abandoned while
queued (traced with kprobes after Mafia III: erase submitted, -ERESTARTSYS after 3 us, InputPlumber's
BEGIN_FF_ERASE 7 ms later returns -22). The dead target stays in the device's list, the controller
sends nothing, and every SetTargetDevices fails ("device no longer exists", from
target_kinds_running).

Recovery: the target's uinput device disappears with it, so a removed virtual input device makes
the module look within QUICK_S. A target listed but gone from the bus (seen twice, DEAD_RECHECK_S
apart) is replaced through InputPlumber's manager: CreateTargetDevice gives the lowest free path
number of its class, and AttachTargetDevice stores the new target under that path in the device's
list, which overwrites the dead entry when the numbers match. They match because this module stops
the old gamepad target before it starts a new one (switch), so its gamepad target holds the lowest
number. If the new target lands elsewhere, or anything fails, InputPlumber is restarted like the
Reconnect button does, at most MAX_RESTARTS times in RESTART_WINDOW_S; steamos-manager then makes it
a Steam Deck controller and the next check sets the mode again.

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
from ..constants import INPUTPLUMBER_BUS, INPUTPLUMBER_MANAGER
from ..log import logger
from ..module import Module, cancel_task

COMPOSITE_IFACE = "org.shadowblip.Input.CompositeDevice"
TARGET_IFACE = "org.shadowblip.Input.Target"
MANAGER_IFACE = "org.shadowblip.InputManager"
TARGET_PATH = re.compile(r"/org/shadowblip/InputPlumber/devices/target/[a-z_]+\d+")
DECK = "deck"
EXTRA = ["mouse", "keyboard"]  # what InputPlumber's own device configs pair with a gamepad target
# mode -> InputPlumber target devices (0.78); the gamepad target comes first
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
DEAD = object()  # _sync: a target died and was not replaced, InputPlumber needs a restart
CHECK_S = 10.0  # steamos-manager may turn a re-created device back into a Deck: look again this often
AFTER_EVENT_S = (2.0, 5.0, 10.0)  # after resume or a re-enumeration, when the device may be new
QUICK_S = 0.3  # after a virtual input device went away: let InputPlumber's lists settle, then look
DEAD_RECHECK_S = 0.5  # a target listed but gone: look again first (a switch in progress drops it)
GONE_WAIT_S = 2.0  # switch: how long the old gamepad target may take to leave the bus
GONE_SETTLE_S = 0.2  # ... and then for InputPlumber's manager to free its path
MAX_RESTARTS = 3
MAX_REPLACEMENTS = 10
RESTART_WINDOW_S = 900.0
# Quick Access chord fix (see the module docstring)
PROFILE_NAME = "Ally Companion"
DEFAULT_PROFILE = "/usr/share/inputplumber/profiles/default.yaml"
QAM_FIX_TARGETS = {"xbox-elite", "xbox-series"}  # targets built on xpad.rs
QAM_FIXED_IN = (0, 79, 1)
QAM_MAPPING = """- name: QuickAccess
  source_event:
    gamepad:
      button: QuickAccess
  target_events:
  - gamepad:
      button: Guide
  - gamepad:
      button: South
"""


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


def listing(path: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    """([(target path, type)] of the targets that answer, paths of listed targets that do not)."""
    live, dead = [], []
    for t in dbus.try_get_property(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, "TargetDevices") or []:
        v = dbus.try_get_property(INPUTPLUMBER_BUS, t, TARGET_IFACE, "DeviceType")
        if v:
            live.append((str(t), str(v)))
        else:
            dead.append(str(t))
    return live, dead


def targets(path: str) -> Tuple[List[str], List[str]]:
    """(types of the targets that answer, paths of listed targets that do not)."""
    live, dead = listing(path)
    return [t for _, t in live], dead


def target_types(path: str) -> List[str]:
    return targets(path)[0]


def set_targets(path: str, targets: List[str]) -> None:
    dbus.call(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, "SetTargetDevices", "as", len(targets), *targets)


def manager(method: str, signature: str, *args: Any) -> Any:
    return dbus.call(INPUTPLUMBER_BUS, INPUTPLUMBER_MANAGER, MANAGER_IFACE, method, signature, *args)


def switch(path: str, wanted: List[str]) -> None:
    """SetTargetDevices; when the gamepad target changes, the old one is stopped first. InputPlumber
    starts new targets before it stops old ones, so in one step the new gamepad would take the next
    path number and a later replacement (replace_dead) the freed lower one, beside the dead entry."""
    live, _ = listing(path)
    old = [p for p, t in live if t not in wanted and t not in EXTRA]
    if old and wanted[0] not in (t for _, t in live):
        set_targets(path, [t for t in wanted if t in EXTRA])
        deadline = time.monotonic() + GONE_WAIT_S
        while any(dbus.try_get_property(INPUTPLUMBER_BUS, p, TARGET_IFACE, "DeviceType") for p in old):
            if time.monotonic() > deadline:
                break
            time.sleep(0.05)
        time.sleep(GONE_SETTLE_S)
    set_targets(path, wanted)


def replace_dead(path: str, dead: List[str], have: List[str], wanted: List[str]) -> Tuple[bool, str]:
    """Start the one missing target anew on the dead one's path and attach it (worker thread).
    Returns (replaced, what happened)."""
    missing = [t for t in wanted if t not in have]
    if len(dead) != 1 or len(missing) != 1:
        return False, f"{len(dead)} stopped, missing {missing}"
    try:
        new = str(manager("CreateTargetDevice", "s", missing[0]))
        if not TARGET_PATH.fullmatch(new):
            return False, f"CreateTargetDevice returned {new!r}"
        if new != dead[0]:
            manager("StopTargetDevice", "s", new)
            return False, f"its replacement got {new}"
    except dbus.DBusError as e:
        return False, f"replacing it failed: {e}"
    try:
        manager("AttachTargetDevice", "ss", new, path)
    except dbus.DBusError as e:
        try:
            manager("StopTargetDevice", "s", new)  # not left running beside the restart
        except dbus.DBusError:
            pass
        return False, f"attaching its replacement failed: {e}"
    now, gone = targets(path)
    if gone or sorted(now) != sorted(wanted):
        return False, f"after replacing it: {now}, stopped {gone}"
    return True, f"{path}: replaced the stopped {missing[0]} target ({new})"


def version_tuple(text: Any) -> Optional[Tuple[int, ...]]:
    m = re.match(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?", str(text or ""))
    return tuple(int(x or 0) for x in m.groups()) if m else None


def needs_qam_fix(mode: str) -> bool:
    """Whether the mode's gamepad target loses the Quick Access chord's A (worker thread)."""
    if mode == DECK or MODES[mode][0] not in QAM_FIX_TARGETS:
        return False
    v = version_tuple(dbus.try_get_property(INPUTPLUMBER_BUS, INPUTPLUMBER_MANAGER, MANAGER_IFACE, "Version"))
    return v is not None and v < QAM_FIXED_IN


def with_qam_mapping(yaml: str) -> Optional[str]:
    """The Default profile's YAML renamed to PROFILE_NAME, with the Quick Access chord added; None when
    it is not InputPlumber's Default profile or maps Quick Access already."""
    if not re.search(r"^name: Default\s*$", yaml, re.M) or re.search(r"^\s*button: QuickAccess\s*$", yaml, re.M):
        return None
    renamed = re.sub(r"^name: Default\s*$", f"name: {PROFILE_NAME}", yaml, count=1, flags=re.M)
    lines = renamed.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if re.fullmatch(r"mapping:\s*", ln))
    except StopIteration:
        return None
    # insert at the end of the mapping block, matching its item indentation
    indent: Optional[str] = None
    end = start + 1
    while end < len(lines):
        ln = lines[end]
        if ln and not ln[0].isspace() and not ln.startswith(("-", "#")):
            break
        if indent is None:
            m = re.match(r"^([ \t]*)- ", ln)
            if m:
                indent = m.group(1)
        end += 1
    prefix = indent or ""
    lines[end:end] = [prefix + ln for ln in QAM_MAPPING.splitlines()]
    return "\n".join(lines) + "\n"


def sync_profile(path: str, want_fix: bool) -> str:
    """Load or remove the Quick Access chord profile (worker thread); returns what changed."""
    name = dbus.try_get_property(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, "ProfileName")
    try:
        if want_fix:
            if name != "Default":
                return ""  # ours already, or someone else's: theirs stays
            yaml = with_qam_mapping(str(dbus.call(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, "GetProfileYaml") or ""))
            if yaml is None:
                return ""
            dbus.call(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, "LoadProfileFromYaml", "s", yaml)
            return f"{path}: Quick Access sends Guide + A as a timed chord (profile {PROFILE_NAME})"
        if name == PROFILE_NAME:
            dbus.call(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, "LoadProfilePath", "s", DEFAULT_PROFILE)
            return f"{path}: InputPlumber's default profile again"
    except dbus.DBusError as e:
        logger.warning("[emulation] profile update failed on %s: %s", path, e)
    return ""


def virtual_input_removed(event: Dict[str, str]) -> bool:
    """A uevent for a uinput device going away, as when an InputPlumber target dies."""
    return event.get("ACTION") == "remove" and bool(
        re.fullmatch(r"/devices/virtual/input/input\d+", event.get("DEVPATH", "")))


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
        self._replaced: List[float] = []  # monotonic times of dead targets replaced
        self._quick: Optional[asyncio.Task] = None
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
            self.ctx.uevent.subscribe("input", self._on_input)
        self._watch = asyncio.get_running_loop().create_task(self._watchdog())

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("hid", self._on_hid)
            self.ctx.uevent.unsubscribe("input", self._on_input)
        await cancel_task(self._watch)
        await cancel_task(self._after)
        await cancel_task(self._quick)
        self._watch = self._after = self._quick = None

    def reset_recovery(self) -> None:
        """Reset dead-target recovery budget after a manual Reconnect."""
        self._restarts.clear()
        self._replacements.clear()
        self._gave_up = False

    async def on_resume(self, slept_s: float) -> None:
        if self.effective != DECK or self.cfg.get("applied"):
            self._check_soon()

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        # a game's exit is where InputPlumber's Xbox targets die (see the module docstring)
        if self.effective != DECK or self.cfg.get("applied"):
            self._check_soon()

    async def _on_hid(self, event: Dict[str, str]) -> None:
        if event.get("ACTION") == "bind" and (self.effective != DECK or self.cfg.get("applied")):
            self._check_soon()

    async def _on_input(self, event: Dict[str, str]) -> None:
        # a dead target's uinput device goes away with it; Steam Deck mode is steamos-manager's
        if self.effective != DECK and virtual_input_removed(event):
            self._check_quick()

    def _check_quick(self) -> None:
        if self._quick is None or self._quick.done():
            self._quick = asyncio.get_running_loop().create_task(self._quick_check())

    async def _quick_check(self) -> None:
        await asyncio.sleep(QUICK_S)
        await self.reapply_if_enabled(force=True)

    def _check_soon(self) -> None:
        if self._after is None or self._after.done():
            self._after = asyncio.get_running_loop().create_task(self._after_event())

    async def _after_event(self) -> None:
        waited = 0.0
        for at in AFTER_EVENT_S:
            await asyncio.sleep(max(0.0, at - waited))
            waited = at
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
            now = time.monotonic()
            self._replaced = [t for t in self._replaced if now - t < RESTART_WINDOW_S]
            may_replace = len(self._replaced) < MAX_REPLACEMENTS
            applied, last, replaced = await asyncio.to_thread(self._sync, self.effective, self.cfg.get("applied"),
                                                              may_replace)
            if replaced:
                self._replaced.append(now)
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
    def _sync(mode: str, applied: Optional[List[str]], may_replace: bool = True) -> Tuple[Any, str, bool]:
        """Bring InputPlumber in line (worker thread); returns (applied to store, KEEP or DEAD; what
        changed or which target is dead; whether a dead target was replaced)."""
        path = composite_path()
        if path is None:
            return KEEP, "", False
        if mode == DECK and not applied:
            # the default is steamos-manager's: never written, not even repaired, here; only a profile of ours goes
            return KEEP, sync_profile(path, False), False
        have, dead = targets(path)
        if dead:
            time.sleep(DEAD_RECHECK_S)
            have, dead = targets(path)
            if dead:
                what = f"{path}: target {', '.join(dead)} stopped (still listed: {have})"
                if mode == DECK:
                    return DEAD, what, False
                if not may_replace:
                    return DEAD, f"{what}; replaced {MAX_REPLACEMENTS} times already", False
                ok, how = replace_dead(path, dead, have, MODES[mode])
                if ok:
                    return MODES[mode], how, True
                return DEAD, f"{what}; {how}", False
        if mode == DECK:
            profile = sync_profile(path, False)
            if sorted(have) != sorted(MODES[DECK]):
                set_targets(path, MODES[DECK])
                return None, f"{path}: back to the Steam Deck controller", False
            return None, profile, False
        wanted = MODES[mode]
        changes = []
        if sorted(have) != sorted(wanted):
            switch(path, wanted)
            changes.append(f"{path}: {have} -> {wanted} ({mode})")
        profile = sync_profile(path, needs_qam_fix(mode))
        if profile:
            changes.append(profile)
        return wanted, "; ".join(changes), False

    async def release(self, by: str) -> None:
        """Another plugin drives controller emulation: remove only our Quick Access profile if loaded;
        leave the target devices to that plugin."""
        async with self._lock:
            def _drop_profile() -> str:
                path = composite_path()
                return sync_profile(path, False) if path else ""

            changed = await asyncio.to_thread(_drop_profile)
            if changed:
                logger.info("[emulation] %s drives controller emulation: %s", by, changed)

    async def revert(self) -> None:
        """Back to the Deck controller if this module switched it away (or remove our profile)."""
        async with self._lock:
            if self.blocked_by():
                return
            applied_cfg = self.cfg.get("applied")
            applied, last, _ = await asyncio.to_thread(self._sync, DECK, applied_cfg)
            if applied is DEAD:  # a restart brings the Steam Deck controller back by itself
                applied, last = None, f"{last}; InputPlumber restarted"
                await inputplumber.restart(self.ctx.modules if self.ctx else {}, self.ctx.blocked if self.ctx else {})
            if applied_cfg or last:
                self._record(applied, last or "back to the Steam Deck controller")

    async def uninstall(self) -> None:
        await self.revert()
