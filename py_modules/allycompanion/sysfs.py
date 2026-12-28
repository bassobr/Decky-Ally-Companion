"""sysfs reads and writes; every path goes through paths.sys_path so tests can fake the tree."""
from __future__ import annotations

import glob
import os
from typing import Dict, List, Optional

from . import paths
from .log import logger

AC_SUPPLY_TYPES = ("Mains", "USB", "USB_PD", "USB_DCP", "USB_CDP", "USB_ACA")


def p(rel: str) -> str:
    return paths.sys_path(rel)


def read_str(path: str, default: Optional[str] = None) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def read_int(path: str, default: Optional[int] = None) -> Optional[int]:
    v = read_str(path)
    if v is None:
        return default
    try:
        return int(v)
    except ValueError:
        return default


def write_str(path: str, value: str) -> None:
    """Raises OSError when the kernel rejects the value."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(value)


def try_write(path: str, value: str, tag: str = "") -> bool:
    try:
        write_str(path, value)
        return True
    except OSError as e:
        logger.warning("%s write %r -> %s failed: %s", tag, value, path, e)
        return False


def sorted_glob(rel_pattern: str) -> List[str]:
    return sorted(glob.glob(p(rel_pattern)))


def find_hwmon(name: str) -> Optional[str]:
    for d in sorted_glob("sys/class/hwmon/hwmon*"):
        if read_str(os.path.join(d, "name")) == name:
            return d
    return None


def dmi(field: str) -> str:
    return read_str(p(f"sys/class/dmi/id/{field}"), "") or ""


def on_ac() -> Optional[bool]:
    """True when AC/USB external power is online, False on battery, None when undetermined."""
    saw_supply = False
    for d in sorted_glob("sys/class/power_supply/*"):
        stype = read_str(os.path.join(d, "type"))
        if stype not in AC_SUPPLY_TYPES:
            continue
        online = read_str(os.path.join(d, "online"))
        if online is None:
            continue
        saw_supply = True
        if online == "1":
            return True
    if saw_supply:
        return False
    status = read_str(p("sys/class/power_supply/BAT0/status"))
    if status == "Discharging":
        return False
    if status in ("Charging", "Full"):
        return True
    return None


def vram_info() -> Dict[str, Optional[int]]:
    """Dedicated VRAM and GTT allocation/usage in MiB from amdgpu sysfs."""
    def mib(path: str) -> Optional[int]:
        raw = read_int(path)
        return round(raw / (1024 * 1024)) if raw is not None and raw >= 0 else None

    for total_path in sorted_glob("sys/class/drm/card[0-9]/device/mem_info_vram_total"):
        dev = os.path.dirname(total_path)
        return {
            "vramTotalMiB": mib(total_path),
            "vramUsedMiB": mib(os.path.join(dev, "mem_info_vram_used")),
            "gttTotalMiB": mib(os.path.join(dev, "mem_info_gtt_total")),
            "gttUsedMiB": mib(os.path.join(dev, "mem_info_gtt_used")),
        }
    return {"vramTotalMiB": None, "vramUsedMiB": None, "gttTotalMiB": None, "gttUsedMiB": None}
