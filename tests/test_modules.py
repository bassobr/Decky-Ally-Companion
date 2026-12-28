import asyncio
import json
import os
import re

import pytest

from allycompanion import conflicts, migrate, paths, util
from allycompanion.module import Context
from allycompanion.modules import (MODULES, battery, cpu_boost, emulation, fan, gamepad_layout, gyro, headphones, lighting,
                                   mic, news, profiles, vibration)
from allycompanion.registry import Registry

STOCK = """name: ASUS ROG Xbox Ally
source_devices:
  - group: imu
    iio:
      mount_matrix:
        x: [1, 0, 0]
        y: [0, -1, 0]
        z: [0, 0, -1]
"""


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f)


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


@pytest.fixture
def sysroot(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SYSROOT", str(tmp_path))
    return str(tmp_path)


def _module(cls, cfg=None):
    m = cls()

    async def emit(e, p):
        pass

    m.bind({**cls.defaults, **(cfg or {})}, Context(lambda: None, emit))
    return m


def test_all_modules_have_unique_ids_and_json_defaults():
    reg = Registry(MODULES)
    assert list(reg.modules) == ["audio", "mic", "headphones", "display", "fsr4", "emulation", "vibration", "gyro",
                                 "gamepad_layout", "power", "cpu_boost", "fan", "battery", "lighting", "profiles", "news"]
    json.dumps(reg.defaults())  # defaults must be JSON-serialisable


# ------------------------------------------------------------------ gyro

def test_gyro_modes_patch_exactly_one_thing():
    assert "y: [0, 1, 0]" in gyro.patch(STOCK, "simple")
    c = gyro.patch(STOCK, "complex")
    assert "y: [0, 0, -1]" in c and "z: [0, -1, 0]" in c
    assert "name: ASUS ROG Xbox Ally (Deck Emulation)" in gyro.patch(STOCK, "deck")
    assert "name: ASUS ROG Ally X (Deck Emulation)\n" in gyro.patch(STOCK.replace("Xbox Ally", "Ally X"), "deck")
    with pytest.raises(RuntimeError):
        gyro.patch(STOCK.replace("y: [0, -1, 0]", "y: [0, 1, 0]"), "simple")
    rendered = gyro.render(STOCK, "a" * 64, "simple")
    assert rendered.startswith("# managed-by: ally-companion\n# stock-sha256: " + "a" * 64)
    assert gyro.body(rendered) == gyro.body(gyro.patch(STOCK, "simple"))


def test_steam_dev_cfg_edit_keeps_other_lines_and_restores_foreign_value():
    text = "@nClientDownloadEnableHTTP2PlatformLinux 0\r\ngyro_force_handheld_orientation 1\r\n"
    new, prev = gyro.edit_steam_cfg(text, True, "")
    assert new == "@nClientDownloadEnableHTTP2PlatformLinux 0\r\ngyro_force_handheld_orientation 2\r\n"
    assert prev == "gyro_force_handheld_orientation 1"
    back, prev2 = gyro.edit_steam_cfg(new, False, prev)
    assert back == text and prev2 == ""
    new, prev = gyro.edit_steam_cfg(None, True, "")
    assert new == "gyro_force_handheld_orientation 2\n"
    assert gyro.edit_steam_cfg(new, False, prev)[0] is None  # only our line: file goes


def test_gyro_takes_over_ally_fix_override(tmp_path, monkeypatch):
    stock = tmp_path / "stock.yaml"
    stock.write_text(STOCK)
    override = tmp_path / "override.yaml"
    monkeypatch.setattr(gyro, "stock_path", lambda: str(stock))
    monkeypatch.setattr(gyro, "override_path", lambda: str(override))
    m = _module(gyro.Gyro, {"enabled": True})
    assert m.override_state() == "absent"
    override.write_text(gyro.render(STOCK, gyro.sha256(str(stock)), "simple").replace("ally-companion", "ally-fix"))
    assert m.override_state() == "mismatch"  # managed by the predecessor: rewritten with our marker
    override.write_text(gyro.render(STOCK, gyro.sha256(str(stock)), "simple"))
    assert m.override_state() == "current"
    override.write_text(gyro.render(STOCK, "b" * 64, "simple"))
    assert m.override_state() == "stale"
    override.write_text("name: something else\n")
    assert m.override_state() == "foreign"


def test_gyro_config_follows_the_board(sysroot):
    _write(sysroot, "sys/class/dmi/id/board_name", "RC72LA\n")
    assert gyro.override_path() == "/etc/inputplumber/devices.d/50-rog_ally_x.yaml"
    _write(sysroot, "sys/class/dmi/id/board_name", "RC73XA\n")
    assert gyro.stock_path() == "/usr/share/inputplumber/devices/50-rog_xbox_ally.yaml"
    _write(sysroot, "sys/class/dmi/id/board_name", "RC71L\n")
    assert gyro.config_file() is None and not gyro.Gyro().supported()[0]


def test_enhanced_vibration_boards(sysroot):
    from allycompanion import device
    for board, expected in (("RC73XA", True), ("RC72LA", True), ("RC71L", False)):
        _write(sysroot, "sys/class/dmi/id/board_name", board + "\n")
        assert device.has_enhanced_vibration() is expected
        assert device.has_impulse_triggers() is (board == "RC73XA")


def test_steamos_version(sysroot):
    from allycompanion import device
    for text, expected in (('ID=steamos\nVERSION_ID=3.8.28\n', (3, 8, 28)),
                           ('ID=steamos\nVERSION_ID="3.9.2"\n', (3, 9, 2)),
                           ('ID=steamos\nVERSION_ID=3.10\n', (3, 10, 0)),
                           ('ID=bazzite\nID_LIKE="fedora"\nVERSION_ID=44\n', None),
                           ('ID=steamos\n', None)):
        _write(sysroot, "etc/os-release", text)
        assert device.steamos_version() == expected


def test_fan_fix_is_off_from_steamos_3_9_2(sysroot):
    _write(sysroot, "etc/os-release", "ID=steamos\nVERSION_ID=3.9.2\n")
    m = _module(fan.Fan, {"enabled": True})
    assert fan.fixed_by_os() and not m.pinning and not m.active
    with pytest.raises(RuntimeError):
        asyncio.run(m.set_enabled(True))
    assert m.refine("applied", "", {"fixedByOs": True}) == ("info", fan.NOT_NEEDED)
    m._override = {"temps": [0] * 8, "pwm1": [0] * 8, "pwm2": [0] * 8}
    assert m.active  # a game's own curve is still pinned
    _write(sysroot, "etc/os-release", "ID=steamos\nVERSION_ID=3.8.28\n")
    m._override = None
    assert not fan.fixed_by_os() and m.pinning


# ------------------------------------------------------------------ gamepad layout

def test_layout_removes_the_old_shim_and_takes_over_from_ally_fix(tmp_path, monkeypatch):
    """The fix is UI-only now: the 0.5.x shim files go on start, Ally Fix's drop-in when taking over."""
    monkeypatch.setattr(paths, "HOME", str(tmp_path))
    d = tmp_path / ".config/systemd/user/steam-launcher.service.d"
    d.mkdir(parents=True)
    (d / "10-other.conf").write_text("[Service]\n")
    (d / "zz-ally-companion-gamepad-layout.conf").write_text("Environment=LD_PRELOAD=...\n")
    (d / gamepad_layout.LEGACY_DROPIN_NAME).write_text("Ally Fix's\n")
    lib = tmp_path / ".local/lib/ally-companion"
    for sub in ("lib", "lib32"):
        (lib / sub).mkdir(parents=True)
        (lib / sub / "liballycaps.so").write_bytes(b"\x7fELF")
    (tmp_path / ".local/state").mkdir(parents=True)
    (tmp_path / ".local/state/ally-companion-allycaps.log").write_text("pattern hits=0, NOT patching\n")
    reloads = []

    async def reload():
        reloads.append(1)

    monkeypatch.setattr("allycompanion.steam.daemon_reload", reload)
    monkeypatch.setattr("allycompanion.device.supported", lambda: True)
    m = _module(gamepad_layout.GamepadLayout)  # disabled: the old files go all the same
    asyncio.run(m.start())
    assert gamepad_layout.leftovers() == [] and not lib.exists() and reloads == [1]
    assert (d / gamepad_layout.LEGACY_DROPIN_NAME).exists() and (d / "10-other.conf").exists()
    asyncio.run(m.set_enabled(True))  # taking over: Ally Fix is gone, its drop-in goes too
    assert not (d / gamepad_layout.LEGACY_DROPIN_NAME).exists() and reloads == [1, 1]


def test_layout_state_follows_the_ui_report(monkeypatch):
    monkeypatch.setattr("allycompanion.device.supported", lambda: True)
    m = _module(gamepad_layout.GamepadLayout, {"enabled": True})
    st = asyncio.run(m.status_async())
    assert (st["state"], st["message"]) == ("not_applied", "Waiting for Steam's interface")
    asyncio.run(m.report_ui({"ok": False, "stage": "metadata", "error": "button table not found"}))
    assert asyncio.run(m.status_async())["message"] == "UI patch failed: button table not found"
    asyncio.run(m.report_ui({"ok": True, "art": "ok"}))
    assert asyncio.run(m.status_async())["state"] == "applied"
    asyncio.run(m.report_ui({"ok": True, "art": "LegionGoS component not found"}))
    st = asyncio.run(m.status_async())
    assert st["state"] == "applied" and st["message"] == "controller picture not applied: LegionGoS component not found"


# ------------------------------------------------------------------ vibration

def test_vibration_options_link_and_clamp():
    m = _module(vibration.Vibration)
    assert m.set_options({"left": 150})
    assert m.intensity == (100, 100)
    m.set_options({"linked": False, "right": -5})
    assert m.intensity == (100, 0)
    assert not m.set_options({"unknown": 1})


# ------------------------------------------------------------------ power

def test_cpu_policies_sorted_numerically(sysroot):
    for n in (0, 2, 10, 1):
        _write(sysroot, f"sys/devices/system/cpu/cpu{n}/cpufreq/scaling_max_freq", "2000000")
    assert [os.path.basename(os.path.dirname(p)) for p in cpu_boost.policies()] == ["cpu0", "cpu1", "cpu2", "cpu10"]


def test_fan_curve_sanitize():
    c = fan.sanitize({"temps": [30, 25, 50, 60, 70, 80, 90, 200], "pwm1": [0, 10, 5, 300, 0, 0, 0, 0],
                      "pwm2": [1, 2, 3, 4, 5, 6, 7, 8]})
    assert c["temps"] == [30, 30, 50, 60, 70, 80, 90, 110]
    assert c["pwm1"] == [0, 10, 10, 255, 255, 255, 255, 255]
    assert fan.valid(c)
    with pytest.raises(ValueError):
        fan.sanitize({"temps": [1, 2], "pwm1": [], "pwm2": []})


def test_battery_info_from_sysfs(sysroot):
    for name, v in (("capacity", "80"), ("status", "Discharging"), ("energy_full", "75328000"),
                    ("energy_full_design", "80003000"), ("cycle_count", "0"), ("power_now", "12500000")):
        _write(sysroot, f"sys/class/power_supply/BAT0/{name}", v)
    info = battery.battery_info()
    assert info["healthPct"] == 94.2 and info["cycles"] is None and info["powerW"] == 12.5


# ------------------------------------------------------------------ lighting

def test_lighting_colors():
    assert lighting.parse_color("#FF0040") == (255, 0, 64)
    assert lighting.parse_color("bogus") == (255, 255, 255)
    assert lighting.battery_color(10, False) == ((255, 0, 0), "breathing")
    assert lighting.battery_color(100, False) == ((0, 255, 0), "static")
    assert lighting.battery_color(25, True)[1] == "breathing"


def test_lighting_static_writes_sysfs(sysroot):
    _write(sysroot, "sys/class/leds/ally:rgb:joystick_rings/brightness", "0")
    _write(sysroot, "sys/class/leds/ally:rgb:joystick_rings/multi_intensity", "0 0 0 0")
    m = _module(lighting.Lighting, {"enabled": True, "mode": "static", "color": "#ff0040", "brightness": 50})
    asyncio.run(m.apply())
    base = os.path.join(sysroot, "sys/class/leds/ally:rgb:joystick_rings")
    assert open(os.path.join(base, "multi_intensity")).read() == " ".join([str(0xFF0040)] * 4)
    assert open(os.path.join(base, "brightness")).read() == "128"
    asyncio.run(m.set_override({"color": "#00ff00"}))
    assert open(os.path.join(base, "multi_intensity")).read().startswith(str(0x00FF00))


def test_lighting_static_goes_to_the_mcu_when_the_kernel_caps_intensity(sysroot, monkeypatch):
    base = "sys/class/leds/ally:rgb:joystick_rings"
    _write(sysroot, f"{base}/brightness", "51")
    _write(sysroot, f"{base}/multi_intensity", "255 255 255 255")
    _write(sysroot, f"{base}/multi_max_intensity", "255 255 255 255")
    sent = []
    monkeypatch.setattr(lighting.ally_hid, "send_raw", lambda packet: sent.append(bytes(packet)))
    m = _module(lighting.Lighting, {"enabled": True, "mode": "static", "color": "#80ff00", "brightness": 20})
    asyncio.run(m.apply())
    assert open(os.path.join(sysroot, base, "multi_intensity")).read() == "0 0 0 0"  # no blue to restore
    effect = next(p for p in sent if p[1] == 0xB3)
    assert effect[3] == 0x00 and tuple(effect[4:7]) == (26, 51, 0)  # static, colour at 20 %
    _write(sysroot, f"{base}/multi_max_intensity", "16777215 16777215 16777215 16777215")
    assert lighting.packed_rgb_supported()


# ------------------------------------------------------------------ predecessors

def test_conflicts_and_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "HOME", str(tmp_path))
    plugins = tmp_path / "homebrew/plugins"
    (plugins / "Ally Fix").mkdir(parents=True)
    (plugins / "Ally Fix/plugin.json").write_text("{}")
    _write_json(str(tmp_path / "homebrew/settings/Ally Fix/settings.json"), {
        "vibration": {"enabled": True, "left": 40, "right": 40, "enhanced": True},
        "gyro": {"enabled": True, "mode": "complex", "steam_cfg_prev": ""},
        "gamepad_layout": {"enabled": True},
        "cpu_boost": {"enabled": True, "refresh_on_charger": False},
        "fan": {"enabled": True, "curves": {"balanced": {"temps": [1] * 8}}},
    })
    assert conflicts.blocked()["gyro"] == "Ally Fix"
    reg = Registry(MODULES)
    s = {"modules": reg.defaults()}
    assert migrate.run(s, reg.defaults()) == []  # still installed: nothing imported yet
    (plugins / "Ally Fix/plugin.json").unlink()
    assert conflicts.blocked() == {}
    s["modules"]["fan"]["enabled"] = True  # changed by the user already: left alone
    assert migrate.run(s, reg.defaults()) == ["Ally Fix"]
    assert s["modules"]["vibration"] == {**vibration.Vibration.defaults, "enabled": True, "left": 40, "right": 40,
                                         "enhanced": True}
    assert s["modules"]["gyro"]["mode"] == "complex" and s["modules"]["gamepad_layout"]["enabled"]
    assert s["modules"]["cpu_boost"]["refreshOnCharger"] is False
    assert s["modules"]["fan"]["curves"] == {}
    assert migrate.run(s, reg.defaults()) == []  # once only


