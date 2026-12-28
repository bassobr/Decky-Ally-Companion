"""Unit tests for Phase 2: Manual PPT limits (SPL/SPPT/FPPT), AC/battery PPT split,
operating-mode presets, GPU performance level / manual clock, and per-game PPT/GPU overrides."""
from __future__ import annotations

import asyncio
import os

import pytest

from allycompanion import paths, sysfs
from allycompanion.module import Context
from allycompanion.modules import power, profiles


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


def _setup_ppt_sysroot(root):
    _write(root, "sys/firmware/acpi/platform_profile", "balanced\n")
    _write(root, "sys/class/power_supply/AC0/type", "Mains\n")
    _write(root, "sys/class/power_supply/AC0/online", "1\n")
    for attr, (lo, hi, df, cur) in (
        ("ppt_pl1_spl", (7, 35, 35, 35)),
        ("ppt_pl2_sppt", (14, 45, 45, 45)),
        ("ppt_pl3_fppt", (19, 55, 55, 55)),
    ):
        base = f"sys/class/firmware-attributes/asus-armoury/attributes/{attr}"
        _write(root, f"{base}/min_value", f"{lo}\n")
        _write(root, f"{base}/max_value", f"{hi}\n")
        _write(root, f"{base}/default_value", f"{df}\n")
        _write(root, f"{base}/current_value", f"{cur}\n")


