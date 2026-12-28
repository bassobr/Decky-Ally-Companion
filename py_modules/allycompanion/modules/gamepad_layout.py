"""Gamepad layout: hide the inputs the ROG Xbox Ally X and ROG Ally X do not have from Steam Input.

Ported from the Gamepad Layout Fix of Ally Fix (https://github.com/lonsdaleite/Ally-Fix, MIT).

Steam shows trackpads, touch-sensitive sticks and four rear buttons for the Ally: InputPlumber presents
both models as a Steam Deck controller, and Steam gives it the Deck's capability mask. The fix lives in
Steam's UI (src/layoutPatch.ts): it clears TRACKPAD and CAPJOYSTICK on the controller objects the UI
reads and hides the rear-button entries nothing reaches, then reports the result here. It takes
effect at once and fails towards stock; nothing needs a Steam restart.

Which of the Deck's four rear buttons the Ally's two reach is InputPlumber's choice, per model and
version: its capability map sends them to LeftPaddle1/RightPaddle1 (Steam's L4/R4) on the ROG Ally X
and to LeftPaddle2/RightPaddle2 (L5/R5) on the ROG Xbox Ally X with InputPlumber 0.78, while 0.79
moved the Xbox Ally X to Paddle1 and put the Armoury Crate key's long press on LeftPaddle2.
`rear_inputs()` reads the map InputPlumber uses for this device, so the UI keeps exactly the
entries that something reaches.

Up to 0.5.x a native half cleared TRACKPAD and CAPJOYSTICK in the 32-bit steamclient.so through an
LD_PRELOAD shim, set up by a drop-in of steam-launcher.service. Steam's 64-bit client (stable since
December 2026, the only one Decky Loader 4 supports) keeps the mask in code, where the shim never
reached it, and the UI covers what it did; the drop-in and the shim copies those versions left are
removed here (LEFTOVERS).
"""
from __future__ import annotations

import asyncio
import glob
import os
import re
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from .. import device, paths, steam, userfs
from ..log import logger
from ..module import Module
from . import emulation, gyro

# Ally Fix's layout; removed when this module takes over.
LEGACY_DROPIN_NAME = "zz-ally-fix-gamepad-layout.conf"
LEGACY_LIB_DIRNAME = "ally-fix"

# InputPlumber reads its own capability maps after the stock ones; a map in /etc wins.
CAPABILITY_MAP_DIRS = ("/etc/inputplumber/capability_maps.d", "/usr/share/inputplumber/capability_maps")
# InputPlumber's Steam Deck target button -> Steam's rear-button entry (L4/R4 upper, L5/R5 lower)
PADDLE_ENTRIES = {"LeftPaddle1": "LeftGrip_Upper", "RightPaddle1": "RightGrip_Upper",
                  "LeftPaddle2": "LeftGrip", "RightPaddle2": "RightGrip"}
_MAP_ID = re.compile(r"^capability_map_id:[ \t]*['\"]?([\w.-]+)", re.M)
_REAR_CACHE: Dict[str, Any] = {"key": None, "value": None}
_REAR_LOCK = threading.Lock()


def target_buttons(text: str) -> Set[str]:
    """Buttons a capability map sends events to: every `button:` inside a `target_event:` block (the
    source side of a mapping may name buttons too)."""
    found: Set[str] = set()
    target_indent: Optional[int] = None
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" -"))
        key = stripped.strip(" -")
        if target_indent is not None and indent <= target_indent:
            target_indent = None
        if key.startswith("target_event:"):
            target_indent = indent
        elif target_indent is not None and key.startswith("button:"):
            found.add(key.split(":", 1)[1].strip().strip("'\""))
    return found


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read(1 << 20)
    except (OSError, UnicodeDecodeError):
        return None


def _mtimes(*paths_: str) -> Tuple:
    out = []
    for p in paths_:
        try:
            out.append(os.stat(p).st_mtime_ns)
        except OSError:
            out.append(None)
    return tuple(out)


def rear_inputs() -> Dict[str, Any]:
    """Steam's rear-button entries something reaches through InputPlumber on this device:
    {"used": [...], "map": id, "file": path}, or {"used": None, "error": ...} when unknown."""
    device_file = gyro.override_path() if os.path.exists(gyro.override_path()) else gyro.stock_path()
    with _REAR_LOCK:
        cached_val = _REAR_CACHE["value"]
        cached_file = cached_val.get("file") if isinstance(cached_val, dict) else None
        key = (device_file, _mtimes(device_file, *CAPABILITY_MAP_DIRS, *([cached_file] if cached_file else [])))
        if _REAR_CACHE["key"] == key:
            return dict(cached_val)
    value = _rear_inputs(device_file)
    matched_file = value.get("file") if isinstance(value, dict) else None
    new_key = (device_file, _mtimes(device_file, *CAPABILITY_MAP_DIRS, *([matched_file] if matched_file else [])))
    with _REAR_LOCK:
        _REAR_CACHE.update(key=new_key, value=value)
    return dict(value)


def _rear_inputs(device_file: str) -> Dict[str, Any]:
    if not gyro.config_file():
        return {"used": None, "error": "no InputPlumber config known for this board"}
    text = _read(device_file)
    m = _MAP_ID.search(text or "")
    if not m:
        return {"used": None, "error": f"no capability_map_id in {device_file}"}
    map_id = m.group(1)
    id_line = re.compile(rf"^id:[ \t]*['\"]?{re.escape(map_id)}['\"]?[ \t]*$", re.M)
    for d in CAPABILITY_MAP_DIRS:
        for path in sorted(glob.glob(os.path.join(d, "*.yaml"))):
            body = _read(path)
            if body and id_line.search(body):
                buttons = target_buttons(body)
                used = sorted(PADDLE_ENTRIES[b] for b in buttons if b in PADDLE_ENTRIES)
                return {"used": used, "map": map_id, "file": path}
    return {"used": None, "error": f"capability map {map_id} not found"}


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
        return self.enabled and bool(self.ui_result and self.ui_result.get("ok"))

    def details(self) -> Dict[str, Any]:
        return {"ui": self.ui_result, "rear": rear_inputs()}

    def refine(self, state: str, message: str, details: Dict[str, Any]) -> Tuple[str, str]:
        ui = self.ui_result
        if state == "error" or not self.enabled:
            return state, message
        if ui is None:
            return "not_applied", "Waiting for Steam's interface"
        if ui.get("paused"):  # the frontend reverts it while Steam sees another controller type
            return "info", f"Paused while Steam sees the {emulation.kind(str(ui['paused']))}; it fits only the Steam Deck controller"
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