# ------------------------------------------------------------------ news

STEAM = {"appnews": {"newsitems": [
    {"title": "SteamOS 3.9.2 Beta", "date": 3, "url": "u3", "contents": "[list][*]Improved ROG Ally gyro[*]Other fix[/list]"},
    {"title": "SteamOS 3.8.28", "date": 2, "url": "u2", "contents": "[list][*]Fixed InputPlumber crash on resume[/list]"},
    {"title": "SteamOS 3.9.1 Preview", "date": 1, "url": "u1", "contents": ""},
    {"title": "Steam Beta Client Update", "date": 4, "url": "u4", "contents": ""},
]}}


def test_steamos_news_follow_the_channel():
    stable = news.steamos_items(STEAM, news.CHANNELS["rel"], (3, 8, 27))
    assert [i["version"] for i in stable] == ["3.8.28"] and stable[0]["newer"]
    assert stable[0]["highlights"] == ["Fixed InputPlumber crash on resume"]
    beta = news.steamos_items(STEAM, news.CHANNELS["beta"], (3, 8, 28))
    assert [i["title"] for i in beta] == ["SteamOS 3.9.2 Beta", "SteamOS 3.8.28"]
    assert beta[0]["newer"] and not beta[1]["newer"] and beta[0]["highlights"] == ["Improved ROG Ally gyro"]


