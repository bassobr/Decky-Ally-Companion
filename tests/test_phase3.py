"""Unit tests for Phase 3: Per-motor vibration test, stereo speaker chime test,
and unified per-game profile capture_current."""
from __future__ import annotations

import asyncio
import os
import struct

import pytest

from allycompanion import ally_hid, paths
from allycompanion.module import Context
from allycompanion.modules import audio, cpu_boost, emulation, lighting, power, profiles, vibration


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


async def _emit(event, payload):
    pass


def _mod(cls, cfg=None, ctx=None):
    m = cls()
    m.bind({**cls.defaults, **(cfg or {})}, ctx or Context(lambda: None, _emit))
    return m


def test_vibration_test_rejects_invalid_side():
    m = _mod(vibration.Vibration)
    with pytest.raises(ValueError, match="unknown vibration test side"):
        asyncio.run(m.test(duration_ms=200, side="invalid"))


def test_audio_stereo_test_pcm_left_right_and_both():
    left_pcm = audio.Audio._stereo_test_pcm("left", rate=8000)
    right_pcm = audio.Audio._stereo_test_pcm("right", rate=8000)
    both_pcm = audio.Audio._stereo_test_pcm("both", rate=8000)
    assert len(left_pcm) > 0 and len(left_pcm) % 4 == 0
    assert len(right_pcm) > 0 and len(both_pcm) > len(left_pcm)

    # Left-only test must keep right channel strictly silent
    samples_l = [struct.unpack_from("<hh", left_pcm, i) for i in range(0, len(left_pcm), 4)]
    assert any(l != 0 for l, _ in samples_l)
    assert all(r == 0 for _, r in samples_l)

    # Right-only test must keep left channel strictly silent
    samples_r = [struct.unpack_from("<hh", right_pcm, i) for i in range(0, len(right_pcm), 4)]
    assert all(l == 0 for l, _ in samples_r)
    assert any(r != 0 for _, r in samples_r)

    with pytest.raises(ValueError, match="unknown speaker test channel"):
        audio.Audio._stereo_test_pcm("center")


def test_profiles_capture_current_snapshots_all_active_modules(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SYSROOT", str(tmp_path))
    root = str(tmp_path)
    _write(root, "sys/class/dmi/id/sys_vendor", "ASUSTeK COMPUTER INC.\n")
    _write(root, "sys/firmware/acpi/platform_profile", "performance\n")
    _write(root, "sys/devices/system/cpu/cpufreq/boost", "0\n")
    _write(root, "sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq", "3300000\n")
    _write(root, f"{lighting.LED_DIR}/multi_intensity", "0 0 0 0\n")
    _write(root, f"{lighting.LED_DIR}/multi_max_intensity", "16777215 16777215 16777215 16777215\n")
    _write(root, "sys/class/hidraw/hidraw0/device/vibration_intensity", "40 40\n")
    for attr, (lo, hi, df, cur) in (
        ("ppt_pl1_spl", (7, 35, 35, 22)),
        ("ppt_pl2_sppt", (14, 45, 45, 28)),
        ("ppt_pl3_fppt", (19, 55, 55, 34)),
    ):
        base = f"sys/class/firmware-attributes/asus-armoury/attributes/{attr}"
        _write(root, f"{base}/min_value", f"{lo}\n")
        _write(root, f"{base}/max_value", f"{hi}\n")
        _write(root, f"{base}/default_value", f"{df}\n")
        _write(root, f"{base}/current_value", f"{cur}\n")

    monkeypatch.setattr(profiles, "get_perf_profile", lambda: "performance")
    monkeypatch.setattr(profiles, "set_perf_profile", lambda p: None)
    monkeypatch.setattr(power, "available_profiles", lambda: ["low-power", "balanced", "performance"])
    monkeypatch.setattr(power, "get_perf_profile", lambda: "performance")
    monkeypatch.setattr(power, "set_perf_profile", lambda p: None)
    monkeypatch.setattr(power, "apply_gpu", lambda lvl, clk=None: None)
    monkeypatch.setattr(ally_hid, "hidraw_node", lambda: "/dev/hidraw0")

    ctx = Context(lambda: None, _emit)
    emu = _mod(emulation.Emulation, {"mode": "xbox-elite"}, ctx)
    monkeypatch.setattr(emu, "supported", lambda: (True, ""))
    lt = _mod(lighting.Lighting, {"enabled": True, "mode": "static", "color": "#00ff88", "brightness": 70}, ctx)
    vb = _mod(vibration.Vibration, {"enabled": True, "left": 40, "right": 40}, ctx)
    cb = _mod(cpu_boost.CpuBoost, {"enabled": True}, ctx)
    pw = _mod(power.Power, {
        "manualPpt": True, "ppt": {"spl": 22, "sppt": 28, "fppt": 34},
        "gpuControl": True, "gpuLevel": "manual", "gpuClockMHz": 1750,
    }, ctx)
    pr = _mod(profiles.Profiles, {}, ctx)
    ctx.modules = {"emulation": emu, "lighting": lt, "vibration": vb, "cpu_boost": cb, "power": pw, "profiles": pr}

    captured = asyncio.run(pr.capture_current("999", name="Cyberpunk"))
    assert captured["name"] == "Cyberpunk"
    assert captured["controller"] == {"mode": "xbox-elite"}
    assert captured["lighting"]["color"] == "#00ff88" and captured["lighting"]["brightness"] == 70
    assert captured["vibration"] == {"left": 40, "right": 40}
    assert captured["cpuBoost"] == {"boost": False}
    assert captured["performance"] == {"profile": "performance"}
    assert captured["ppt"] == {"spl": 22, "sppt": 28, "fppt": 34}
    assert captured["gpu"] == {"level": "manual", "clockMHz": 1750}
    assert "999" in pr.apps()
