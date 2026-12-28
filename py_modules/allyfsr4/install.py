"""Safe installation, rollback, launch-options merging and session verification for FSR 4.

Every file placed into a game directory is recorded in `manifest.json` with its SHA-256 digest and
is deleted only while its digest still matches. Foreign files of the same name are never overwritten.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shlex
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

from . import paths
from .constants import ENTRY, FFX_NAME, GPU_NAME, RECIPE, SHIM_NAME, STATUS_NAME, TOKEN, WATERMARK

_OVERRIDES = re.compile(r"""^WINEDLLOVERRIDES=(["']?)(.*)\1$""")
_ISO_UTC = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")


class InstallError(RuntimeError):
    pass


# ------------------------------------------------------------------ hashing & atomic IO

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_bytes(path: str, data: bytes, mode: int = 0o644) -> None:
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f".{os.path.basename(path)}.tmp-{os.getpid()}-{os.urandom(4).hex()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _link_or_copy(src: str, dst: str) -> None:
    """Hardlink when on the same filesystem (saves ~85 MB per game), else atomic copy."""
    try:
        os.link(src, dst)
        return
    except OSError as e:
        if e.errno not in (errno.EXDEV, errno.EPERM, errno.EACCES, errno.EMLINK, errno.EOPNOTSUPP):
            raise
    with open(src, "rb") as f:
        _atomic_write_bytes(dst, f.read(), 0o644)


# ------------------------------------------------------------------ launch options

def launch_prefix(watermark: bool = False) -> str:
    return f"{TOKEN} {WATERMARK}" if watermark else TOKEN


def _split_words(opts: str) -> List[str]:
    if not opts or not opts.strip():
        return []
    try:
        return shlex.split(opts, posix=True)
    except ValueError:
        return opts.split()


def _format_words(words: List[str]) -> str:
    out = []
    for w in words:
        if not w:
            continue
        if _OVERRIDES.match(w):
            out.append(w)
        elif any(c.isspace() or c in '"\';&|' for c in w):
            out.append(shlex.quote(w))
        else:
            out.append(w)
    return " ".join(out)


def _override_entries(word: str) -> Optional[List[str]]:
    m = _OVERRIDES.match(word)
    if not m:
        return None
    return [e for e in m.group(2).split(";") if e]


def _without_amdxc64(entries: List[str]) -> List[str]:
    kept = []
    for entry in entries:
        dlls, sep, mode = entry.partition("=")
        rest = [d for d in dlls.split(",") if d and d.lower() != "amdxc64"]
        if rest:
            kept.append(",".join(rest) + sep + mode)
    return kept


def _overrides_word(entries: List[str]) -> str:
    val = ";".join(entries)
    return f'WINEDLLOVERRIDES="{val}"' if ";" in val else f"WINEDLLOVERRIDES={val}"


def has_token(launch_options: str) -> bool:
    for word in _split_words(launch_options):
        entries = _override_entries(word)
        if entries is None:
            continue
        for e in entries:
            dlls, _, mode = e.partition("=")
            if any(d.lower() == "amdxc64" for d in dlls.split(",")) and "n" in mode.lower():
                return True
    return False


def with_token(launch_options: str, watermark: bool = False) -> str:
    """Merge `amdxc64=n,b` (and optionally `FSR_WATERMARK=1`) into a game's Steam launch options."""
    words = [w for w in _split_words(launch_options) if w != WATERMARK]
    if not words:
        return f"{launch_prefix(watermark)} %command%"
    if "%command%" not in words:
        words = ["%command%", *words]
    cmd_idx = words.index("%command%")
    prefix, suffix = words[:cmd_idx], words[cmd_idx:]
    updated = False
    new_prefix = []
    for w in prefix:
        entries = _override_entries(w)
        if entries is not None and not updated:
            cleaned = _without_amdxc64(entries)
            cleaned.append(ENTRY)
            new_prefix.append(_overrides_word(cleaned))
            updated = True
        else:
            new_prefix.append(w)
    if not updated:
        new_prefix = [TOKEN, *new_prefix]
    if watermark:
        new_prefix.append(WATERMARK)
    return _format_words(new_prefix + suffix)


def without_token(launch_options: str, original: str = "", applied: Optional[str] = None) -> str:
    """Restore `original` if unchanged since `applied`, else strip only our entry and watermark."""
    cur = (launch_options or "").strip()
    if applied is not None and cur == applied.strip():
        return (original or "").strip()
    words = _split_words(cur)
    out = []
    for w in words:
        if w == WATERMARK:
            continue
        entries = _override_entries(w)
        if entries is not None:
            kept = _without_amdxc64(entries)
            if kept:
                out.append(_overrides_word(kept))
            continue
        out.append(w)
    if out == ["%command%"]:
        return ""
    return _format_words(out)


# ------------------------------------------------------------------ manifest

def validate_manifest(data: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(data, dict):
        raise ValueError("manifest must be a JSON object")
    out: Dict[str, Dict[str, Any]] = {}
    for appid, entry in data.items():
        if (
            not isinstance(appid, str)
            or not appid.isdigit()
            or not isinstance(entry, dict)
            or not isinstance(entry.get("target_dir"), str)
            or not isinstance(entry.get("files"), dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in entry["files"].items())
        ):
            raise ValueError(f"invalid manifest entry {appid!r}")
        out[appid] = dict(entry)
    return out


def load_manifest(path: str = paths.MANIFEST_PATH) -> Dict[str, Dict[str, Any]]:
    for candidate in (path, path + ".last-good"):
        if not os.path.exists(candidate):
            continue
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                return validate_manifest(json.load(f))
        except (OSError, ValueError):
            continue
    return {}


def save_manifest(entries: Dict[str, Dict[str, Any]], path: str = paths.MANIFEST_PATH) -> None:
    validated = validate_manifest(entries)
    payload = (json.dumps(validated, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write_bytes(path, payload, 0o600)
    _atomic_write_bytes(path + ".last-good", payload, 0o600)


# ------------------------------------------------------------------ file operations

def _gpu_file_bytes(gpu_info: Dict[str, Any]) -> bytes:
    return f"{int(gpu_info['device'])} {int(gpu_info['family'])} {int(gpu_info['rev'])}\n".encode("ascii")


def _safe_remove_files(entry: Dict[str, Any]) -> List[str]:
    """Delete only files whose SHA-256 still matches what we recorded; returns names kept."""
    target_dir = entry["target_dir"]
    kept: List[str] = []
    for name, expected_sha in entry.get("files", {}).items():
        if os.path.basename(name) != name or name in ("", ".", ".."):
            continue
        p = os.path.join(target_dir, name)
        if not os.path.lexists(p):
            continue
        try:
            if os.path.islink(p) or sha256_file(p) != expected_sha:
                kept.append(name)
                continue
            os.unlink(p)
        except OSError:
            kept.append(name)
    status_p = os.path.join(target_dir, STATUS_NAME)
    if os.path.isfile(status_p) and not os.path.islink(status_p):
        try:
            os.unlink(status_p)
        except OSError:
            pass
    return kept


def enable_game(
    appid: str,
    target_dir: str,
    gpu_info: Dict[str, Any],
    launch_options: str = "",
    watermark: bool = False,
    managed: bool = True,
    manifest_path: str = paths.MANIFEST_PATH,
    dll_path: str = paths.DLL_PATH,
    shim_path: str = paths.SHIM_PATH,
) -> Dict[str, Any]:
    """Place amdxc64.dll, amdxcffx64.dll and fsr4injector.gpu into `target_dir` and update manifest."""
    if not str(appid).isdigit():
        raise InstallError(f"unexpected app id {appid!r}")
    if not os.path.isdir(target_dir):
        raise InstallError(f"game directory not found: {target_dir}")
    if not os.path.isfile(shim_path):
        raise InstallError("amdxc64.dll shim is missing from the plugin")
    if not os.path.isfile(dll_path):
        raise InstallError("AMD FSR 4 library not downloaded yet")

    entries = load_manifest(manifest_path)
    existing = entries.get(appid)
    known_hashes = existing.get("files", {}) if existing and existing.get("target_dir") == target_dir else {}
    shim_sha = sha256_file(shim_path)
    ffx_sha = sha256_file(dll_path)
    gpu_bytes = _gpu_file_bytes(gpu_info)
    gpu_sha = hashlib.sha256(gpu_bytes).hexdigest()

    # Refuse to overwrite any foreign file of the same name.
    expected_map = {SHIM_NAME: shim_sha, FFX_NAME: ffx_sha, GPU_NAME: gpu_sha}
    for name, want_sha in expected_map.items():
        dst = os.path.join(target_dir, name)
        if os.path.lexists(dst):
            if os.path.islink(dst):
                raise InstallError(f"{name} already exists as a symlink in {target_dir}; refusing to touch it")
            cur_sha = sha256_file(dst)
            if cur_sha != want_sha and cur_sha != known_hashes.get(name):
                raise InstallError(f"{name} already exists in {target_dir} (another mod or game file); refusing to overwrite")

    placed: List[str] = []
    try:
        for name, src in ((SHIM_NAME, shim_path), (FFX_NAME, dll_path)):
            dst = os.path.join(target_dir, name)
            if os.path.exists(dst) and sha256_file(dst) == expected_map[name]:
                continue
            if os.path.exists(dst):
                os.unlink(dst)
            if name == FFX_NAME:
                _link_or_copy(src, dst)
            else:
                with open(src, "rb") as f:
                    _atomic_write_bytes(dst, f.read(), 0o644)
            placed.append(dst)
        gpu_dst = os.path.join(target_dir, GPU_NAME)
        if not (os.path.exists(gpu_dst) and sha256_file(gpu_dst) == gpu_sha):
            _atomic_write_bytes(gpu_dst, gpu_bytes, 0o644)
            placed.append(gpu_dst)
    except BaseException:
        for p in placed:
            try:
                os.unlink(p)
            except OSError:
                pass
        raise

    new_opts = with_token(launch_options, watermark=watermark) if managed else (launch_options or "").strip()
    orig_opts = existing.get("launch_original", launch_options) if existing else (launch_options or "").strip()
    entry: Dict[str, Any] = {
        "target_dir": target_dir,
        "files": expected_map,
        "launch_original": orig_opts,
        "launch_applied": new_opts if managed else None,
        "enabled_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": "native",
    }
    entries[appid] = entry
    save_manifest(entries, manifest_path)
    return {"launchOptions": new_opts, "entry": entry}


def disable_game(
    appid: str,
    launch_options: str = "",
    manifest_path: str = paths.MANIFEST_PATH,
) -> Dict[str, Any]:
    entries = load_manifest(manifest_path)
    entry = entries.get(appid)
    if not entry:
        return {"launchOptions": (launch_options or "").strip(), "kept": []}
    kept = _safe_remove_files(entry)
    if entry.get("launch_applied") is not None:
        restored = without_token(launch_options, entry.get("launch_original", ""), entry.get("launch_applied"))
    else:
        restored = (launch_options or "").strip()
    del entries[appid]
    save_manifest(entries, manifest_path)
    return {"launchOptions": restored, "kept": kept}


def save_launch_options(appid: str, applied: str, manifest_path: str = paths.MANIFEST_PATH) -> None:
    entries = load_manifest(manifest_path)
    if appid in entries:
        entries[appid]["launch_applied"] = applied
        save_manifest(entries, manifest_path)


def repair_all(
    gpu_info: Dict[str, Any],
    manifest_path: str = paths.MANIFEST_PATH,
    dll_path: str = paths.DLL_PATH,
    shim_path: str = paths.SHIM_PATH,
) -> Dict[str, Any]:
    """Re-place any missing or outdated files for every enabled game in the manifest."""
    entries = load_manifest(manifest_path)
    repaired, failed = [], {}
    for appid, entry in list(entries.items()):
        try:
            enable_game(
                appid,
                entry["target_dir"],
                gpu_info,
                launch_options=entry.get("launch_applied") or entry.get("launch_original") or "",
                watermark=WATERMARK in (entry.get("launch_applied") or ""),
                managed=entry.get("launch_applied") is not None,
                manifest_path=manifest_path,
                dll_path=dll_path,
                shim_path=shim_path,
            )
            repaired.append(appid)
        except Exception as e:  # noqa: BLE001
            failed[appid] = str(e)
    return {"repaired": repaired, "failed": failed}


def restore_all(
    manifest_path: str = paths.MANIFEST_PATH,
    current_options: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Remove all placed files for every game in the manifest; returns restored launch options per app."""
    entries = load_manifest(manifest_path)
    cur_map = current_options if isinstance(current_options, dict) else {}
    restored: Dict[str, str] = {}
    kept: Dict[str, List[str]] = {}
    for appid, entry in list(entries.items()):
        cur_opts = cur_map.get(appid)
        if not isinstance(cur_opts, str):
            cur_opts = entry.get("launch_applied") or ""
        res = disable_game(appid, cur_opts, manifest_path=manifest_path)
        if entry.get("launch_applied") is not None:
            restored[appid] = res["launchOptions"]
        if res["kept"]:
            kept[appid] = res["kept"]
    return {"restored": restored, "kept": kept}


def import_legacy(
    with_manifest: bool = False,
    legacy_data: str = paths.LEGACY_DATA_DIR,
    legacy_settings: str = paths.LEGACY_SETTINGS_DIR,
    dll_path: str = paths.DLL_PATH,
    manifest_path: str = paths.MANIFEST_PATH,
) -> Dict[str, Any]:
    """Adopt a verified amdxcffx64.dll (and optionally manifest.json) from FSR4 Injector."""
    imported: List[str] = []
    src_dll = os.path.join(legacy_data, FFX_NAME)
    if not os.path.isfile(dll_path) and os.path.isfile(src_dll):
        try:
            if os.path.getsize(src_dll) == int(RECIPE["dll_size"]) and sha256_file(src_dll) == str(RECIPE["sha256"]):
                os.makedirs(os.path.dirname(dll_path), exist_ok=True)
                _link_or_copy(src_dll, dll_path)
                imported.append("dll")
        except OSError:
            pass
    if with_manifest:
        src_manifest = os.path.join(legacy_settings, "manifest.json")
        if os.path.isfile(src_manifest):
            try:
                old = load_manifest(src_manifest)
                cur = load_manifest(manifest_path)
                added = 0
                for appid, entry in old.items():
                    if appid not in cur:
                        cur[appid] = entry
                        added += 1
                if added:
                    save_manifest(cur, manifest_path)
                    imported.append(f"manifest({added})")
            except (OSError, ValueError):
                pass
    return {"imported": imported}


# ------------------------------------------------------------------ session status & verdicts

def read_status(target_dir: str) -> Optional[Dict[str, Any]]:
    try:
        with open(os.path.join(target_dir, STATUS_NAME), "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def utc_iso_to_epoch(iso: Any) -> Optional[int]:
    """Parse 'YYYY-MM-DDTHH:MM:SSZ' to Unix epoch without needing `calendar` or `datetime`."""
    m = _ISO_UTC.match(str(iso or ""))
    if not m:
        return None
    y, mo, d, hh, mm, ss = (int(x) for x in m.groups())
    # Howard Hinnant's days_from_civil algorithm
    y -= 1 if mo <= 2 else 0
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (mo + (9 if mo <= 2 else -3)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    days = era * 146097 + doe - 719468
    return days * 86400 + hh * 3600 + mm * 60 + ss


def _model_label(status: Dict[str, Any]) -> str:
    prov = str(status.get("provider") or "").strip(" *") or "4"
    return f"FSR {prov} ({status.get('active')})"


def verdict(status: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """Return (ok | unused | failed | unknown, explanation) for a shim status JSON."""
    if not status:
        return "unknown", "Start the game and select AMD FSR as the upscaler once."
    if not status.get("ffx_requested"):
        return "unused", "Select AMD FSR in the game's graphics settings."
    active = status.get("active")
    if active in ("INT8_LITE", "INT8", "INT8_NAVI2", "FP8"):
        return "ok", f"{_model_label(status)} ran in the last session."
    if not status.get("dll_loaded"):
        return "failed", "AMD's FSR 4 library did not load."
    if not status.get("family"):
        return "failed", f"GPU {status.get('gpu', '?')} was not recognised by the shim."
    if status.get("last_hr") == "0x80070057" and not status.get("provider"):
        return "failed", "AMD's FSR 4 library refused the game's FidelityFX DLL (not signed by AMD)."
    if active == "FSR3":
        return "failed", "AMD's library fell back to FSR 3 (check SteamOS/Proton version)."
    return "unknown", "FSR was requested, but the active model could not be determined."


def session_verdict(
    status: Optional[Dict[str, Any]],
    session_start: Optional[float],
    launch_options: str = "",
    managed: bool = True,
) -> Tuple[str, str]:
    """Evaluate a session that just ended; detects when the shim DLL never loaded at all."""
    started = utc_iso_to_epoch((status or {}).get("started"))
    written_this_session = started is not None and session_start is not None and started >= session_start - 5
    if session_start and not written_this_session:
        if launch_options and not has_token(launch_options):
            if not managed:
                return "failed", f"Shim did not load: add {TOKEN} in front of %command% in the game's launch options."
            return "failed", f"Shim did not load: launch options no longer contain {TOKEN}. Toggle the game off and on to repair."
        return "unused", "Shim did not load in this session (game may have run in DX11 or closed in its launcher)."
    return verdict(status)