def test_bios_and_issues():
    data = {"Result": {"Obj": [
        {"Name": "BIOS", "Files": [{"Version": "318", "Title": "BIOS for ASUS EZ Flash Utility", "ReleaseDate": "2026/09/01",
                                    "DownloadUrl": {"Global": "/pub/x/RC73XAAS318.zip"}, "sha256": "AB"}]},
        {"Name": "BIOS Update (Windows)", "Files": [{"Version": "318"}]},
    ]}}
    items = news.bios_items(data, "RC73XA.317")
    assert len(items) == 1 and items[0]["newer"] and items[0]["url"] == "https://dlcdnets.asus.com/pub/x/RC73XAAS318.zip"
    assert items[0]["sha256"] == "ab"
    assert not news.bios_items(data, "RC73XA.318")[0]["newer"]
    issues = {"issues": [{"id": "a", "title": "A", "steamosFrom": "3.9.0"}, {"id": "b", "title": "B", "boards": ["RC72LA"]},
                         {"id": "c", "title": "C"}]}
    assert [i["id"] for i in news.issue_items(issues, (3, 8, 28), "RC73XA")] == ["issue:c"]


def test_news_unseen_and_mark_seen():
    m = _module(news.News, {"items": [{"id": "a", "newer": True}, {"id": "b", "newer": False}]})
    assert m.unseen() == ["a"]
    asyncio.run(m.mark_seen())
    assert m.unseen() == []


# ------------------------------------------------------------------ profiles

class _Target:
    def __init__(self):
        self.values = "unset"
        self.notified = 0

    def supported(self):
        return True, ""

    async def set_override(self, values):
        self.values = values

    async def notify(self):
        self.notified += 1  # the UI shows the values in force


def test_profiles_push_overrides_on_app_change():
    m = _module(profiles.Profiles)
    light, vib = _Target(), _Target()
    m.ctx.modules = {"lighting": light, "vibration": vib}
    perf = []
    import allycompanion.modules.profiles as prof_mod
    prof_mod.get_perf_profile = lambda: "balanced" if not perf else perf[-1]
    prof_mod.set_perf_profile = lambda p: perf.append(p)
    asyncio.run(m.set_app(appId="42", part="lighting", values={"color": "#00ff00"}, name="Game"))
    assert light.values == "unset"  # not running yet
    asyncio.run(m.on_app_changed("42"))
    assert light.values == {"color": "#00ff00"} and vib.values is None
    notified = vib.notified
    asyncio.run(m.set_app(appId="42", part="vibration", values={"left": 20}))
    assert vib.values == {"left": 20, "right": 20}  # stored as the vibration module keeps it
    assert vib.notified == notified + 1  # a profile edit while the game runs reaches the pages
    asyncio.run(m.on_app_changed(None))
    assert light.values is None and vib.values is None
    asyncio.run(m.set_app(appId="42", part="lighting", values=None))
    asyncio.run(m.set_app(appId="42", part="vibration", values=None))
    assert m.apps() == {}

    asyncio.run(m.set_app(appId="42", part="performance", values={"profile": "performance"}))
    asyncio.run(m.on_app_changed("42"))
    assert perf == ["performance"] and m.cfg["perfBaseline"] == "balanced"
    asyncio.run(m.on_app_changed(None))
    assert perf == ["performance", "balanced"] and m.cfg["perfBaseline"] is None


def test_cpu_boost_and_fan_overrides(sysroot, monkeypatch):
    _write(sysroot, "sys/devices/system/cpu/cpufreq/boost", "1")
    _write(sysroot, "sys/class/dmi/id/sys_vendor", "ASUSTeK COMPUTER INC.")
    m = _module(cpu_boost.CpuBoost, {"enabled": False})
    calls = []

    async def apply():
        calls.append("apply")

    async def revert():
        calls.append("revert")

    m.apply, m.revert = apply, revert
    asyncio.run(m.set_override({"boost": False}))  # keep boost off in this game
    assert m.active and calls == ["apply"]
    asyncio.run(m.set_override(None))
    assert not m.active and calls == ["apply", "revert"]
    m.cfg["enabled"] = True
    asyncio.run(m.set_override({"boost": True}))  # boost allowed in this game
    assert not m.active and calls[-1] == "revert"

    f = _module(fan.Fan, {"enabled": False})
    pinned = []
    monkeypatch.setattr(f, "_pin", lambda reason, force_write=False: pinned.append(reason) or reason)
    monkeypatch.setattr(f, "_start_watchdog", lambda: None)

    async def frevert():
        pinned.append("revert")

    f.revert = frevert
    curve = {"temps": [40, 50, 60, 65, 70, 75, 80, 90], "pwm1": [0, 20, 40, 60, 80, 100, 120, 140],
             "pwm2": [0, 20, 40, 60, 80, 100, 120, 140]}
    asyncio.run(f.set_override({"curve": curve}))
    assert f.active and pinned == ["game profile"]
    asyncio.run(f.set_override(None))
    assert not f.active and pinned[-1] == "revert"


