"""Tests for the FSR 4 module (py_modules/allyfsr4 and py_modules/allycompanion/modules/fsr4.py)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import lzma
import os
import time

import pytest

from allycompanion import conflicts
from allycompanion.module import Context
from allycompanion.modules import fsr4 as fsr4_mod
from allyfsr4 import constants, dll, games, gpu, install, paths as fsr4_paths


def _module(cfg=None):
    m = fsr4_mod.Fsr4()

    async def emit(ev, payload):
        pass

    m.bind({**fsr4_mod.Fsr4.defaults, **(cfg or {})}, Context(lambda: None, emit))
    return m


# ------------------------------------------------------------------ GPU detection & model rules

def test_gpu_model_selection_and_detection(tmp_path):
    assert gpu.expected_model(150, 20) == "INT8_LITE" and gpu.is_verified(150, 20)  # Radeon 890M (Xbox Ally X)
    assert gpu.expected_model(150, 0xC4) == "INT8"  # Strix Halo
    assert gpu.expected_model(152, 1) == "FP8"  # RDNA 4
    assert gpu.expected_model(148, 1) is None  # RDNA 3 APU (Z1 Extreme / 780M): no official FSR4 model

    dri = tmp_path / "dri"
    sysfs = tmp_path / "drm"
    dri.mkdir()
    (dri / "renderD128").write_text("")
    dev = sysfs / "renderD128" / "device"
    dev.mkdir(parents=True)
    (dev / "vendor").write_text("0x1002\n")
    (dev / "device").write_text("0x150e\n")

    info = gpu.detect(str(dri), str(sysfs), query=lambda _node: (0x150E, 150, 20))
    assert info is not None and info["model"] == "INT8_LITE" and info["arch"] == "RDNA 3.5" and info["verified"]

    # Fallback to KNOWN table if ioctl fails
    info2 = gpu.detect(str(dri), str(sysfs), query=lambda _node: (_ for _ in ()).throw(OSError("no ioctl")))
    assert info2 is not None and info2["family"] == 150 and info2["rev"] == 20


# ------------------------------------------------------------------ launch options

def test_launch_options_merge_and_restore():
    assert install.with_token("") == "WINEDLLOVERRIDES=amdxc64=n,b %command%"
    assert install.with_token("", watermark=True) == "WINEDLLOVERRIDES=amdxc64=n,b FSR_WATERMARK=1 %command%"
    assert install.has_token("WINEDLLOVERRIDES=amdxc64=n,b %command%")

    existing = 'WINEDLLOVERRIDES="version=n,b" /home/deck/.local/bin/mako-run %command% --skip'
    applied = install.with_token(existing)
    assert 'WINEDLLOVERRIDES="version=n,b;amdxc64=n,b"' in applied
    assert applied.endswith("/home/deck/.local/bin/mako-run %command% --skip")
    assert install.has_token(applied)

    # Exact restore when user did not touch launch options since enable
    assert install.without_token(applied, existing, applied) == existing
    # Selective strip when user added another flag meanwhile
    edited = applied + " -windowed"
    stripped = install.without_token(edited, existing, applied)
    assert "amdxc64" not in stripped and "WINEDLLOVERRIDES=version=n,b" in stripped and "-windowed" in stripped
    assert install.without_token("WINEDLLOVERRIDES=amdxc64=n,b %command%", "", "WINEDLLOVERRIDES=amdxc64=n,b %command%") == ""


# ------------------------------------------------------------------ safe install, rollback, repair, legacy import

def test_enable_disable_refuses_foreign_and_keeps_modified(tmp_path):
    shim = tmp_path / "amdxc64.dll"
    ffx = tmp_path / "amdxcffx64.dll"
    manifest = tmp_path / "manifest.json"
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    shim.write_bytes(b"SHIM-BYTES")
    ffx.write_bytes(b"FFX-BYTES")
    gpu_info = {"device": 0x150E, "family": 150, "rev": 20}

    # Foreign file of same name stops install
    (game_dir / constants.SHIM_NAME).write_bytes(b"FOREIGN-MOD")
    with pytest.raises(install.InstallError, match="refusing to overwrite"):
        install.enable_game("1091500", str(game_dir), gpu_info, manifest_path=str(manifest),
                            dll_path=str(ffx), shim_path=str(shim))
    (game_dir / constants.SHIM_NAME).unlink()

    # Clean enable: places 3 files and hardlinks amdxcffx64.dll on same FS
    res = install.enable_game("1091500", str(game_dir), gpu_info, launch_options="", manifest_path=str(manifest),
                              dll_path=str(ffx), shim_path=str(shim))
    assert res["launchOptions"] == "WINEDLLOVERRIDES=amdxc64=n,b %command%"
    assert (game_dir / constants.GPU_NAME).read_text() == "5390 150 20\n"
    assert os.stat(game_dir / constants.FFX_NAME).st_ino == os.stat(ffx).st_ino

    # Repair re-creates a file deleted by a game update
    (game_dir / constants.SHIM_NAME).unlink()
    rep = install.repair_all(gpu_info, manifest_path=str(manifest), dll_path=str(ffx), shim_path=str(shim))
    assert rep["repaired"] == ["1091500"] and not rep["failed"] and (game_dir / constants.SHIM_NAME).is_file()

    # If a user replaced amdxc64.dll later, disable leaves it untouched and reports it in kept
    (game_dir / constants.SHIM_NAME).write_bytes(b"USER-REPLACED")
    dis = install.disable_game("1091500", res["launchOptions"], manifest_path=str(manifest))
    assert dis["launchOptions"] == "" and dis["kept"] == [constants.SHIM_NAME]
    assert (game_dir / constants.SHIM_NAME).read_bytes() == b"USER-REPLACED"
    assert not (game_dir / constants.FFX_NAME).exists() and not (game_dir / constants.GPU_NAME).exists()


def test_import_legacy_adopts_verified_dll_and_manifest(tmp_path, monkeypatch):
    legacy_data = tmp_path / "legacy_data"
    legacy_settings = tmp_path / "legacy_settings"
    legacy_data.mkdir()
    legacy_settings.mkdir()
    payload = b"AMD-FSR4-DLL-DATA"
    sha = hashlib.sha256(payload).hexdigest()
    (legacy_data / constants.FFX_NAME).write_bytes(payload)
    (legacy_settings / "manifest.json").write_text(json.dumps({
        "1091500": {"target_dir": "/games/cp", "files": {"amdxc64.dll": "abc"}, "launch_original": "", "launch_applied": "x"},
    }))
    monkeypatch.setitem(constants.RECIPE, "dll_size", len(payload))
    monkeypatch.setitem(constants.RECIPE, "sha256", sha)

    dst_dll = tmp_path / "new" / constants.FFX_NAME
    dst_manifest = tmp_path / "new" / "manifest.json"
    out = install.import_legacy(with_manifest=True, legacy_data=str(legacy_data), legacy_settings=str(legacy_settings),
                                dll_path=str(dst_dll), manifest_path=str(dst_manifest))
    assert out["imported"] == ["dll", "manifest(1)"]
    assert dst_dll.read_bytes() == payload and "1091500" in install.load_manifest(str(dst_manifest))


# ------------------------------------------------------------------ LZMA2+BCJ range decoding

def test_decode_range_verifies_packed_and_unpacked_hashes(tmp_path):
    prefix = b"P" * 128
    fake_dll = b"MZ" + os.urandom(4096)
    raw = prefix + fake_dll
    comp = lzma.LZMACompressor(lzma.FORMAT_RAW, filters=[
        {"id": lzma.FILTER_X86, "start_offset": 0},
        {"id": lzma.FILTER_LZMA2, "dict_size": 1 << 20},
    ])
    packed_bytes = comp.compress(raw) + comp.flush()
    packed_file = tmp_path / "range.bin"
    packed_file.write_bytes(packed_bytes)
    recipe = {
        "fsr": "4.1.2",
        "packed_size": len(packed_bytes),
        "packed_sha256": hashlib.sha256(packed_bytes).hexdigest(),
        "unpacked_offset": 0,
        "dict_size": 1 << 20,
        "dll_offset": len(prefix),
        "dll_size": len(fake_dll),
        "sha256": hashlib.sha256(fake_dll).hexdigest(),
    }
    dest = tmp_path / "amdxcffx64.dll"
    digest = dll.decode_range(str(packed_file), str(dest), recipe)
    assert digest == recipe["sha256"] and dest.read_bytes() == fake_dll

    with pytest.raises(dll.FetchError, match="checksum mismatch"):
        dll.decode_range(str(packed_file), str(tmp_path / "bad.dll"), {**recipe, "packed_sha256": "0" * 64})


# ------------------------------------------------------------------ Steam library scanner & verdicts

def test_scan_steam_finds_ffx_and_anticheat(tmp_path):
    steam = tmp_path / "Steam"
    steamapps = steam / "steamapps"
    steamapps.mkdir(parents=True)
    (steamapps / "appmanifest_1091500.acf").write_text(
        '"AppState"\n{\n  "appid" "1091500"\n  "name" "Cyberpunk 2077"\n  "installdir" "Cyberpunk 2077"\n}\n'
    )
    (steamapps / "appmanifest_999.acf").write_text(
        '"AppState"\n{\n  "appid" "999"\n  "name" "Online Shooter"\n  "installdir" "Shooter"\n}\n'
    )
    cp_dir = steamapps / "common" / "Cyberpunk 2077" / "bin" / "x64"
    cp_dir.mkdir(parents=True)
    (cp_dir / "amd_fidelityfx_dx12.dll").write_bytes(b"not-a-pe")
    sh_dir = steamapps / "common" / "Shooter"
    (sh_dir / "EasyAntiCheat").mkdir(parents=True)
    (sh_dir / "amd_fidelityfx_loader_dx12.dll").write_bytes(b"not-a-pe")

    found = games.scan_steam(str(steam))
    by_id = {g["appId"]: g for g in found}
    assert set(by_id) == {"1091500", "999"}
    assert by_id["1091500"]["anticheat"] is False and by_id["999"]["anticheat"] is True


def test_verdicts_and_utc_epoch():
    assert install.utc_iso_to_epoch("1970-01-01T00:00:00Z") == 0
    assert install.utc_iso_to_epoch("2026-12-22T21:27:52Z") == 1797974872
    assert install.verdict({"ffx_requested": True, "active": "INT8_LITE", "provider": "4.1.2 *"})[0] == "ok"
    assert install.verdict({"ffx_requested": True, "dll_loaded": True, "family": 150, "last_hr": "0x80070057"})[0] == "failed"
    assert install.verdict({"ffx_requested": False})[0] == "unused"
    now = time.time()
    assert install.session_verdict(None, now, "FOO=1 %command%", managed=True)[0] == "failed"
    assert install.session_verdict(None, now, "WINEDLLOVERRIDES=amdxc64=n,b %command%", managed=True)[0] == "unused"


# ------------------------------------------------------------------ backend module & conflicts

def test_fsr4_module_security_and_conflicts(tmp_path, monkeypatch):
    assert "FSR4 Injector" in conflicts.COVERS and conflicts.COVERS["FSR4 Injector"] == ["fsr4"]
    shim = tmp_path / "amdxc64.dll"
    shim.write_bytes(b"x")
    monkeypatch.setattr(fsr4_paths, "SHIM_PATH", str(shim))
    m = _module()
    m._gpu = {"device": 0x150E, "family": 150, "rev": 20, "arch": "RDNA 3.5", "model": "INT8_LITE",
              "modelName": "INT8 Lite", "verified": True}
    m._gpu_checked = True
    assert m.supported() == (True, "")

    # Untrusted targetDir not in scanned library is refused
    m._scanned = True
    m._games = [{"appId": "1091500", "name": "CP", "targetDir": "/games/cp"}]
    with pytest.raises(ValueError, match="not in the scanned library"):
        asyncio.run(m.enable_game("1091500", "/etc"))
    with pytest.raises(ValueError, match="unexpected app id"):
        asyncio.run(m.enable_game("../evil", "/games/cp"))

    # Unsupported GPU (RDNA 3 APU / Z1 Extreme) reports not_supported
    m._gpu = {"device": 0x15BF, "family": 148, "rev": 1, "arch": "RDNA 3 APU", "model": None,
              "modelName": "", "verified": False}
    assert not m.supported()[0]
