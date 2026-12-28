"""Discover installed Steam and non-Steam games that ship AMD's FidelityFX DX12 API DLL (FSR 3.1+).

Runs as the Decky user inside the worker. Detects anti-cheat files and checks whether the game's
FidelityFX DLL is signed by AMD (AMD's FSR 4 library rejects third-party-signed FFX DLLs).
"""
from __future__ import annotations

import binascii
import glob
import os
import re
import struct
from typing import Any, Dict, List, Optional, Tuple

from .constants import AMD_SIGNER, ANTICHEAT, FFX_DLLS, MAX_SCAN_DEPTH

_KV = re.compile(r'"([^"]+)"\s+"([^"]*)"')


def _vdf_values(text: str, key: str) -> List[str]:
    return [v for k, v in _KV.findall(text) if k.lower() == key]


def libraries(steam_root: str) -> List[str]:
    """Steam library roots, primary library first."""
    roots = [steam_root]
    seen = {os.path.realpath(steam_root)}
    vdf = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
    try:
        with open(vdf, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return roots
    for raw in _vdf_values(text, "path"):
        path = raw.replace("\\\\", "\\")
        real = os.path.realpath(path)
        if real not in seen and os.path.isdir(path):
            seen.add(real)
            roots.append(path)
    return roots


def _find_ffx(install_dir: str) -> Tuple[Optional[str], Optional[str], bool]:
    """Return (directory holding an FFX DLL, filename, anticheat_seen) for one game folder."""
    found: Optional[Tuple[str, str]] = None
    anticheat = False
    base_depth = install_dir.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(install_dir):
        lowered = [n.lower() for n in dirs + files]
        if any(marker in name for name in lowered for marker in ANTICHEAT):
            anticheat = True
        if found is None:
            hit = next((f for f in files if f.lower() in FFX_DLLS), None)
            if hit:
                found = (root, hit)
        if root.count(os.sep) - base_depth >= MAX_SCAN_DEPTH:
            dirs[:] = []
    return (found[0], found[1], anticheat) if found else (None, None, anticheat)


def _amd_signed(path: str) -> Optional[bool]:
    """Check whether AMD is named in the PE Authenticode certificate table (best-effort prediction)."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
            if len(head) < 0x40 or head[:2] != b"MZ":
                return None
            pe = int.from_bytes(head[0x3C:0x40], "little")
            if pe + 160 > len(head) or head[pe : pe + 4] != b"PE\0\0":
                return None
            opt = pe + 24
            # Certificate table is DataDirectory[4]; PE32 (0x10b) vs PE32+ (0x20b)
            magic = head[opt : opt + 2]
            if magic == b"\x0b\x01":
                dirs_off = opt + 96
            elif magic == b"\x0b\x02":
                dirs_off = opt + 112
            else:
                return None
            offset, size = struct.unpack_from("<II", head, dirs_off + 4 * 8)
            if not offset or not size:
                return False
            f.seek(offset)
            return AMD_SIGNER in f.read(min(size, 1 << 20))
    except (OSError, struct.error):
        return None


def ffx_by_amd(target_dir: str) -> bool:
    """False when an FFX DLL in `target_dir` is unsigned or signed by someone other than AMD."""
    try:
        names = [n for n in os.listdir(target_dir) if n.lower() in FFX_DLLS]
    except OSError:
        return True
    return False not in (_amd_signed(os.path.join(target_dir, n)) for n in names)


def scan_steam(steam_root: str) -> List[Dict[str, Any]]:
    """Installed Steam games shipping an FSR 3.1+ FidelityFX DLL."""
    games: List[Dict[str, Any]] = []
    seen_ids = set()
    for lib in libraries(steam_root):
        steamapps = os.path.join(lib, "steamapps")
        for acf in sorted(glob.glob(os.path.join(steamapps, "appmanifest_*.acf"))):
            try:
                with open(acf, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            appids = _vdf_values(text, "appid")
            names = _vdf_values(text, "name")
            dirs = _vdf_values(text, "installdir")
            if not (appids and dirs and appids[0].isdigit()):
                continue
            appid = appids[0]
            if appid in seen_ids:
                continue
            install_dir = os.path.join(steamapps, "common", dirs[0])
            if not os.path.isdir(install_dir):
                continue
            target_dir, ffx_dll, anticheat = _find_ffx(install_dir)
            if not target_dir:
                continue
            seen_ids.add(appid)
            games.append({
                "appId": appid,
                "name": names[0] if names else appid,
                "targetDir": target_dir,
                "ffxDll": ffx_dll,
                "anticheat": anticheat,
                "ffxByAmd": ffx_by_amd(target_dir),
                "nonSteam": False,
            })
    return games


def _binary_map(data: bytes, i: int) -> Tuple[Dict[str, Any], int]:
    """Parse one map of Steam's binary VDF (shortcuts.vdf) starting at offset `i`."""
    out: Dict[str, Any] = {}
    n = len(data)
    while i < n and data[i] != 0x08:
        kind = data[i]
        end = data.index(b"\0", i + 1)
        key = data[i + 1 : end].decode("utf-8", errors="replace").lower()
        i = end + 1
        if kind == 0x00:
            out[key], i = _binary_map(data, i)
        elif kind == 0x01:
            vend = data.index(b"\0", i)
            out[key] = data[i:vend].decode("utf-8", errors="replace")
            i = vend + 1
        elif kind == 0x02:
            out[key] = struct.unpack_from("<I", data, i)[0]
            i += 4
        else:
            raise ValueError(f"unsupported binary VDF type {kind:#x}")
    return out, i + 1


def _shortcut_appid(exe: str, name: str) -> str:
    """Steam's 32-bit shortcut app id (used by SteamClient.Apps.SetAppLaunchOptions)."""
    crc = binascii.crc32((exe + name).encode("utf-8")) & 0xFFFFFFFF
    return str(crc | 0x80000000)


def scan_shortcuts(steam_root: str) -> List[Dict[str, Any]]:
    """Non-Steam Windows games added to Steam as shortcuts."""
    games: List[Dict[str, Any]] = []
    seen = set()
    for path in sorted(glob.glob(os.path.join(steam_root, "userdata", "*", "config", "shortcuts.vdf"))):
        try:
            with open(path, "rb") as f:
                data = f.read(4 << 20)
            parsed, _ = _binary_map(data, 0)
        except (OSError, ValueError, struct.error):
            continue
        shortcuts = parsed.get("shortcuts")
        if not isinstance(shortcuts, dict):
            continue
        for entry in shortcuts.values():
            if not isinstance(entry, dict):
                continue
            exe = str(entry.get("exe") or "").strip()
            name = str(entry.get("appname") or "").strip()
            if not exe or not name:
                continue
            exe_clean = exe.strip('"')
            start_dir = str(entry.get("startdir") or "").strip().strip('"')
            raw_id = entry.get("appid")
            appid = str(raw_id) if isinstance(raw_id, int) and raw_id > 0 else _shortcut_appid(exe, name)
            if appid in seen:
                continue
            # Prefer the executable's directory, else StartDir
            scan_dir = os.path.dirname(exe_clean) if os.path.isfile(exe_clean) else start_dir
            if not scan_dir or not os.path.isdir(scan_dir):
                continue
            # Climb one level if the executable sits in e.g. bin/x64 or Binaries/Win64
            target_dir, ffx_dll, anticheat = _find_ffx(scan_dir)
            if not target_dir:
                parent = os.path.dirname(scan_dir.rstrip(os.sep))
                if parent and os.path.basename(scan_dir).lower() in ("bin", "bin64", "x64", "win64"):
                    target_dir, ffx_dll, anticheat = _find_ffx(parent)
            if not target_dir:
                continue
            seen.add(appid)
            games.append({
                "appId": appid,
                "name": name,
                "targetDir": target_dir,
                "ffxDll": ffx_dll,
                "anticheat": anticheat,
                "ffxByAmd": ffx_by_amd(target_dir),
                "nonSteam": True,
            })
    return games


def scan_all(steam_root: str) -> List[Dict[str, Any]]:
    """All compatible Steam and non-Steam games sorted by name."""
    steam_games = scan_steam(steam_root)
    steam_ids = {g["appId"] for g in steam_games}
    shortcuts = [g for g in scan_shortcuts(steam_root) if g["appId"] not in steam_ids]
    return sorted(steam_games + shortcuts, key=lambda g: (g["name"].lower(), g["appId"]))