# ------------------------------------------------------------------ microphone and headphones

def test_internal_mic_prefers_valves_loopback_source():
    srcs = [{"name": "alsa_input.pci-0000_64_00.6.analog-stereo"},
            {"name": "alsa_loopback_device.alsa_input.pci-0000_64_00.6.analog-stereo"}, {"name": "bluez_input.x"}]
    assert mic.internal_mic(srcs) == "alsa_loopback_device.alsa_input.pci-0000_64_00.6.analog-stereo"
    assert mic.internal_mic(srcs[:1]) == "alsa_input.pci-0000_64_00.6.analog-stereo"
    assert mic.internal_mic([{"name": "bluez_input.x"}]) is None
    conf = mic.config("alsa_input.x", 60)
    assert 'target.object = "alsa_input.x"' in conf and "priority.session = 2500" in conf and '"VAD %%" = 60.0' in conf and 'label = "nt-filter"' in conf


INDEX = """# Index
- [Sennheiser HD 650](./oratory1990/over-ear/Sennheiser%20HD%20650) by oratory1990
- [Sennheiser HD 600](./oratory1990/over-ear/Sennheiser%20HD%20600) by oratory1990
- [1MORE Aero (ANC On)](./HypetheSonics/GRAS%20RA0045%20in-ear/1MORE%20Aero%20(ANC%20On)) by HypetheSonics on GRAS RA0045
"""

PEQ = """Preamp: -6.1 dB
Filter 1: ON LSC Fc 105 Hz Gain 6.4 dB Q 0.70
Filter 2: ON PK Fc 8800 Hz Gain 5.1 dB Q 1.42
Filter 3: ON HSC Fc 10000 Hz Gain -2.1 dB Q 0.70
Filter 4: OFF PK Fc 100 Hz Gain 1 dB Q 1
"""


def test_autoeq_index_search_and_profile():
    idx = headphones.parse_index(INDEX)
    assert idx[0] == {"name": "Sennheiser HD 650", "path": "oratory1990/over-ear/Sennheiser HD 650", "source": "oratory1990"}
    assert idx[2]["path"] == "HypetheSonics/GRAS RA0045 in-ear/1MORE Aero (ANC On)"
    assert [e["name"] for e in headphones.search(idx, "hd 6")] == ["Sennheiser HD 600", "Sennheiser HD 650"]
    assert headphones.search(idx, "  ") == []
    eq = headphones.parse_parametric(PEQ)
    assert eq["preamp"] == -6.1 and [f["type"] for f in eq["filters"]] == ["bq_lowshelf", "bq_peaking", "bq_highshelf"]
    conf = headphones.config({**eq, "name": "HD 650", "source": "oratory1990"}, "alsa_output.x")
    # AutoEQ's -6.1 dB leaves the low shelf (+6.4 dB) a little above 0 dB: lowered to the summed response
    assert '"Gain" = -6.39' in conf and 'output = "f2:Out" input = "f3:In"' in conf
    assert 'filter.smart.target = { node.name = "alsa_output.x" }' in conf
    with pytest.raises(ValueError):
        headphones.parse_parametric("Preamp: 0 dB")


# ------------------------------------------------------------------ review fixes and hardening

def test_userfs_helper_writes_removes_and_unzips(tmp_path):
    import zipfile
    from allycompanion import userfs
    target = tmp_path / "a" / "b" / "file.txt"
    userfs.write(str(target), b"hello", 0o600)
    assert target.read_bytes() == b"hello" and oct(target.stat().st_mode & 0o777) == "0o600"
    z = tmp_path / "x.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../evil.cap", b"x")  # path parts are dropped
        zf.writestr("dir/RC73XA.CAP", b"y")
    assert sorted(userfs.unzip(str(z), str(tmp_path / "a"))) == ["RC73XA.CAP", "evil.cap"]
    assert (tmp_path / "a" / "evil.cap").exists() and not (tmp_path.parent / "evil.cap").exists()
    userfs.remove(str(target), str(tmp_path / "missing"))
    assert not target.exists()


def test_bios_download_refuses_tampered_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "HOME", str(tmp_path))
    m = _module(news.News)
    for bad in ({"version": "../../etc", "url": news.ASUS_CDN + "/x.zip"},
                {"version": "317", "url": "https://evil.example/x.zip"},
                {"version": "317", "url": news.ASUS_CDN + "/../x.zip"}):
        with pytest.raises(RuntimeError):
            m._download(bad)


def test_release_signature_is_checked_in_memory(monkeypatch):
    from allycompanion import minisign, updater
    seed, pub = minisign.generate_keypair("test")
    sums = "a" * 64 + "  ally-companion-9.9.9.zip\n"
    sig = minisign.sign_bytes(sums.encode(), seed, pub, "ally-companion v9.9.9")
    base = "https://github.com/bassobr/Decky-Ally-Companion/releases/download/v9.9.9/"
    assets = {"ally-companion-9.9.9.zip": base + "z.zip", "SHA256SUMS": base + "s", "SHA256SUMS.minisig": base + "m"}
    monkeypatch.setattr(updater, "_fetch_text", lambda url, timeout=30: sums if url.endswith("/s") else sig)
    import builtins
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open", lambda p, *a, **k: __import__("io").StringIO(pub) if p == "PUB" else real_open(p, *a, **k))
    res = updater.verify_release({"version": "9.9.9", "assets": assets}, "PUB")
    assert res["hash"] == "a" * 64
    monkeypatch.setattr(updater, "_fetch_text", lambda url, timeout=30: sums.replace("a", "b") if url.endswith("/s") else sig)
    with pytest.raises(RuntimeError):
        updater.verify_release({"version": "9.9.9", "assets": assets}, "PUB")
    foreign = dict(assets, **{"ally-companion-9.9.9.zip": "https://evil.example/z.zip"})
    with pytest.raises(RuntimeError):
        updater.verify_release({"version": "9.9.9", "assets": foreign}, "PUB")


def test_toggles_follow_game_profile_overrides(sysroot):
    _write(sysroot, "sys/devices/system/cpu/cpufreq/boost", "1")
    _write(sysroot, "sys/class/dmi/id/sys_vendor", "ASUSTeK COMPUTER INC.")
    m = _module(cpu_boost.CpuBoost, {"enabled": False})
    calls = []

    async def apply():
        calls.append("apply")

    async def revert():
        calls.append("revert")

    m.apply, m.revert = apply, revert
    asyncio.run(m.set_override({"boost": True}))  # this game wants boost
    asyncio.run(m.set_enabled(True))  # switch flipped mid-game
    assert calls[-1] == "revert"  # boost stays on until the game ends
    asyncio.run(m.set_override({"boost": False}))
    asyncio.run(m.set_enabled(False))
    assert calls[-1] == "apply"  # this game keeps boost off


