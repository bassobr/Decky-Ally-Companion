"""Builds the modules, binds their settings sections and fans out lifecycle events.

A module whose hardware is not there when the plugin starts is started as soon as it appears. On the
ROG Ally X the controller re-enumerates about 6.5 s after boot (the driver removes and re-creates
the LED rings and gamepad attributes), and Decky may start the backend in exactly that gap.
The cue is the driver's bind: hid_asus_ally creates the rings early in its probe and the interface
to the controller's MCU about 1.6 s later, at the end.

Other plugins that drive the same hardware (conflicts.py) are looked for at the start, every
CONFLICT_POLL_S and whenever a module asks before a background write. A module another plugin takes
over is stopped and releases what is its own; one that becomes free again is started, which applies
its settings. When this plugin is uninstalled, a module another plugin drives only releases.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Set, Type

from . import conflicts, settings as settings_mod
from .log import logger
from .module import Context, Module, spawn

LATE_SUBSYSTEMS = ("hid",)  # bind uevents after which a module may have become supported
LATE_SETTLE_S = 1.5  # the controller's other interfaces bind within a moment
LATE_CHECKS_S = (10.0, 30.0, 60.0)  # without uevents too
CONFLICT_POLL_S = 2.0  # one scandir of ~/homebrew/plugins; plugin.json files only when it changed


class Registry:
    def __init__(self, classes: List[Type[Module]]) -> None:
        self.modules: Dict[str, Module] = {}
        for cls in classes:
            m = cls()
            if not m.id or m.id in self.modules:
                raise ValueError(f"module id missing or duplicate: {cls.__name__}")
            self.modules[m.id] = m
        self.ctx: Optional[Context] = None
        self.blocked: Dict[str, str] = {}  # feature -> plugin that drives it (conflicts.blocked())
        self._settled: Dict[str, str] = {}  # the table the modules were last brought in line with
        self._conflict_lock: Optional[asyncio.Lock] = None
        self.started: Set[str] = set()  # modules whose start() ran
        self._late: Optional[asyncio.Task] = None
        self._late_again = False

    def defaults(self) -> Dict[str, Dict[str, Any]]:
        return {mid: dict(m.defaults) for mid, m in self.modules.items()}

    def bind(self, settings: Dict[str, Any], ctx: Context) -> None:
        self.ctx = ctx
        ctx.settings = settings
        ctx.modules = self.modules
        ctx.blocked = self.blocked
        ctx.check_conflicts = self.check_conflicts
        for mid, m in self.modules.items():
            # typed against the defaults, then checked by the module (imports from predecessors too)
            section = settings_mod.merge(dict(m.defaults), settings["modules"].get(mid))
            m.normalize(section)
            settings["modules"][mid] = section
            m.bind(section, ctx)

    def get(self, mid: str) -> Module:
        if mid not in self.modules:
            raise KeyError(f"unknown module {mid!r}")
        return self.modules[mid]

    def refresh_blocked(self) -> None:
        self.set_blocked(conflicts.blocked())

    def set_blocked(self, blocked: Dict[str, str]) -> None:
        """Replaced, not edited, so a reader never sees a half-updated table."""
        self.blocked = dict(blocked)
        if self.ctx:
            self.ctx.blocked = self.blocked

    def check_conflicts(self) -> None:
        """Synchronous, for a module about to write: take a changed plugins folder into account now
        and bring the modules in line right after."""
        table = conflicts.blocked()  # one scandir; plugin.json files only when the folder changed
        if table != self.blocked:
            self.set_blocked(table)
            try:
                spawn(self.sync_conflicts())
            except RuntimeError:  # no running loop (the uninstall cleanup): the table is enough
                pass

    async def sync_conflicts(self) -> None:
        """Stop and release the modules another plugin took over, start the ones that became free."""
        if self._conflict_lock is None:
            self._conflict_lock = asyncio.Lock()
        async with self._conflict_lock:
            self.set_blocked(await asyncio.to_thread(conflicts.blocked))
            old, new = self._settled, self.blocked
            if old == new:
                return
            self._settled = new
            changed = False
            for mid, m in self.modules.items():
                was, now = old.get(mid), new.get(mid)
                parts_old, parts_new = conflicts.features_of(old, mid), conflicts.features_of(new, mid)
                if was == now and parts_old == parts_new:
                    continue
                changed = True
                if now and not was:
                    logger.info("[%s] %s is installed and drives it: passive from now on", mid, now)
                    if mid in self.started:
                        self.started.discard(mid)
                        await self._hook(mid, m, "stop")
                    await self._hook(mid, m, "release", now)
                elif was and not now:
                    logger.info("[%s] %s is gone: taking over again", mid, was)
                    if m.supported()[0]:
                        self.started.add(mid)
                        await self._hook(mid, m, "prepare", None)
                        await self._hook(mid, m, "start")
                elif not now and parts_old != parts_new:
                    logger.info("[%s] parts driven by other plugins: %s", mid, parts_new or "none")
                    if mid in self.started and mid != "profiles":
                        await self._hook(mid, m, "on_conflicts_changed")
                await m.notify()  # also when only the name of the plugin that drives it changed
            prof = self.modules.get("profiles")
            if changed and prof is not None and "profiles" in self.started:
                # the running game's parts go to the modules that are free now (and leave the others)
                await self._hook("profiles", prof, "on_conflicts_changed")

    async def _conflict_watch(self) -> None:
        while True:
            await asyncio.sleep(CONFLICT_POLL_S)
            try:
                if await asyncio.to_thread(conflicts.refresh) or self.blocked != self._settled:
                    await self.sync_conflicts()
            except Exception:  # noqa: BLE001
                logger.exception("conflict check failed")

    def check_not_blocked(self, mid: str) -> None:
        self.check_conflicts()
        if mid in self.blocked:
            raise RuntimeError(f"{self.blocked[mid]} is installed and drives the same hardware; "
                               f"uninstall it in Decky first")

    async def status(self) -> Dict[str, Any]:
        out = {}
        for mid, m in self.modules.items():
            try:
                out[mid] = await m.status_async()  # with what other plugins drive of it
            except Exception as e:  # noqa: BLE001
                logger.exception("[%s] status failed", mid)
                out[mid] = {"id": mid, "title": m.title, "supported": False, "toggle": m.toggle,
                            "enabled": m.enabled, "state": "error", "message": f"status failed: {e}", "details": {}}
        return out

    @staticmethod
    async def _hook(mid: str, m: Module, hook: str, *args: Any) -> None:
        try:
            await getattr(m, hook)(*args)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.exception("[%s] %s failed", mid, hook)
            m.last_error = f"{hook} failed: {e}"

    async def _each(self, hook: str, *args: Any, only_supported: bool = True, skip_blocked: bool = True,
                    concurrent: bool = False) -> None:
        targets = [(mid, m) for mid, m in self.modules.items()
                   if not (only_supported and not m.supported()[0]) and not (skip_blocked and mid in self.blocked)]
        if concurrent:  # one module waiting (the fan settles for seconds) must not hold up the others
            await asyncio.gather(*(self._hook(mid, m, hook, *args) for mid, m in targets))
            return
        for mid, m in targets:
            if skip_blocked and mid in self.blocked:
                continue
            await self._hook(mid, m, hook, *args)

    async def start(self) -> None:
        if self._conflict_lock is None:
            self._conflict_lock = asyncio.Lock()
        async with self._conflict_lock:
            self.set_blocked(await asyncio.to_thread(conflicts.blocked))
            self._settled = self.blocked
            for mid, m in self.modules.items():
                if not m.supported()[0]:
                    continue
                try:
                    await m.prepare(self.blocked.get(mid))
                except Exception:  # noqa: BLE001
                    logger.exception("[%s] prepare failed", mid)
            for mid, m in self.modules.items():  # left over from before the other plugin came
                if mid in self.blocked:
                    await self._hook(mid, m, "release", self.blocked[mid])
            self.started = {mid for mid, m in self.modules.items() if mid not in self.blocked and m.supported()[0]}
            await self._each("start")
        spawn(self._conflict_watch())
        if self.ctx and self.ctx.uevent:
            for subsystem in LATE_SUBSYSTEMS:
                self.ctx.uevent.subscribe(subsystem, self._on_hardware)
        spawn(self._late_checks())

    def unload(self) -> None:
        for mid, m in self.modules.items():
            try:
                m.unload()
            except Exception:  # noqa: BLE001
                logger.exception("[%s] unload failed", mid)

    # ------------------------------------------------------------- hardware that appears later
    async def _on_hardware(self, event: Dict[str, str]) -> None:
        if event.get("ACTION") != "bind":
            return
        self._late_again = True
        if self._late is None or self._late.done():
            self._late = spawn(self._late_after_events())

    async def _late_after_events(self) -> None:
        while self._late_again:  # an event during a check gets a check of its own (the driver's bind)
            self._late_again = False
            await self.start_late(LATE_SETTLE_S)

    async def _late_checks(self) -> None:
        waited = 0.0
        for at in LATE_CHECKS_S:
            await asyncio.sleep(at - waited)
            waited = at
            await self.start_late()

    async def start_late(self, delay: float = 0.0) -> List[str]:
        """Start the modules that were not supported at the start but are now; returns their ids."""
        if delay:
            await asyncio.sleep(delay)
        late = []
        for mid, m in self.modules.items():
            if mid in self.started or mid in self.blocked or not m.supported()[0]:
                continue
            self.started.add(mid)
            logger.info("[%s] hardware appeared after the plugin started: starting now", mid)
            try:
                await m.prepare(None)
                await m.start()
            except Exception as e:  # noqa: BLE001
                logger.exception("[%s] late start failed", mid)
                m.last_error = f"start failed: {e}"
            late.append(mid)
            await m.notify()
        return late

    async def on_resume(self, slept_s: float) -> None:
        await self._each("on_resume", slept_s, concurrent=True)
        for m in self.modules.values():
            await m.notify()

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        if self.ctx:
            self.ctx.running_app = app_id
        await self._each("on_app_changed", app_id, concurrent=True)

    async def uninstall(self) -> None:
        # Not filtered by supported(): when the cleanup runs, the plugin's own files (the LV2
        # bundle) that some supported() checks look for are already gone. A module another plugin
        # drives only takes back what is its own: reverting would write over the other plugin.
        for mid, m in self.modules.items():
            if mid in self.blocked:
                await self._hook(mid, m, "release", self.blocked[mid])
            else:
                await self._hook(mid, m, "uninstall")

    async def restore(self, sections: Dict[str, Any], keep: Optional[Dict[str, Any]] = None) -> List[str]:
        """Replace module sections (from a backup) and bring the hardware in line; returns the ids.
        `keep` names per module the runtime keys that stay as they are (a full charge in progress,
        the battery history, the performance profile to restore after a game)."""
        done = []
        for mid, data in sections.items():
            m = self.modules.get(mid)
            if m is None or not isinstance(data, dict):
                continue
            was_enabled = m.enabled
            new = settings_mod.merge(dict(m.defaults), data)
            m.normalize(new)  # a backup is a file the user can edit
            for k in (keep or {}).get(mid, ()):
                if k in m.cfg:
                    new[k] = m.cfg[k]
            done.append(mid)
            if not m.supported()[0] or mid in self.blocked:
                m.cfg.clear()
                m.cfg.update(new)  # same dict object as in the settings tree
                continue
            try:
                await m.stop()
                if m.toggle and was_enabled and not bool(new.get("enabled", False)):
                    await m.revert()
                m.cfg.clear()
                m.cfg.update(new)
                m.last_error = ""
                self.started.add(mid)
                await m.start()
            except Exception as e:  # noqa: BLE001
                m.cfg.clear()
                m.cfg.update(new)
                logger.exception("[%s] restore failed", mid)
                m.last_error = f"restore failed: {e}"
        if self.ctx:
            self.ctx.save()
        return done
