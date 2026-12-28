"""Detect the AMD GPU's real family/revision via AMDGPU_INFO_DEV_INFO and map it to AMD's FSR 4 model.

Model rules follow amdxcffx64.dll 2.4.0.4370 (FSR 4.1.2), as documented in FSR4 Injector v1.4.0
(BSD-3-Clause). Only GPUs that AMD's own DLL supports are accepted; nothing is unlocked or bypassed.
"""
from __future__ import annotations

import ctypes
import fcntl
import glob
import os
import struct
from typing import Any, Callable, Dict, Optional, Tuple

# DRM_IOW(DRM_COMMAND_BASE + DRM_AMDGPU_INFO, struct drm_amdgpu_info [32 bytes])
DRM_IOCTL_AMDGPU_INFO = (1 << 30) | (32 << 16) | (ord("d") << 8) | (0x40 + 0x05)
AMDGPU_INFO_DEV_INFO = 0x16
_CLOEXEC = getattr(os, "O_CLOEXEC", 0)

MODELS: Dict[str, str] = {
    "FP8": "FP8",
    "INT8": "INT8",
    "INT8_NAVI2": "INT8 (RDNA 2)",
    "INT8_LITE": "INT8 Lite",
}
ARCH: Dict[int, str] = {
    143: "RDNA 1/2",
    144: "RDNA 2 APU (Van Gogh)",
    145: "RDNA 3",
    148: "RDNA 3 APU",
    150: "RDNA 3.5",
    152: "RDNA 4",
}
VERIFIED = ((150, 1, 0x3F),)  # Radeon 880M / 890M (RDNA 3.5, e.g. ROG Xbox Ally X)
KNOWN: Dict[int, Tuple[int, int]] = {
    0x150E: (150, 20),  # Radeon 890M (Strix Point / Ryzen AI Z2 Extreme)
}


def expected_model(family: int, rev: int) -> Optional[str]:
    """The FSR 4 model amdxcffx64 4.1.2 selects for (family, external_rev), or None."""
    if family == 152:
        return "FP8"
    if (family == 145 and 1 <= rev <= 0xFE) or (family == 150 and 0xC0 <= rev <= 0xCF):
        return "INT8"
    if family == 143 and 0x28 <= rev <= 0x4F:
        return "INT8_NAVI2"
    if (family == 150 and 1 <= rev <= 0x3F) or (family == 144 and 1 <= rev <= 0x7F):
        return "INT8_LITE"
    return None


def is_verified(family: int, rev: int) -> bool:
    return any(f == family and lo <= rev <= hi for f, lo, hi in VERIFIED)


def _query(node: str) -> Tuple[int, int, int]:
    """Query (device_id, family_id, chip_external_rev) directly from the amdgpu kernel driver."""
    out = ctypes.create_string_buffer(256)
    request = struct.pack("<QII16x", ctypes.addressof(out), len(out), AMDGPU_INFO_DEV_INFO)
    fd = os.open(node, os.O_RDWR | _CLOEXEC)
    try:
        fcntl.ioctl(fd, DRM_IOCTL_AMDGPU_INFO, request)
    finally:
        os.close(fd)
    device_id, _chip_rev, external_rev, _pci_rev, family = struct.unpack_from("<5I", out.raw)
    return int(device_id), int(family), int(external_rev)


def _sysfs_hex(sysfs: str, node: str, attr: str) -> int:
    with open(os.path.join(sysfs, os.path.basename(node), "device", attr), "r", encoding="utf-8") as f:
        return int(f.read().strip(), 16)


def detect(dri: str = "/dev/dri", sysfs: str = "/sys/class/drm",
           query: Optional[Callable[[str], Tuple[int, int, int]]] = None) -> Optional[Dict[str, Any]]:
    """Return the first AMD GPU as {device, family, rev, arch, model, modelName, verified}, or None."""
    q = query or _query
    for node in sorted(glob.glob(os.path.join(dri, "renderD*"))):
        try:
            if _sysfs_hex(sysfs, node, "vendor") != 0x1002:
                continue
        except (OSError, ValueError):
            continue
        try:
            device, family, rev = q(node)
        except (OSError, ValueError):
            try:
                device = _sysfs_hex(sysfs, node, "device")
            except (OSError, ValueError):
                continue
            if device not in KNOWN:
                continue
            family, rev = KNOWN[device]
        model = expected_model(family, rev)
        return {
            "device": device,
            "family": family,
            "rev": rev,
            "arch": ARCH.get(family, f"family {family}"),
            "model": model,
            "modelName": MODELS.get(model or "", ""),
            "verified": is_verified(family, rev),
        }
    return None