def test_cpu_boost_skips_the_cap_refresh_where_the_cap_holds(sysroot):
    _write(sysroot, "sys/devices/system/cpu/cpufreq/boost", "1")
    _write(sysroot, "sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq", "3301000")
    _write(sysroot, "sys/class/dmi/id/sys_vendor", "ASUSTeK COMPUTER INC.")
    _write(sysroot, "sys/class/dmi/id/board_name", "RC72LA\n")
    m = _module(cpu_boost.CpuBoost, {"enabled": True})
    asyncio.run(m.apply())
    assert m._kicks == 0 and m.details()["capSlips"] is False
    asyncio.run(m._on_power_event({"ACTION": "change", "POWER_SUPPLY_TYPE": "Mains"}))
    assert m._watch_task is None
    with pytest.raises(RuntimeError):
        asyncio.run(m.refresh_now())
    _write(sysroot, "sys/class/dmi/id/board_name", "RC73XA\n")
    assert m.cap_slips()


def test_restore_keeps_runtime_state(monkeypatch):
    from allycompanion.registry import Registry
    reg = Registry([battery.Battery, profiles.Profiles])
    s = {"modules": reg.defaults()}

    async def emit(e, p):
        pass

    reg.bind(s, Context(lambda: None, emit))
    monkeypatch.setattr("allycompanion.conflicts.blocked", lambda: {})
    s["modules"]["battery"].update({"fullOnce": 80, "history": [{"d": "2026-10-01", "h": 94.0}]})
    s["modules"]["profiles"]["perfBaseline"] = "balanced"
    for m in reg.modules.values():
        m.supported = lambda: (False, "test")  # no hardware work
    from allycompanion import backup
    entry = {"name": "x", "cpuBoost": {"boost": True}}
    asyncio.run(reg.restore({"battery": {}, "profiles": {"apps": {"1": entry, "2": {"name": "parts only count"}}}},
                            backup.TRANSIENT))
    assert s["modules"]["battery"]["fullOnce"] == 80 and s["modules"]["battery"]["history"][0]["h"] == 94.0
    assert s["modules"]["profiles"]["perfBaseline"] == "balanced" and s["modules"]["profiles"]["apps"] == {"1": entry}


def test_limit_set_in_steam_ends_full_charge(monkeypatch):
    """The limit is Steam's setting: one set there while charging to 100 % once stays as it is."""
    m = _module(battery.Battery, {"fullOnce": 80})
    written = []

    async def write(level):
        written.append(level)

    monkeypatch.setattr(m, "_write_limit", write)
    monkeypatch.setattr(m, "_read_limit", lambda: 70)
    asyncio.run(m._full_loop())
    assert written == [] and m.cfg["fullOnce"] is None
    assert "set_charge_limit" not in m.actions()


# ------------------------------------------------------------------ rear buttons through InputPlumber

PADDLE_MAP = """# Capability map
version: 1
kind: CapabilityMap
name: {name}
id: {id}
mapping:
  - name: Armoury Crate (Long)
    source_events:
      - keyboard: KeyF16
    target_event:
      gamepad:
        button: {ac}
  - name: Left Paddle
    source_events:
      - keyboard: KeyF14
    target_event:
      gamepad:
        button: {left}
  - name: Right Paddle
    source_events:
      - gamepad:
          button: LeftPaddle2   # a source, not a target
    target_event:
      gamepad:
        button: {right}
"""


def _inputplumber(tmp_path, monkeypatch, map_id, ac, left, right, override=None):
    stock = tmp_path / "usr" / "devices"
    maps = tmp_path / "usr" / "capability_maps"
    etc_maps = tmp_path / "etc" / "capability_maps.d"
    for d in (stock, maps, etc_maps):
        d.mkdir(parents=True, exist_ok=True)
    (stock / "50-rog_xbox_ally.yaml").write_text(f"name: ASUS ROG Xbox Ally\ncapability_map_id: {map_id}\n")
    (maps / "ally_type2.yaml").write_text(PADDLE_MAP.format(name="Ally Type 2", id=map_id, ac=ac, left=left, right=right))
    (maps / "other.yaml").write_text(PADDLE_MAP.format(name="Other", id="zz9", ac="QuickAccess", left="LeftPaddle2",
                                                       right="RightPaddle2"))
    monkeypatch.setattr(gyro, "config_file", lambda: "50-rog_xbox_ally.yaml")
    monkeypatch.setattr(gyro, "stock_path", lambda: str(stock / "50-rog_xbox_ally.yaml"))
    monkeypatch.setattr(gyro, "override_path", lambda: str(override or tmp_path / "etc" / "devices.d" / "none.yaml"))
    monkeypatch.setattr(gamepad_layout, "CAPABILITY_MAP_DIRS", (str(etc_maps), str(maps)))
    gamepad_layout._REAR_CACHE.update(key=None, value=None)
    return etc_maps


def test_rear_buttons_follow_inputplumbers_map(tmp_path, monkeypatch):
    # Xbox Ally X with InputPlumber 0.78: the rear buttons are the Deck's lower pair (L5/R5)
    _inputplumber(tmp_path, monkeypatch, "aly2", "RightTop", "LeftPaddle2", "RightPaddle2")
    r = gamepad_layout.rear_inputs()
    assert r["used"] == ["LeftGrip", "RightGrip"] and r["map"] == "aly2" and r["file"].endswith("ally_type2.yaml")
    # InputPlumber 0.79: rear buttons on the upper pair, the Armoury Crate key's long press on L5
    _inputplumber(tmp_path, monkeypatch, "aly2", "LeftPaddle2", "LeftPaddle1", "RightPaddle1")
    assert gamepad_layout.rear_inputs()["used"] == ["LeftGrip", "LeftGrip_Upper", "RightGrip_Upper"]
    # ROG Ally X (aly1): the upper pair
    _inputplumber(tmp_path, monkeypatch, "aly1", "QuickAccess2", "LeftPaddle1", "RightPaddle1")
    assert gamepad_layout.rear_inputs()["used"] == ["LeftGrip_Upper", "RightGrip_Upper"]


def test_a_map_in_etc_and_the_gyro_override_win(tmp_path, monkeypatch):
    etc_maps = _inputplumber(tmp_path, monkeypatch, "aly2", "RightTop", "LeftPaddle2", "RightPaddle2")
    (etc_maps / "mine.yaml").write_text(PADDLE_MAP.format(name="Mine", id="aly2", ac="RightTop", left="LeftPaddle1",
                                                          right="RightPaddle1"))
    gamepad_layout._REAR_CACHE.update(key=None, value=None)
    assert gamepad_layout.rear_inputs()["used"] == ["LeftGrip_Upper", "RightGrip_Upper"]
    override = tmp_path / "etc" / "devices.d" / "50-rog_xbox_ally.yaml"
    override.parent.mkdir(parents=True)
    override.write_text("# managed-by: ally-companion\nname: ASUS ROG Xbox Ally\ncapability_map_id: zz9\n")
    _inputplumber(tmp_path, monkeypatch, "aly2", "RightTop", "LeftPaddle2", "RightPaddle2", override=override)
    assert gamepad_layout.rear_inputs()["map"] == "zz9"


