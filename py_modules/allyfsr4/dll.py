"""Fetch and decode AMD's amdxcffx64.dll from AMD's official Adrenalin installer (user worker only).

Runs in SteamOS' system Python (which ships `lzma`) as the Decky user. Downloads only the pinned
~43 MiB LZMA2 reset-chunk byte range, verifies its SHA-256, streams LZMA2+BCJ decompression to a
temporary file, verifies the decoded DLL's size and SHA-256, and publishes it atomically.
"""
from __future__ import annotations

import hashlib
import lzma
import os
import subprocess
import time
from typing import Any, Callable, Dict, Optional

from . import paths
from .constants import AMD_USER_AGENT, RECIPE

CHUNK = 1 << 20
DEADLINE_S = 1800
Progress = Optional[Callable[[float, str], None]]


class Cancelled(BaseException):
    """Raised on SIGTERM so generic `except Exception` handlers never swallow cancellation."""


class FetchError(RuntimeError):
    pass


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def is_valid(path: str = paths.DLL_PATH, recipe: Dict[str, Any] = RECIPE) -> bool:
    try:
        return os.path.getsize(path) == int(recipe["dll_size"]) and sha256_file(path) == str(recipe["sha256"])
    except OSError:
        return False


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def decode_range(packed_path: str, dest: str, recipe: Dict[str, Any] = RECIPE,
                 progress: Progress = None) -> str:
    """Verify packed_sha256, stream-decode the LZMA2+BCJ range into `dest`, and verify dll_size + sha256."""
    if os.path.getsize(packed_path) != int(recipe["packed_size"]):
        raise FetchError("downloaded range size does not match the AMD recipe")
    if sha256_file(packed_path) != str(recipe["packed_sha256"]):
        raise FetchError("checksum mismatch on AMD package range; a new recipe is needed")
    if progress:
        progress(82.0, "Decoding amdxcffx64.dll")

    decoder = lzma.LZMADecompressor(
        lzma.FORMAT_RAW,
        filters=[
            {"id": lzma.FILTER_X86, "start_offset": int(recipe["unpacked_offset"]) % (1 << 32)},
            {"id": lzma.FILTER_LZMA2, "dict_size": int(recipe["dict_size"])},
        ],
    )
    skip = int(recipe["dll_offset"])
    target_size = int(recipe["dll_size"])
    got = 0
    digest = hashlib.sha256()
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    tmp = f"{dest}.tmp-{os.getpid()}-{os.urandom(4).hex()}"
    try:
        with open(packed_path, "rb") as src, open(tmp, "wb") as dst:
            while got < target_size:
                chunk = src.read(CHUNK)
                if not chunk:
                    raise FetchError("AMD range ended before amdxcffx64.dll was complete")
                try:
                    data = decoder.decompress(chunk)
                except lzma.LZMAError as e:
                    raise FetchError(f"AMD package does not match the recipe ({e})") from e
                if skip:
                    cut = min(skip, len(data))
                    skip -= cut
                    data = data[cut:]
                if data:
                    take = data[: target_size - got]
                    dst.write(take)
                    digest.update(take)
                    got += len(take)
                    if progress:
                        pct = 82.0 + 17.0 * (got / target_size)
                        progress(min(99.0, pct), f"Decoding {got / 1e6:.1f} / {target_size / 1e6:.1f} MB")
        if digest.hexdigest() != str(recipe["sha256"]):
            raise FetchError("decoded DLL checksum mismatch; a new recipe is needed")
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
    except BaseException:
        _unlink(tmp)
        raise
    if progress:
        progress(100.0, f"AMD FSR {recipe['fsr']} ready")
    return digest.hexdigest()


def fetch(dest: str = paths.DLL_PATH, recipe: Dict[str, Any] = RECIPE, progress: Progress = None) -> str:
    """Download the pinned AMD Adrenalin byte range over HTTPS, verify and decode amdxcffx64.dll."""
    url = str(recipe["url"])
    if not url.startswith("https://drivers.amd.com/"):
        raise FetchError(f"refusing unexpected AMD download URL: {url}")
    first = int(recipe["packed_offset"])
    size = int(recipe["packed_size"])
    last_byte = first + size - 1
    os.makedirs(paths.TMP_DIR, exist_ok=True)
    packed = os.path.join(paths.TMP_DIR, f"amd-range-{os.getpid()}.bin")
    _unlink(packed)
    cmd = [
        "curl", "-fsSL",
        "--retry", "3", "--retry-delay", "2",
        "--connect-timeout", "15",
        "--max-time", str(DEADLINE_S),
        "--max-filesize", str(size + (1 << 20)),
        "--range", f"{first}-{last_byte}",
        "-A", AMD_USER_AGENT,
        "-H", f"Referer: {recipe.get('referer', 'https://www.amd.com/')}",
        "-o", packed,
        url,
    ]
    if progress:
        progress(1.0, f"Downloading from AMD ({size / 1e6:.1f} MB)")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    last_pct = -1.0
    try:
        while proc.poll() is None:
            time.sleep(0.4)
            if progress:
                try:
                    done = os.path.getsize(packed)
                except OSError:
                    done = 0
                pct = min(80.0, 80.0 * done / size)
                if pct - last_pct >= 1.0:
                    last_pct = pct
                    progress(pct, f"{done / 1e6:.1f} / {size / 1e6:.1f} MB")
    except BaseException:
        proc.kill()
        proc.wait()
        _unlink(packed)
        raise
    try:
        if proc.returncode != 0:
            err = (proc.stderr.read() if proc.stderr else "").strip()[-240:]
            raise FetchError(f"AMD download failed (curl rc={proc.returncode}): {err}")
        return decode_range(packed, dest, recipe, progress)
    finally:
        _unlink(packed)
