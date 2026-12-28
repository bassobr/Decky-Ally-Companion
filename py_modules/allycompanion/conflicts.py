"""Other Decky plugins that drive the same hardware.

While one of them is installed, the features it covers stay with it: this plugin neither applies,
re-sends nor reverts them, and it takes back only what is its own (its DSP unit, its Steam drop-in,
its InputPlumber override). Disabling the other plugin in Decky is not enough, because it can be
enabled again at any time and its own changes (drop-ins, overrides, settings it re-applies) stay in
place; the feature comes back here once the other plugin is uninstalled.

A plugin is recognised by the name in its plugin.json (the folder name differs between the store,
GitHub zips and manual installs; it is used only when plugin.json has no name). Features are module
ids ("fan") or a part of a module ("battery.charge_limit"); a module id covers all its parts.

The plugins folder is checked by its own and its subfolders' modification times, so a plugin
installed while this one runs is noticed at the next check (registry poll, or a module about to
write in the background) without reading every plugin.json each time.
"""
from __future__ import annotations

import os
import threading
from typing import Dict, List, Optional, Tuple

from . import paths, safefs

SELF = "Ally Companion"

# plugin.json name -> features it drives on the ROG Ally X / ROG Xbox Ally X (from their sources)
COVERS: Dict[str, List[str]] = {
    # predecessors
    "Ally Fix": ["vibration", "gyro", "gamepad_layout", "cpu_boost", "fan"],
    "Ally DSP": ["audio"],
    # several areas
    "ORIGAMI": ["cpu_boost", "fan", "lighting", "vibration", "gyro", "audio", "power", "profiles.performance"],
    "Handheld Daemon": ["emulation", "lighting", "vibration", "gyro", "gamepad_layout", "cpu_boost", "fan",
                        "battery.charge_limit", "power", "profiles.performance"],
    "Ally Center": ["lighting", "cpu_boost", "fan", "battery.charge_limit", "battery.mcu_powersave",
                    "power", "profiles.performance"],
    "SimpleDeckyTDP": ["cpu_boost", "battery.charge_limit", "battery.mcu_powersave", "power", "profiles.performance"],
    "PowerControl": ["cpu_boost", "fan", "battery.charge_limit", "power", "profiles.performance"],
    "AllyDeckyCompanion": ["cpu_boost", "battery.charge_limit", "battery.mcu_powersave", "power", "profiles.performance"],
    "ROG Ally": ["cpu_boost", "lighting", "vibration.strength", "battery.charge_limit", "power", "profiles.performance"],
    # one area
    "HueSync": ["lighting"],
    "Ambideck": ["lighting"],
    "Decky Ally RGB": ["lighting"],
    "Ally RGB": ["lighting"],
    "Ally Vibe Control": ["vibration.strength"],
    "Ally Impulse": ["vibration.triggers"],
    "Ally CPU Boost Disabler": ["cpu_boost"],
    "AllyFanControl": ["fan", "power", "profiles.performance"],
    "Ally Audio": ["audio"],
    "FSR4 Injector": ["fsr4"],
}
_BY_KEY = {name.casefold(): name for name in COVERS}

_lock = threading.Lock()
_cache: Dict[str, object] = {"key": None, "installed": []}


def plugins_dir() -> str:
    return os.path.join(paths.HOME, "homebrew", "plugins")


def _folder_key() -> Optional[Tuple]:
    """Changes whenever a plugin folder appears, disappears or gets files added or removed."""
    root = plugins_dir()
    try:
        top = os.stat(root)
        subs = []
        with os.scandir(root) as it:
            for e in it:
                try:
                    subs.append((e.name, e.stat().st_mtime_ns))
                except OSError:
                    subs.append((e.name, None))
    except OSError:
        return None
    return top.st_mtime_ns, top.st_ino, tuple(sorted(subs))


def _plugin_name(folder: str) -> Optional[str]:
    """The name Decky shows, if the folder holds a plugin."""
    path = os.path.join(plugins_dir(), folder)
    if not os.path.isfile(os.path.join(path, "plugin.json")):
        return None  # not a plugin (yet): Decky only loads folders with a plugin.json
    meta = safefs.read_json(os.path.join(path, "plugin.json"), {})
    name = meta.get("name") if isinstance(meta, dict) else None
    return name if isinstance(name, str) and name.strip() else folder


def _scan() -> List[str]:
    found = set()
    try:
        folders = os.listdir(plugins_dir())
    except OSError:
        return []
    for folder in folders:
        name = _plugin_name(folder)
        known = _BY_KEY.get(name.strip().casefold()) if name else None
        if known and known != SELF:
            found.add(known)
    return [name for name in COVERS if name in found]


def refresh() -> bool:
    """Read the plugins folder again if it changed; True when it did."""
    key = _folder_key()
    with _lock:
        if key is not None and key == _cache["key"]:
            return False
        installed = _scan()
        changed = installed != _cache["installed"]
        _cache.update(key=key, installed=installed)
        return changed


def active_plugins() -> List[str]:
    """Covering plugins that are installed (enabled or not)."""
    refresh()
    with _lock:
        return list(_cache["installed"])  # type: ignore[arg-type]


def blocked() -> Dict[str, str]:
    """feature -> name of the plugin that drives it (first one in COVERS order)."""
    out: Dict[str, str] = {}
    for name in active_plugins():
        for feature in COVERS[name]:
            out.setdefault(feature, name)
    return out


def blocked_by(table: Dict[str, str], module: str, feature: Optional[str] = None) -> Optional[str]:
    """The plugin that drives a module, or one feature of it, in a table from blocked()."""
    return table.get(module) or (table.get(f"{module}.{feature}") if feature else None)


def features_of(table: Dict[str, str], module: str) -> Dict[str, str]:
    """The blocked parts of one module: feature -> plugin."""
    prefix = module + "."
    return {k[len(prefix):]: v for k, v in table.items() if k.startswith(prefix)}


def reset_cache() -> None:
    with _lock:
        _cache.update(key=None, installed=[])