def test_unknown_mapping_hides_no_rear_button(tmp_path, monkeypatch):
    _inputplumber(tmp_path, monkeypatch, "aly7", "RightTop", "LeftPaddle2", "RightPaddle2")
    (tmp_path / "usr" / "devices" / "50-rog_xbox_ally.yaml").write_text("name: x\ncapability_map_id: missing\n")
    gamepad_layout._REAR_CACHE.update(key=None, value=None)
    r = gamepad_layout.rear_inputs()
    assert r["used"] is None and "missing" in r["error"]
    monkeypatch.setattr(gyro, "config_file", lambda: None)
    gamepad_layout._REAR_CACHE.update(key=None, value=None)
    assert gamepad_layout.rear_inputs()["used"] is None


# ------------------------------------------------------------------ controller emulation

TGT = "/org/shadowblip/InputPlumber/devices/target"
DEFAULT_PROFILE_YAML = """version: 1
kind: DeviceProfile
name: Default
mapping:
- name: Keyboard
  source_event:
    gamepad:
      button: Keyboard
  target_events:
  - gamepad:
      button: Guide
  - gamepad:
      button: North
- name: QuickAccess2
  source_event:
    gamepad:
      button: QuickAccess2
  target_events:
  - gamepad:
      button: Screenshot
"""


class _InputPlumber:
    """InputPlumber 0.78's D-Bus API as the emulation module uses it: the built-in controller's device,
    its targets and the manager. Target paths are numbered per class, lowest free number first, and
    SetTargetDevices starts new targets before it stops old ones, as InputPlumber does."""

    def __init__(self, targets, name="ASUS ROG Xbox Ally"):
        self.name = name
        self.objects = {}  # target objects on the bus: path -> type
        self.listed = []  # the device's TargetDevices
        self.calls = []  # SetTargetDevices arguments
        self.manager_calls = []
        self.version = "0.78.0"
        self.profile_name = "Default"
        self.profile_yaml = DEFAULT_PROFILE_YAML
        self.profile_loads = []  # LoadProfileFromYaml / LoadProfilePath arguments
        self.targets = targets

    @property
    def targets(self):
        return [self.objects[p] for p in self.listed if p in self.objects]

    @targets.setter
    def targets(self, types):  # a new device: InputPlumber started, steamos-manager set it
        self.objects.clear()
        self.listed = [self._new(t) for t in types]

    def _new(self, kind):
        cls = kind if kind in ("mouse", "keyboard") else "gamepad"
        i = 0
        while f"{TGT}/{cls}{i}" in self.objects:
            i += 1
        self.objects[f"{TGT}/{cls}{i}"] = kind
        return f"{TGT}/{cls}{i}"

    def path_of(self, kind):
        return next(p for p in self.listed if self.objects.get(p) == kind)

    def kill(self, kind):
        """The target's poll loop ended: gone from the bus, still listed."""
        p = self.path_of(kind)
        del self.objects[p]
        return p

    def set_targets(self, types):
        if any(p not in self.objects for p in self.listed):
            return  # target_kinds_running fails ("device no longer exists"): logged, nothing changes
        keep = [p for p in self.listed if self.objects[p] in types]
        new = [self._new(t) for t in types if t not in [self.objects[p] for p in keep]]
        for p in self.listed:
            if p not in keep:
                del self.objects[p]
        self.listed = keep + new

    def install(self, monkeypatch):
        dev = "/org/shadowblip/InputPlumber/CompositeDevice0"
        ext = "/org/shadowblip/InputPlumber/CompositeDevice1"
        monkeypatch.setattr(emulation.dbus, "tree", lambda svc: ["/org/shadowblip/InputPlumber", ext, dev])

        def prop(svc, path, iface, name, **kw):
            if path == ext and name == "Name":
                return "Microsoft X-Box 360 pad"  # an external controller: never touched
            if path == dev and name == "Name":
                return self.name
            if path == dev and name == "TargetDevices":
                return list(self.listed)
            if path == dev and name == "ProfileName":
                return self.profile_name
            if path == emulation.INPUTPLUMBER_MANAGER and name == "Version":
                return self.version
            if name == "DeviceType":
                return self.objects.get(path)
            return None

        def call(svc, path, iface, method, sig="", *args, **kw):
            if path == emulation.INPUTPLUMBER_MANAGER:
                self.manager_calls.append((method, *args))
                if method == "CreateTargetDevice":
                    return self._new(args[0])
                if method == "AttachTargetDevice":
                    assert args[1] == dev and args[0] in self.objects
                    if args[0] not in self.listed:
                        self.listed.append(args[0])  # else it takes the dead entry's place
                    return None
                if method == "StopTargetDevice":
                    self.objects.pop(args[0], None)
                    return None
            if path == dev and method == "GetProfileYaml":
                return self.profile_yaml
            if path == dev and method == "LoadProfileFromYaml":
                self.profile_loads.append(("yaml", args[0]))
                self.profile_yaml = args[0]
                self.profile_name = re.search(r"^name: (.*)$", args[0], re.M).group(1)
                return None
            if path == dev and method == "LoadProfilePath":
                self.profile_loads.append(("path", args[0]))
                self.profile_yaml, self.profile_name = DEFAULT_PROFILE_YAML, "Default"
                return None
            assert path == dev and method == "SetTargetDevices" and sig == "as" and args[0] == len(args) - 1
            self.calls.append(list(args[1:]))
            self.set_targets(list(args[1:]))

        monkeypatch.setattr(emulation.dbus, "try_get_property", prop)
        monkeypatch.setattr(emulation.dbus, "call", call)
        monkeypatch.setattr(emulation, "GONE_SETTLE_S", 0)
        return dev


def _emulation(monkeypatch, cfg=None, targets=("deck-uhid",)):
    ip = _InputPlumber(targets)
    ip.install(monkeypatch)
    m = _module(emulation.Emulation, cfg)
    m.supported = lambda: (True, "")
    return m, ip


ELITE = ["xbox-elite", "mouse", "keyboard"]
TO_ELITE = [["mouse", "keyboard"], ELITE]  # the old gamepad target first, then the new one


def test_deck_mode_never_writes(monkeypatch):
    m, ip = _emulation(monkeypatch)
    asyncio.run(m.apply())
    assert ip.calls == [] and m.cfg["applied"] is None  # the Deck default is steamos-manager's


