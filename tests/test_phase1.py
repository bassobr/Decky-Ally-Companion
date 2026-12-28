"""Unit tests for Phase 1: Display (Vari-Bright + VRAM), Lighting parity (4-zone, sleep anim, battery dim),
and Power (AC/battery automatic performance profile switching)."""
from __future__ import annotations

import asyncio
import os

import pytest

from allycompanion import ally_hid, dbus, live, paths, sysfs
from allycompanion.module import Context
from allycompanion.modules import display, lighting, power, profiles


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


@pytest.fixture
def sysroot(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SYSROOT", str(tmp_path))
    return str(tmp_path)


# ------------------------------------------------------------------ sysfs helpers

def test_on_ac_detects_mains_usb_and_battery_fallback(sysroot):
    assert sysfs.on_ac() is None
    _write(sysroot, "sys/class/power_supply/AC0/type", "Mains\n")
    _write(sysroot, "sys/class/power_supply/AC0/online", "1\n")
    assert sysfs.on_ac() is True
    _write(sysroot, "sys/class/power_supply/AC0/online", "0\n")
    assert sysfs.on_ac() is False
    _write(sysroot, "sys/class/power_supply/USBC0/type", "USB\n")
    _write(sysroot, "sys/class/power_supply/USBC0/online", "1\n")
    assert sysfs.on_ac() is True


def test_vram_info_and_live_snapshot(sysroot):
    _write(sysroot, "sys/class/drm/card0/device/mem_info_vram_total", str(8192 * 1024 * 1024))
    _write(sysroot, "sys/class/drm/card0/device/mem_info_vram_used", str(1024 * 1024 * 1024))
    _write(sysroot, "sys/class/drm/card0/device/mem_info_gtt_total", str(8192 * 1024 * 1024))
    _write(sysroot, "sys/class/drm/card0/device/mem_info_gtt_used", str(256 * 1024 * 1024))
    _write(sysroot, "sys/class/power_supply/AC0/type", "Mains\n")
    _write(sysroot, "sys/class/power_supply/AC0/online", "1\n")
    info = sysfs.vram_info()
    assert info == {"vramTotalMiB": 8192, "vramUsedMiB": 1024, "gttTotalMiB": 8192, "gttUsedMiB": 256}
    snap = live.snapshot()
    assert snap["vram"] == info
    assert snap["battery"]["onAc"] is True


# ------------------------------------------------------------------ Display module (Vari-Bright)

def test_display_vari_bright_fixed_and_ac_battery_split(sysroot):
    p = "sys/class/drm/card0-eDP-1/amdgpu/panel_power_savings"
    _write(sysroot, p, "0\n")
    _write(sysroot, "sys/class/power_supply/AC0/type", "Mains\n")
    _write(sysroot, "sys/class/power_supply/AC0/online", "1\n")

    m = _mod(display.Display, {"enabled": True, "variBright": 3})
    assert m.supported()[0] is True
    asyncio.run(m.apply())
    assert sysfs.read_int(sysfs.p(p)) == 3
    assert m.is_applied() is True

    # Enable AC/battery split: 0 on AC, 2 on battery
    assert m.set_options({"splitAcBattery": True, "variBrightAc": 0, "variBrightBattery": 2})
    asyncio.run(m.apply())
    assert sysfs.read_int(sysfs.p(p)) == 0

    # Unplug charger -> uevent switches to 2
    _write(sysroot, "sys/class/power_supply/AC0/online", "0\n")
    asyncio.run(m._on_power({"SUBSYSTEM": "power_supply"}))
    assert sysfs.read_int(sysfs.p(p)) == 2
    assert m.details()["variBrightCurrent"] == 2
    assert m.details()["onAc"] is False

    # Revert sets back to 0
    asyncio.run(m.revert())
    assert sysfs.read_int(sysfs.p(p)) == 0


def test_display_normalize_clamps_out_of_range():
    m = _mod(display.Display)
    cfg = {"variBright": 99, "variBrightAc": -5, "variBrightBattery": "bad", "splitAcBattery": 1}
    m.normalize(cfg)
    assert cfg == {"variBright": 4, "variBrightAc": 0, "variBrightBattery": 2, "splitAcBattery": True}


def test_display_handles_ebusy_compositor_lock(sysroot, monkeypatch):
    import errno
    p = "sys/class/drm/card0-eDP-1/amdgpu/panel_power_savings"
    _write(sysroot, p, "0\n")

    writes = []

    def fake_write(path, value):
        writes.append((path, value))
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(sysfs, "write_str", fake_write)
    m = _mod(display.Display, {"enabled": True, "variBright": 2})
    # details() must NEVER write sysfs (preserves conflict no-write guarantee)
    assert m.details()["variBrightLocked"] is False and writes == []
    # apply() detects EBUSY cleanly without raising or setting last_error
    asyncio.run(m.apply())
    d = m.details()
    assert d["variBrightLocked"] is True
    assert "Gamescope" in d["variBrightReason"]
    assert m.last_error == ""
    assert m.refine("not_applied", "", d)[0] == "info"


# ------------------------------------------------------------------ Lighting parity

def test_lighting_per_zone_mcu_and_packed(sysroot, monkeypatch):
    _write(sysroot, f"{lighting.LED_DIR}/multi_intensity", "0 0 0 0\n")
    _write(sysroot, f"{lighting.LED_DIR}/brightness", "128\n")
    _write(sysroot, f"{lighting.LED_DIR}/multi_max_intensity", "255 255 255 255\n")
    _write(sysroot, f"{lighting.LED_DIR}/sleep_animation", "0\n")

    sent = []
    monkeypatch.setattr(ally_hid, "hidraw_node", lambda: "/dev/hidraw9")
    monkeypatch.setattr(ally_hid, "send_raw", lambda pkt: sent.append(pkt))

    m = _mod(lighting.Lighting, {
        "enabled": True, "mode": "static", "perZone": True,
        "zones": ["#ff0000", "#00ff00", "#0000ff", "#ffffff"], "brightness": 50,
    })
    asyncio.run(m.apply())
    # Must send MCU brightness level 3 and 5A D1 08 0C + 12 scaled RGB bytes
    assert any(p[:4] == bytes([0x5A, 0xBA, 0xC5, 0xC4]) and p[4] == 3 for p in sent)
    rgb_pkts = [p for p in sent if p[:4] == bytes([0x5A, 0xD1, 0x08, 0x0C])]
    assert len(rgb_pkts) == 1
    assert rgb_pkts[0][4:] == bytes([128, 0, 0, 0, 128, 0, 0, 0, 128, 128, 128, 128])

    # Pre-Linux 7.2 packed RGB writes 4 distinct packed intensities to multi_intensity
    _write(sysroot, f"{lighting.LED_DIR}/multi_max_intensity", "16777215 16777215 16777215 16777215\n")
    sent.clear()
    asyncio.run(m.apply())
    assert sysfs.read_str(sysfs.p(f"{lighting.LED_DIR}/multi_intensity")) == f"{0xff0000} {0x00ff00} {0x0000ff} {0xffffff}"
    assert sysfs.read_int(sysfs.p(f"{lighting.LED_DIR}/brightness")) == 128


def test_lighting_sleep_animation_and_battery_dim(sysroot, monkeypatch):
    _write(sysroot, f"{lighting.LED_DIR}/multi_intensity", "0 0 0 0\n")
    _write(sysroot, f"{lighting.LED_DIR}/brightness", "128\n")
    _write(sysroot, f"{lighting.LED_DIR}/multi_max_intensity", "255 255 255 255\n")
    _write(sysroot, f"{lighting.LED_DIR}/sleep_animation", "0\n")
    _write(sysroot, "sys/class/power_supply/AC0/type", "Mains\n")
    _write(sysroot, "sys/class/power_supply/AC0/online", "1\n")

    sent = []
    monkeypatch.setattr(ally_hid, "hidraw_node", lambda: "/dev/hidraw9")
    monkeypatch.setattr(ally_hid, "send_raw", lambda pkt: sent.append(pkt))

    m = _mod(lighting.Lighting, {
        "enabled": True, "mode": "static", "color": "#ffffff", "brightness": 80,
        "dimOnBattery": True, "batteryBrightness": 0,
    })
    asyncio.run(m.set_sleep_animation(True))
    assert sysfs.read_str(sysfs.p(lighting.SLEEP_ANIM)) == "1"
    assert m.cfg["sleepAnimation"] is True
    assert m.details()["sleepAnimation"] is True

    # On AC -> 80%
    asyncio.run(m.apply())
    assert "80%" in m._shown

    # Unplug -> dims to 0% (off)
    _write(sysroot, "sys/class/power_supply/AC0/online", "0\n")
    asyncio.run(m._on_power({"SUBSYSTEM": "power_supply"}))
    assert m._shown.startswith("off ") and "0%" in m._shown


# ------------------------------------------------------------------ Power module (AC/Battery auto profile)

def test_power_auto_profile_switches_on_ac_and_respects_game_override(sysroot, monkeypatch):
    _write(sysroot, "sys/firmware/acpi/platform_profile", "balanced\n")
    _write(sysroot, "sys/class/power_supply/AC0/type", "Mains\n")
    _write(sysroot, "sys/class/power_supply/AC0/online", "1\n")

    state = {"profile": "balanced", "writes": []}
    monkeypatch.setattr(power, "available_profiles", lambda: ["low-power", "balanced", "performance"])
    monkeypatch.setattr(power, "get_perf_profile", lambda: state["profile"])
    monkeypatch.setattr(power, "set_perf_profile", lambda p: (state.__setitem__("profile", p), state["writes"].append(p)))
    monkeypatch.setattr(profiles, "get_perf_profile", lambda: state["profile"])
    monkeypatch.setattr(profiles, "set_perf_profile", lambda p: (state.__setitem__("profile", p), state["writes"].append(p)))

    ctx = Context(lambda: None, _emit)
    pw = _mod(power.Power, {"autoProfile": True, "acProfile": "performance", "batteryProfile": "low-power"}, ctx)
    pr = _mod(profiles.Profiles, {"apps": {"123": {"performance": {"profile": "balanced"}}}}, ctx)
    ctx.modules = {"power": pw, "profiles": pr}

    # Startup on AC -> performance
    asyncio.run(pw.apply())
    assert state["profile"] == "performance"

    # Unplug -> low-power
    _write(sysroot, "sys/class/power_supply/AC0/online", "0\n")
    asyncio.run(pw._on_power({"SUBSYSTEM": "power_supply"}))
    assert state["profile"] == "low-power"

    # Game starts with its own performance profile ("balanced") -> overrides power
    asyncio.run(pr.on_app_changed("123"))
    assert state["profile"] == "balanced"

    # Plug AC while game is running -> power MUST NOT clobber the running game's profile
    _write(sysroot, "sys/class/power_supply/AC0/online", "1\n")
    asyncio.run(pw._on_power({"SUBSYSTEM": "power_supply"}))
    assert state["profile"] == "balanced"

    # Game exits -> profiles restores power's current AC target ("performance") rather than stale "low-power"
    asyncio.run(pr.on_app_changed(None))
    assert state["profile"] == "performance"
