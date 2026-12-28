"""Static configuration and verified AMD Adrenalin recipe for FSR 4.

The AMD Adrenalin range-download recipe and FFX/anti-cheat markers are adapted from FSR4 Injector
v1.4.0 (https://github.com/Rayekkk/FSR4Injector, BSD-3-Clause).
"""
from __future__ import annotations

from typing import Any, Dict, Tuple

PLUGIN_NAME = "Ally Companion"

# Verified byte range inside AMD's official Adrenalin installer holding amdxcffx64.dll (FSR 4.1.2).
# Both the compressed range and the decoded DLL are verified against pinned SHA-256 digests.
RECIPE: Dict[str, Any] = {
    "driver": "Adrenalin 26.10.1",
    "fsr": "4.1.2",
    "file_version": "2.4.0.4370",
    "url": "https://drivers.amd.com/drivers/whql-amd-software-adrenalin-edition-26.10.1-win11-c.exe",
    "referer": "https://www.amd.com/",
    "packed_offset": 857273233,
    "packed_size": 44843008,
    "packed_sha256": "820aeb5ad7e077e5a380551d9e604d0cae413c08c3576fa9002dfedf33b84be7",
    "unpacked_offset": 1610612736,
    "dict_size": 2**24,
    "dll_offset": 124861144,
    "dll_size": 85684104,
    "sha256": "c33a287f3048bf02311cae430b6a977500b94ca7b315cd7bff751e6b03e483e3",
}

EULA_URL = "https://www.amd.com/en/legal/eula/amd-software-eula.html"
AMD_USER_AGENT = "Mozilla/5.0 (AllyCompanion)"

SHIM_NAME = "amdxc64.dll"
FFX_NAME = "amdxcffx64.dll"
GPU_NAME = "fsr4injector.gpu"
STATUS_NAME = "fsr4injector.status.json"
SHIM_VERSION = "1.0.0"

TOKEN = "WINEDLLOVERRIDES=amdxc64=n,b"
ENTRY = "amdxc64=n,b"
WATERMARK = "FSR_WATERMARK=1"

FFX_DLLS: Tuple[str, ...] = (
    "amd_fidelityfx_dx12.dll",
    "amd_fidelityfx_upscaler_dx12.dll",
    "amd_fidelityfx_loader_dx12.dll",
)
AMD_SIGNER = b"Advanced Micro Devices"
ANTICHEAT: Tuple[str, ...] = (
    "easyanticheat",
    "battleye",
    "beservice",
    "start_protected_game.exe",
    "eac_launcher",
    "xigncode",
    "gameguard",
    "npgamemon",
    "punkbuster",
    "pbsvc",
    "equ8",
)
MAX_SCAN_DEPTH = 5