def test_a_mode_is_set_and_set_again_after_steamos_manager(monkeypatch):
    m, ip = _emulation(monkeypatch, {"mode": "xbox-elite"})
    asyncio.run(m.apply())
    assert ip.calls == TO_ELITE and m.cfg["applied"] == ELITE
    asyncio.run(m.apply())
    assert len(ip.calls) == 2  # already in place: nothing written
    ip.targets = ["deck-uhid"]  # the device was re-created and steamos-manager made it a Deck again
    asyncio.run(m.apply())
    assert ip.calls[-2:] == TO_ELITE
    asyncio.run(m.change_options({"mode": "deck"}))  # back to the Deck: once, because this module changed it
    assert ip.calls[-1] == ["deck-uhid"] and m.cfg["applied"] is None
    asyncio.run(m.apply())
    assert len(ip.calls) == 5  # in Deck mode with nothing of its own left: no more writes


def test_a_new_gamepad_target_takes_the_lowest_path(monkeypatch):
    m, ip = _emulation(monkeypatch, {"mode": "xbox-elite"})
    asyncio.run(m.apply())
    assert ip.path_of("xbox-elite") == f"{TGT}/gamepad0"  # deck-uhid's, stopped first
    asyncio.run(m.change_options({"mode": "xbox"}))
    assert ip.calls[-2:] == [["mouse", "keyboard"], ["xbox-series", "mouse", "keyboard"]]
    assert ip.path_of("xbox-series") == f"{TGT}/gamepad0"
    one_step = _InputPlumber(["deck-uhid"])
    one_step.set_targets(ELITE)  # how InputPlumber numbers a switch in one call
    assert one_step.path_of("xbox-elite") == f"{TGT}/gamepad1"


def test_a_game_profile_switches_for_one_game(monkeypatch):
    m, ip = _emulation(monkeypatch)
    asyncio.run(m.set_override({"mode": "dualsense-edge"}))
    assert ip.calls == [["mouse", "keyboard"], ["ds5-edge", "mouse", "keyboard"]] and m.effective == "dualsense-edge"
    asyncio.run(m.set_override(None))  # the game ended
    assert ip.calls[-1] == ["deck-uhid"] and m.effective == "deck"


def test_emulation_leaves_other_controllers_and_restores_on_uninstall(monkeypatch):
    m, ip = _emulation(monkeypatch, {"mode": "steam-controller"})
    asyncio.run(m.apply())
    assert ip.calls[-1] == ["hori-steam", "mouse", "keyboard"]
    asyncio.run(m.uninstall())
    assert ip.calls[-1] == ["deck-uhid"]
    ip2 = _InputPlumber(["xbox-elite"], name="Some other pad")
    ip2.install(monkeypatch)
    m2 = _module(emulation.Emulation, {"mode": "xbox"})
    asyncio.run(m2.apply())
    assert ip2.calls == []  # no InputPlumber device of the built-in controller: nothing touched


def test_profiles_check_the_controller_part():
    assert profiles.clean_part("controller", {"mode": "xbox-elite"}) == {"mode": "xbox-elite"}
    assert profiles.clean_part("controller", {"mode": "joycons"}) is None
    assert "controller" in profiles.PARTS and profiles.OVERRIDES["controller"] == "emulation"


def test_emulation_status_names_the_controller(monkeypatch):
    m, ip = _emulation(monkeypatch, {"mode": "xbox-elite"})
    d = m.details()
    assert m.refine("info", "", d) == ("info", "Switching to Xbox Elite…")  # still the Deck target
    asyncio.run(m.apply())
    assert m.refine("info", "", m.details()) == ("info", "Xbox Elite controller")
    asyncio.run(m.set_override({"mode": "xbox"}))
    assert m.refine("info", "", m.details()) == ("info", "Xbox controller for the running game")
    assert m.refine("error", "busctl failed", m.details()) == ("error", "busctl failed")
    asyncio.run(m.set_override({"mode": "steam-controller"}))
    assert m.refine("info", "", m.details()) == ("info", "Steam Controller for the running game")


def test_layout_shows_the_pause_for_another_controller_type():
    m = _module(gamepad_layout.GamepadLayout, {"enabled": True})
    asyncio.run(m.report_ui({"ok": True, "paused": "xbox-elite"}))
    state, msg = m.refine("applied", "", {})
    assert state == "info" and "Xbox Elite" in msg
    asyncio.run(m.report_ui({"ok": True}))
    assert m.refine("applied", "", {}) == ("applied", "")


def _dead_target(monkeypatch, cfg, one_step=False):
    """The Elite target in place; returns (module, InputPlumber, restarts). one_step: someone else
    switched in one SetTargetDevices call, so the Elite target is gamepad1 and gamepad0 is free."""
    m, ip = _emulation(monkeypatch, cfg, targets=("deck-uhid",) if one_step else ELITE)
    if one_step:
        ip.set_targets(ELITE)
    restarts = []

    async def restart(modules, blocked):
        restarts.append(1)
        ip.targets = ["deck-uhid"]  # a new device; the next check sets the mode again
        return True, ""

    monkeypatch.setattr(emulation.inputplumber, "restart", restart)
    monkeypatch.setattr(emulation, "DEAD_RECHECK_S", 0)
    m._check_soon = lambda: None
    return m, ip, restarts


def test_a_dead_target_is_replaced_on_its_path(monkeypatch):
    m, ip, restarts = _dead_target(monkeypatch, {"mode": "xbox-elite"})
    dead = ip.kill("xbox-elite")
    asyncio.run(m.apply())
    assert restarts == [] and ip.calls == []  # SetTargetDevices would fail on the dead entry
    assert [c[0] for c in ip.manager_calls] == ["CreateTargetDevice", "AttachTargetDevice"]
    assert ip.path_of("xbox-elite") == dead and sorted(ip.targets) == sorted(ELITE)
    assert "replaced the stopped xbox-elite target" in m.details()["last"]
    asyncio.run(m.change_options({"mode": "dualsense-edge"}))  # the device works normally again
    assert ip.calls[-1] == ["ds5-edge", "mouse", "keyboard"] and "ds5-edge" in ip.targets


def test_a_replacement_on_another_path_falls_back_to_a_restart(monkeypatch):
    m, ip, restarts = _dead_target(monkeypatch, {"mode": "xbox-elite"}, one_step=True)
    ip.kill("xbox-elite")  # gamepad1; a new target would get gamepad0
    asyncio.run(m.apply())
    assert [c[0] for c in ip.manager_calls] == ["CreateTargetDevice", "StopTargetDevice"]
    assert restarts == [1]  # the stray gamepad0 was stopped before (StopTargetDevice above)
    assert "InputPlumber restarted" in m.details()["last"]


def test_a_replacement_that_cannot_attach_is_stopped(monkeypatch):
    m, ip, restarts = _dead_target(monkeypatch, {"mode": "xbox-elite"})
    inner = emulation.dbus.call

    def call(svc, path, iface, method, sig, *args, **kw):
        if method == "AttachTargetDevice":
            ip.manager_calls.append((method, *args))
            raise emulation.dbus.DBusError("Failed to attach target device")
        return inner(svc, path, iface, method, sig, *args, **kw)

    monkeypatch.setattr(emulation.dbus, "call", call)
    ip.kill("xbox-elite")
    asyncio.run(m.apply())
    assert [c[0] for c in ip.manager_calls] == ["CreateTargetDevice", "AttachTargetDevice", "StopTargetDevice"]
    assert restarts == [1]