@pytest.fixture
def sysroot(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SYSROOT", str(tmp_path))
    _setup_ppt_sysroot(str(tmp_path))
    return str(tmp_path)


def test_clean_ppt_enforces_bounds_and_monotonic_order(sysroot):
    b = power.ppt_bounds()
    assert b["spl"]["min"] == 7 and b["spl"]["max"] == 35
    assert b["fppt"]["max"] == 55

    # SPL > SPPT > FPPT gets normalized monotonically within hardware limits
    cleaned = power.clean_ppt({"spl": 30, "sppt": 20, "fppt": 25}, b)
    assert cleaned == {"spl": 30, "sppt": 30, "fppt": 30}

    # Out-of-range values clamp cleanly
    clamped = power.clean_ppt({"spl": 1, "sppt": 999, "fppt": 999}, b)
    assert clamped == {"spl": 7, "sppt": 45, "fppt": 55}
    assert power.clean_ppt({}, b) is None


def test_manual_ppt_split_ac_battery_and_restore_defaults(sysroot, monkeypatch):
    monkeypatch.setattr(power, "available_profiles", lambda: ["low-power", "balanced", "performance"])
    monkeypatch.setattr(power, "get_perf_profile", lambda: "performance")
    monkeypatch.setattr(power, "set_perf_profile", lambda p: None)

    m = _mod(power.Power, {
        "manualPpt": True,
        "splitPptAcBattery": True,
        "pptAc": {"spl": 30, "sppt": 40, "fppt": 50},
        "pptBattery": {"spl": 15, "sppt": 20, "fppt": 25},
    })
    asyncio.run(m.apply())
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value")) == 30
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl2_sppt/current_value")) == 40
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl3_fppt/current_value")) == 50

    # Unplug -> switches to battery PPT limits
    _write(sysroot, "sys/class/power_supply/AC0/online", "0\n")
    asyncio.run(m._on_power({"SUBSYSTEM": "power_supply"}))
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value")) == 15
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl2_sppt/current_value")) == 20
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl3_fppt/current_value")) == 25

    # Restore defaults
    asyncio.run(m.restore_ppt_defaults())
    assert m.cfg["manualPpt"] is False
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value")) == 35
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl3_fppt/current_value")) == 55


def test_set_mode_presets_and_gpu_control(sysroot, monkeypatch):
    state = {"profile": "balanced", "gpu_level": "auto", "gpu_clk": 600}
    monkeypatch.setattr(power, "PROFILE_SETTLE_S", 0.0)
    monkeypatch.setattr(power, "available_profiles", lambda: ["low-power", "balanced", "performance"])
    monkeypatch.setattr(power, "get_perf_profile", lambda: state["profile"])
    monkeypatch.setattr(power, "set_perf_profile", lambda p: state.__setitem__("profile", p))
    monkeypatch.setattr(power, "apply_gpu", lambda lvl, clk=None: (
        state.__setitem__("gpu_level", lvl),
        state.__setitem__("gpu_clk", clk) if clk is not None else None,
    ))
    monkeypatch.setattr(power, "gpu_info", lambda: {
        "supported": True, "availableLevels": ["auto", "low", "high", "manual", "profile_peak"],
        "currentLevel": state["gpu_level"], "currentClockMHz": state["gpu_clk"],
        "clockMinMHz": 600, "clockMaxMHz": 2900,
    })

    m = _mod(power.Power, {"ppt": {"spl": 18, "sppt": 24, "fppt": 30}})
    asyncio.run(m.set_mode("turbo"))
    assert state["profile"] == "performance"
    assert m.cfg["turbo"] is True and m.cfg["manualPpt"] is False
    # Turbo must NOT overwrite the user's saved custom PPT values
    assert m.cfg["ppt"] == {"spl": 18, "sppt": 24, "fppt": 30}
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value")) == 35
    assert m.details()["activeMode"] == "turbo"

    # Switching back to custom restores the user's untouched custom PPT
    asyncio.run(m.set_mode("custom"))
    assert m.cfg["turbo"] is False and m.cfg["manualPpt"] is True
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value")) == 18
    assert m.details()["activeMode"] == "custom"

    # Switching from custom to performance (same SteamOS profile) must restore firmware PPT defaults
    asyncio.run(m.set_mode("performance"))
    assert m.cfg["manualPpt"] is False and m.cfg["turbo"] is False
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value")) == 35
    assert m.details()["activeMode"] == "performance"

    asyncio.run(m.set_mode("silent"))
    assert state["profile"] == "low-power"
    assert m.cfg["manualPpt"] is False
    assert m.details()["activeMode"] == "silent"

    # Manual GPU clock
    asyncio.run(m.change_options({"gpuControl": True, "gpuLevel": "manual", "gpuClockMHz": 1800}))
    assert state["gpu_level"] == "manual" and state["gpu_clk"] == 1800

    # Disabling GPU control restores auto
    asyncio.run(m.change_options({"gpuControl": False}))
    assert state["gpu_level"] == "auto"


def test_per_game_ppt_and_gpu_overrides(sysroot, monkeypatch):
    gpu_calls = []
    monkeypatch.setattr(power, "available_profiles", lambda: ["low-power", "balanced", "performance"])
    monkeypatch.setattr(power, "get_perf_profile", lambda: "performance")
    monkeypatch.setattr(power, "set_perf_profile", lambda p: None)
    monkeypatch.setattr(power, "apply_gpu", lambda lvl, clk=None: gpu_calls.append((lvl, clk)))
    monkeypatch.setattr(profiles, "get_perf_profile", lambda: "performance")
    monkeypatch.setattr(profiles, "set_perf_profile", lambda p: None)

    ctx = Context(lambda: None, _emit)
    pw = _mod(power.Power, {"manualPpt": False, "gpuControl": False}, ctx)
    pr = _mod(profiles.Profiles, {}, ctx)
    ctx.modules = {"power": pw, "profiles": pr}

    # Save per-game PPT & GPU profile
    asyncio.run(pr.set_app("420", "ppt", {"spl": 18, "sppt": 24, "fppt": 30}, name="Test Game"))
    asyncio.run(pr.set_app("420", "gpu", {"level": "manual", "clockMHz": 1500}, name="Test Game"))

    # Start game -> applies per-game PPT and GPU
    asyncio.run(pr.on_app_changed("420"))
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value")) == 18
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl3_fppt/current_value")) == 30
    assert gpu_calls[-1] == ("manual", 1500)

    # Exit game -> restores firmware PPT defaults & GPU auto
    asyncio.run(pr.on_app_changed(None))
    assert sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value")) == 35
    assert gpu_calls[-1] == ("auto", None)


def test_write_ppt_never_inverts_caps_during_transition(sysroot, monkeypatch):
    # Start at 15 / 20 / 50 and transition to 25 / 30 / 35 (mixed raise + lower)
    _write(sysroot, f"{power.ARMOURY}/ppt_pl1_spl/current_value", "15\n")
    _write(sysroot, f"{power.ARMOURY}/ppt_pl2_sppt/current_value", "20\n")
    _write(sysroot, f"{power.ARMOURY}/ppt_pl3_fppt/current_value", "50\n")

    real_write = sysfs.write_str
    snapshots = []

    def checked_write(path, value):
        real_write(path, value)
        spl = sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl1_spl/current_value"))
        sppt = sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl2_sppt/current_value"))
        fppt = sysfs.read_int(sysfs.p(f"{power.ARMOURY}/ppt_pl3_fppt/current_value"))
        assert spl <= sppt <= fppt, f"inverted PPT state: {spl}/{sppt}/{fppt}"
        snapshots.append((spl, sppt, fppt))

    monkeypatch.setattr(sysfs, "write_str", checked_write)
    power.write_ppt({"spl": 25, "sppt": 30, "fppt": 35})
    assert snapshots[-1] == (25, 30, 35)
    # Also test full lowering 25/30/35 -> 10/14/19
    power.write_ppt({"spl": 10, "sppt": 14, "fppt": 19})
    assert snapshots[-1] == (10, 14, 19)

