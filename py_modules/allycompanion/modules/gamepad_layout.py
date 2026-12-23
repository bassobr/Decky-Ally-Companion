"""Gamepad layout: hide the inputs the ROG Xbox Ally X and ROG Ally X do not have from Steam Input.

Ported from the Gamepad Layout Fix of Ally Fix (https://github.com/lonsdaleite/Ally-Fix, MIT).

Steam shows trackpads, touch-sensitive sticks and four rear buttons for the Ally: InputPlumber presents
both models with the same product id, and Steam gives that controller a fixed capability mask. The fix
lives in Steam's UI (src/layoutPatch.ts): it clears TRACKPAD, CAPJOYSTICK and GRIPS on the controller
objects the UI reads and edits the button metadata so the upper rear pair stays, then reports the
result here. It takes effect at once and fails towards stock; nothing needs a Steam restart.

Up to 0.5.x a native half cleared TRACKPAD and CAPJOYSTICK in the 32-bit steamclient.so through an
LD_PRELOAD shim, set up by a drop-in of steam-launcher.service. Steam's 64-bit client (stable since
December 2026, the only one Decky Loader 4 supports) keeps the mask in code, where the shim never
reached it, and the UI covers what it did; the drop-in and the shim copies those versions left are
removed here (LEFTOVERS).
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional, Tuple

from .. import device, paths, steam, userfs
from ..log import logger
from ..module import Module

# Ally Fix's layout; removed when this module takes over.
LEGACY_DROPIN_NAME = "zz-ally-fix-gamepad-layout.conf"
LEGACY_LIB_DIRNAME = "ally-fix"


def own_dropin() -> str:
    """The drop-in of 0.5.x, which put the shim into Steam."""
    return os.path.join(steam.dropin_dir(), "zz-ally-companion-gamepad-layout.conf")


def own_lib_dir() -> str:
    return os.path.join(paths.HOME, ".local", "lib", "ally-companion")


def leftovers() -> List[str]:
    """Files 0.5.x wrote for the shim that are still there."""
    files = [own_dropin(),
             os.path.join(own_lib_dir(), "lib32", "liballycaps.so"),
             os.path.join(own_lib_dir(), "lib", "liballycaps.so"),
             os.path.join(paths.HOME, ".local", "state", "ally-companion-allycaps.log")]
    return [p for p in files if os.path.lexists(p)]


class GamepadLayout(Module):
    id = "gamepad_layout"
    title = "Gamepad layout"
    toggle = True
    defaults = {"enabled": False}

    def __init__(self) -> None:
        super().__init__()
        self.ui_result: Optional[Dict[str, Any]] = None

    def actions(self):
        return {"report_ui": self.report_ui}

    def supported(self) -> Tuple[bool, str]:
        if not device.supported():
            return False, f"needs a ROG Xbox Ally X or ROG Ally X (board {device.board() or 'unknown'})"
        return True, ""

    # ------------------------------------------------------------- state
    def is_applied(self) -> bool:
        return bool(self.ui_result and self.ui_result.get("ok"))

    def details(self) -> Dict[str, Any]:
        return {"ui": self.ui_result}

    def refine(self, state: str, message: str, details: Dict[str, Any]) -> Tuple[str, str]:
        ui = self.ui_result
        if state == "error" or not self.enabled:
            return state, message
        if ui is None:
            return "not_applied", "Waiting for Steam's interface"
        if not ui.get("ok"):
            return "error", f"UI patch failed: {ui.get('error') or ui.get('stage') or 'unknown'}"
        if ui.get("art") not in (None, "ok"):
            return state, f"controller picture not applied: {ui.get('art')}"
        return state, message

    # ------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        await self._remove_leftovers()
        await super().start()

    async def apply(self) -> None:
        """The UI half does the work; taking over from Ally Fix removes its drop-in."""
        if await asyncio.to_thread(self._remove_legacy):
            await steam.daemon_reload()

    async def revert(self) -> None:
        self.ui_result = None  # the frontend puts Steam's UI back once the module is off
        changed = await asyncio.to_thread(self._remove_legacy)
        if await self._remove_leftovers(reload=False) or changed:
            await steam.daemon_reload()

    async def release(self, by: str) -> None:
        """Another plugin handles the layout: the frontend reverts the UI half; what 0.5.x left goes
        (Ally Fix's files are its own and stay)."""
        self.ui_result = None
        await self._remove_leftovers()

    async def uninstall(self) -> None:
        await super().uninstall()
        await self._remove_leftovers()

    async def _remove_leftovers(self, reload: bool = True) -> bool:
        """Remove the 0.5.x shim files; True if the drop-in was among them (systemd must reload)."""
        found = await asyncio.to_thread(leftovers)
        if not found:
            return False
        await asyncio.to_thread(userfs.remove, *found)
        await asyncio.to_thread(userfs.rmdir, os.path.join(own_lib_dir(), "lib32"), os.path.join(own_lib_dir(), "lib"),
                                own_lib_dir())
        logger.info("[gamepad_layout] removed the shim files of 0.5.x: %s", ", ".join(found))
        dropin_gone = own_dropin() in found
        if dropin_gone and reload:
            await steam.daemon_reload()
        return dropin_gone

    def _remove_legacy(self) -> bool:
        """Ally Fix's drop-in and shim copy, if it was removed without cleaning up."""
        legacy = os.path.join(steam.dropin_dir(), LEGACY_DROPIN_NAME)
        if not os.path.exists(legacy):
            return False
        userfs.remove(legacy)
        userfs.rmtree(os.path.join(paths.HOME, ".local", "lib", LEGACY_LIB_DIRNAME))
        logger.info("[gamepad_layout] Ally Fix's drop-in removed")
        return True

    async def report_ui(self, result: Optional[Dict[str, Any]] = None) -> None:
        self.ui_result = result if isinstance(result, dict) else None
        if self.ui_result and not self.ui_result.get("ok"):
            logger.warning("[gamepad_layout] UI patch: %s", self.ui_result)
        else:
            logger.info("[gamepad_layout] UI patch: %s", self.ui_result)
        await asyncio.sleep(0)