def test_a_target_seen_dead_once_is_left_alone(monkeypatch):
    m, ip, restarts = _dead_target(monkeypatch, {"mode": "xbox-elite"})
    inner = emulation.dbus.try_get_property
    reads = {"n": 0}

    def prop(svc, path, iface, name, **kw):
        if name == "DeviceType" and path == f"{TGT}/gamepad0":
            reads["n"] += 1
            if reads["n"] == 1:
                return None  # a switch in progress: the second look finds it
        return inner(svc, path, iface, name, **kw)

    monkeypatch.setattr(emulation.dbus, "try_get_property", prop)
    asyncio.run(m.apply())
    assert restarts == [] and ip.calls == [] and ip.manager_calls == []


def test_replacements_and_restarts_are_limited(monkeypatch):
    m, ip, restarts = _dead_target(monkeypatch, {"mode": "xbox-elite"})
    for _ in range(emulation.MAX_REPLACEMENTS):
        ip.kill("xbox-elite")
        asyncio.run(m.reapply_if_enabled(force=True))
    assert restarts == [] and sorted(ip.targets) == sorted(ELITE)
    ip.kill("xbox-elite")
    asyncio.run(m.reapply_if_enabled(force=True))  # one replacement too many: a restart instead
    assert restarts == [1]

    async def restart(modules, blocked):  # a restart that does not help
        restarts.append(1)
        return True, ""

    monkeypatch.setattr(emulation.inputplumber, "restart", restart)
    ip.targets = ELITE
    ip.kill("xbox-elite")
    for _ in range(5):
        asyncio.run(m.reapply_if_enabled(force=True))
    assert len(restarts) == emulation.MAX_RESTARTS
    state, msg = m.refine("info", "", m.details())
    assert state == "error" and "keeps stopping" in msg


def test_deck_mode_leaves_a_dead_target_to_steamos(monkeypatch):
    m, ip, restarts = _dead_target(monkeypatch, {"mode": "deck"})
    ip.kill("xbox-elite")
    asyncio.run(m.apply())
    assert restarts == [] and ip.calls == [] and ip.manager_calls == []


def test_a_removed_virtual_input_device_starts_a_quick_check(monkeypatch):
    m, ip = _emulation(monkeypatch, {"mode": "xbox-elite"})
    quick = []
    m._check_quick = lambda: quick.append(1)
    gone = {"ACTION": "remove", "SUBSYSTEM": "input", "DEVPATH": "/devices/virtual/input/input57"}
    asyncio.run(m._on_input(gone))
    asyncio.run(m._on_input({**gone, "DEVPATH": "/devices/virtual/input/input57/event14"}))
    asyncio.run(m._on_input({**gone, "ACTION": "add"}))
    asyncio.run(m._on_input({**gone, "DEVPATH": "/devices/pci0000:00/0000:00:08.1/usb1/1-1/input/input9"}))
    assert quick == [1]
    asyncio.run(m.change_options({"mode": "deck"}))
    asyncio.run(m._on_input(gone))
    assert quick == [1]  # the Steam Deck target is steamos-manager's


def test_the_quick_access_chord_profile_follows_the_xbox_modes(monkeypatch):
    m, ip = _emulation(monkeypatch, {"mode": "xbox-elite"})
    asyncio.run(m.apply())
    assert ip.profile_name == emulation.PROFILE_NAME and len(ip.profile_loads) == 1
    loaded = ip.profile_loads[0][1]
    assert "button: QuickAccess2" in loaded and loaded.rstrip().endswith("button: South")
    asyncio.run(m.apply())
    assert len(ip.profile_loads) == 1  # in place: not loaded again
    asyncio.run(m.change_options({"mode": "dualsense-edge"}))  # its own Quick Access works
    assert ip.profile_loads[-1] == ("path", emulation.DEFAULT_PROFILE) and ip.profile_name == "Default"
    asyncio.run(m.change_options({"mode": "xbox"}))
    assert ip.profile_name == emulation.PROFILE_NAME
    ip.targets = ["deck-uhid"]  # InputPlumber restarted: Default profile, Deck target again
    ip.profile_name, ip.profile_yaml = "Default", DEFAULT_PROFILE_YAML
    asyncio.run(m.apply())
    assert ip.profile_name == emulation.PROFILE_NAME and "xbox-series" in ip.targets
    asyncio.run(m.uninstall())
    assert ip.profile_name == "Default" and ip.targets == ["deck-uhid"]


def test_the_quick_access_chord_profile_stays_out_where_not_needed(monkeypatch):
    m, ip = _emulation(monkeypatch, {"mode": "xbox-elite"})
    ip.version = "0.79.1"  # fixed in InputPlumber itself
    asyncio.run(m.apply())
    assert ip.profile_loads == [] and ip.profile_name == "Default"
    ip.version, ip.profile_name = "0.78.0", "Racing wheel"  # a profile someone else loaded
    asyncio.run(m.apply())
    assert ip.profile_loads == [] and ip.profile_name == "Racing wheel"
    ip.version, ip.profile_name = None, "Default"  # unknown version
    asyncio.run(m.apply())
    assert ip.profile_loads == []
    m2, ip2 = _emulation(monkeypatch, {"mode": "steam-controller"})
    asyncio.run(m2.apply())
    assert ip2.profile_loads == []  # the Steam Controller target has the button itself


def test_the_quick_access_mapping_is_added_to_the_default_profile_only():
    out = emulation.with_qam_mapping(DEFAULT_PROFILE_YAML)
    assert out.count("name: Ally Companion") == 1 and "name: Default" not in out
    assert out.endswith(emulation.QAM_MAPPING) and "button: North" in out
    # preserves indentation and stays inside mapping: even if another top-level key follows
    with_trailing = DEFAULT_PROFILE_YAML + "target_devices:\n- xbox-elite\n"
    out_trailing = emulation.with_qam_mapping(with_trailing)
    assert out_trailing is not None and out_trailing.index("button: QuickAccess") < out_trailing.index("target_devices:")
    indented = "version: 1\nname: Default\nmapping:\n  - name: A\n    source_event:\n      gamepad:\n        button: East\n"
    out_indented = emulation.with_qam_mapping(indented)
    assert out_indented is not None and "\n  - name: QuickAccess\n" in out_indented
    assert emulation.with_qam_mapping("version: 1\nname: Default\n") is None  # no mapping block
    assert emulation.with_qam_mapping(DEFAULT_PROFILE_YAML.replace("name: Default", "name: Mine")) is None
    assert emulation.with_qam_mapping(out.replace("name: Ally Companion", "name: Default")) is None
    assert emulation.version_tuple("0.78.0") == (0, 78, 0) and emulation.version_tuple("v0.79") == (0, 79, 0)
    assert emulation.version_tuple("") is None


def test_emulation_release_removes_only_its_profile(monkeypatch):
    m, ip = _emulation(monkeypatch, {"mode": "xbox-elite"})
    asyncio.run(m.apply())
    assert ip.profile_name == emulation.PROFILE_NAME
    calls_before = len(ip.calls)
    asyncio.run(m.release("Handheld Daemon"))
    assert ip.profile_name == "Default" and len(ip.calls) == calls_before  # targets untouched

