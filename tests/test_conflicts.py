"""Other plugins that drive the same hardware: Ally Companion stays passive and never writes over them."""
import asyncio
import json

import pytest

from allycompanion import conflicts, device, paths, steam
from allycompanion.module import Context, Module
from allycompanion.modules import battery, gamepad_layout, gyro, profiles, vibration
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


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "HOME", str(tmp_path))
    conflicts.reset_cache()
    yield tmp_path
    conflicts.reset_cache()


def _plugin(home, folder, name=None):
    d = home / "homebrew" / "plugins" / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "plugin.json").write_text(json.dumps({"name": name, "flags": ["root"]} if name else {}))
    return d


def _module(cls, cfg=None, blocked=None):
    m = cls()

    async def emit(e, p):
        pass

    m.bind({**cls.defaults, **(cfg or {})}, Context(lambda: None, emit))
    m.ctx.blocked = dict(blocked or {})
    return m


# ------------------------------------------------------------------ recognising other plugins

def test_plugins_are_recognised_by_the_name_in_plugin_json(home):
    _plugin(home, "origami-main", "ORIGAMI")  # a GitHub zip: the folder is not the name
    _plugin(home, "SimpleDeckyTDP-1.0.8", "simpledeckytdp")  # case does not matter
    _plugin(home, "decky-ssh", "SSH Switch")  # unrelated
    _plugin(home, "Ally Companion", "Ally Companion")  # this plugin
    (home / "homebrew" / "plugins" / "HueSync").mkdir()  # no plugin.json: not a plugin for Decky
    assert conflicts.active_plugins() == ["ORIGAMI", "SimpleDeckyTDP"]
    table = conflicts.blocked()
    assert table["fan"] == "ORIGAMI" and table["cpu_boost"] == "ORIGAMI"  # the first one in COVERS
    assert table["battery.charge_limit"] == "SimpleDeckyTDP" and "lighting" in table
    assert "battery" not in table and "mic" not in table


def test_folder_name_counts_only_without_a_name(home):
    _plugin(home, "HueSync")  # plugin.json without a name
    _plugin(home, "Ally Fix", "Something Else")
    assert conflicts.active_plugins() == ["HueSync"]


def test_a_disabled_plugin_still_blocks(home):
    _plugin(home, "HueSync", "HueSync")
    (home / "homebrew" / "settings").mkdir(parents=True)
    (home / "homebrew" / "settings" / "loader.json").write_text(json.dumps({"disabled_plugins": ["HueSync"]}))
    assert conflicts.blocked() == {"lighting": "HueSync"}


def test_a_plugin_installed_meanwhile_is_noticed(home):
    (home / "homebrew" / "plugins").mkdir(parents=True)
    assert conflicts.blocked() == {}
    assert conflicts.refresh() is False  # nothing changed: plugin.json files are not read again
    d = home / "homebrew" / "plugins" / "Ally Impulse"
    d.mkdir()  # Decky creates the folder first
    assert conflicts.refresh() is False and conflicts.blocked() == {}
    (d / "plugin.json").write_text(json.dumps({"name": "Ally Impulse"}))  # and writes its files into it
    assert conflicts.refresh() is True
    assert conflicts.blocked() == {"vibration.triggers": "Ally Impulse"}
    (d / "plugin.json").unlink()
    d.rmdir()  # uninstalled
    assert conflicts.refresh() is True and conflicts.blocked() == {}


def test_parts_of_modules():
    table = {"fan": "ORIGAMI", "battery.charge_limit": "SimpleDeckyTDP", "battery.mcu_powersave": "Ally Center"}
    assert conflicts.blocked_by(table, "fan") == "ORIGAMI"
    assert conflicts.blocked_by(table, "fan", "anything") == "ORIGAMI"  # a module covers all its parts
    assert conflicts.blocked_by(table, "battery") is None
    assert conflicts.blocked_by(table, "battery", "charge_limit") == "SimpleDeckyTDP"
    assert conflicts.features_of(table, "battery") == {"charge_limit": "SimpleDeckyTDP", "mcu_powersave": "Ally Center"}
    assert conflicts.features_of(table, "fan") == {}


def test_every_covered_feature_exists():
    from allycompanion.modules import MODULES
    ids = {cls.id for cls in MODULES}
    parts = {"battery": {battery.CHARGE_LIMIT, battery.MCU_POWERSAVE},
             "vibration": {vibration.STRENGTH, vibration.TRIGGERS}, "profiles": {profiles.PERFORMANCE}}
    for name, features in conflicts.COVERS.items():
        for f in features:
            mid, _, part = f.partition(".")
            assert mid in ids, (name, f)
            assert not part or part in parts.get(mid, set()), (name, f)


# ------------------------------------------------------------------ registry

class Fake(Module):
    id = "fake"
    toggle = True
    defaults = {"enabled": True}

    def __init__(self):
        super().__init__()
        self.events = []

    async def apply(self):
        self.events.append("apply")

    async def revert(self):
        self.events.append("revert")

    async def stop(self):
        self.events.append("stop")

    async def release(self, by):
        self.events.append(("release", by))

    async def uninstall(self):
        self.events.append("uninstall")


def _registry(monkeypatch, table):
    monkeypatch.setattr(conflicts, "blocked", lambda: dict(table))
    monkeypatch.setattr(conflicts, "refresh", lambda: False)
    reg = Registry([Fake])

    async def emit(e, p):
        pass

    reg.bind({"modules": reg.defaults()}, Context(lambda: None, emit))
    return reg, reg.get("fake")


def test_a_module_is_handed_over_and_taken_back(monkeypatch):
    table = {}
    reg, fake = _registry(monkeypatch, table)

    async def scenario():
        await reg.start()
        assert fake.events == ["apply"]
        table["fake"] = "HueSync"  # installed while this plugin runs
        assert fake.blocked_by() == "HueSync"  # a module about to write sees it at once
        await reg.sync_conflicts()
        assert fake.events[1:] == ["stop", ("release", "HueSync")]  # nothing reverted
        await fake.reapply_if_enabled()
        st = await fake.status_async()
        assert st["state"] == "blocked" and st["blockedBy"] == "HueSync"
        assert fake.events[1:] == ["stop", ("release", "HueSync")]
        table.clear()  # uninstalled
        await reg.sync_conflicts()
        assert fake.events[-1] == "apply" and "fake" in reg.started

    asyncio.run(scenario())


def test_a_module_blocked_at_the_start_releases_what_is_left(monkeypatch):
    reg, fake = _registry(monkeypatch, {"fake": "Ally Fix"})
    asyncio.run(reg.start())
    assert fake.events == [("release", "Ally Fix")]


def test_uninstall_releases_instead_of_reverting(monkeypatch):
    reg, fake = _registry(monkeypatch, {"fake": "Ally Fix"})
    reg.set_blocked({"fake": "Ally Fix"})
    asyncio.run(reg.uninstall())
    assert fake.events == [("release", "Ally Fix")]
    reg.set_blocked({})
    asyncio.run(reg.uninstall())
    assert fake.events[-1] == "uninstall"


def test_status_names_the_parts_other_plugins_drive():
    m = _module(battery.Battery, blocked={"battery.charge_limit": "SimpleDeckyTDP"})
    m.supported = lambda: (False, "test")
    st = asyncio.run(m.status_async())
    assert st["blockedFeatures"] == {"charge_limit": "SimpleDeckyTDP"} and st["state"] == "not_supported"


# ------------------------------------------------------------------ parts of modules

def test_battery_leaves_the_charge_limit_to_another_plugin(monkeypatch):
    m = _module(battery.Battery, {"fullOnce": 80}, {"battery.charge_limit": "SimpleDeckyTDP",
                                                    "battery.mcu_powersave": "SimpleDeckyTDP"})
    written, armoury = [], []

    async def write(level):
        written.append(level)

    monkeypatch.setattr(m, "_write_limit", write)
    monkeypatch.setattr(battery, "set_armoury", lambda n, v: armoury.append((n, v)))
    with pytest.raises(RuntimeError):
        asyncio.run(m.charge_full_once())
    with pytest.raises(RuntimeError):
        asyncio.run(m.cancel_full_once())
    with pytest.raises(RuntimeError):
        asyncio.run(m.set_mcu_powersave(True))
    asyncio.run(m._full_loop())  # a full charge that was running ends without putting 80 % back
    assert written == [] and m.cfg["fullOnce"] is None
    asyncio.run(m.set_boot_sound(True))  # nobody else drives it
    assert armoury == [("boot_sound", "1")]


def test_vibration_keeps_the_parts_nobody_else_drives(monkeypatch):
    m = _module(vibration.Vibration, {"enabled": True, "enhanced": True, "mirror_triggers": True},
                {"vibration.strength": "Ally Vibe Control"})
    sent = []
    monkeypatch.setattr(m, "_write_hw", lambda l, r: sent.append((l, r)))
    monkeypatch.setattr(device, "has_impulse_triggers", lambda: True)
    monkeypatch.setattr(device, "has_enhanced_vibration", lambda: True)
    asyncio.run(m.apply())
    asyncio.run(m.revert())
    assert sent == []
    with pytest.raises(RuntimeError):
        asyncio.run(m.set_enabled(False))
    with pytest.raises(RuntimeError):
        asyncio.run(m.change_options({"left": 10}))
    assert m.cfg["enabled"] is True and m.cfg["left"] == 50
    from allycompanion import hidbpf
    assert m._ff_flags() == hidbpf.FLAG_CLAMP | hidbpf.FLAG_MIRROR
    m.ctx.blocked = {"vibration.triggers": "Ally Impulse"}
    assert m._ff_flags() == hidbpf.FLAG_CLAMP
    with pytest.raises(RuntimeError):
        asyncio.run(m.set_mirror(True))
    m.ctx.blocked = {"vibration": "ORIGAMI"}
    assert m._ff_flags() == 0


def test_profiles_leave_the_performance_profile_to_another_plugin(monkeypatch):
    m = _module(profiles.Profiles, {"perfBaseline": "balanced"}, {"profiles.performance": "SimpleDeckyTDP",
                                                                  "vibration.strength": "Ally Vibe Control"})
    perf = []
    monkeypatch.setattr(profiles, "get_perf_profile", lambda: "performance")
    monkeypatch.setattr(profiles, "set_perf_profile", lambda p: perf.append(p))
    asyncio.run(m.start())  # a game's profile from before the restart: not put back over theirs
    assert perf == [] and m.cfg["perfBaseline"] is None
    with pytest.raises(RuntimeError):
        asyncio.run(m.set_app(appId="42", part="performance", values={"profile": "low-power"}))
    with pytest.raises(RuntimeError):
        asyncio.run(m.set_app(appId="42", part="vibration", values={"left": 20}))

    class Target:
        values = "unset"

        def supported(self):
            return True, ""

        async def set_override(self, values):
            self.values = values

        async def notify(self):
            pass

    vib, light = Target(), Target()
    m.ctx.modules = {"vibration": vib, "lighting": light}
    m.cfg["apps"] = {"42": {"vibration": {"left": 20, "right": 20}, "lighting": {"mode": "static"},
                            "performance": {"profile": "low-power"}}}
    asyncio.run(m.on_app_changed("42"))
    assert vib.values is None and light.values == {"mode": "static"} and perf == []


# ------------------------------------------------------------------ taking back what is ours

def test_gyro_release_removes_only_its_own_override(tmp_path, monkeypatch):
    stock = tmp_path / "stock.yaml"
    stock.write_text(STOCK)
    override = tmp_path / "override.yaml"
    monkeypatch.setattr(gyro, "stock_path", lambda: str(stock))
    monkeypatch.setattr(gyro, "override_path", lambda: str(override))
    m = _module(gyro.Gyro, {"enabled": True})
    convar = []
    monkeypatch.setattr(m, "_set_convar", lambda present: convar.append(present))
    theirs = gyro.render(STOCK, gyro.sha256(str(stock)), "simple").replace("ally-companion", "ally-fix")
    override.write_text(theirs)
    asyncio.run(m.release("Ally Fix"))
    assert override.read_text() == theirs and convar == []
    override.write_text(gyro.render(STOCK, gyro.sha256(str(stock)), "complex"))
    asyncio.run(m.release("ORIGAMI"))
    assert not override.exists() and convar == [False]


def test_layout_release_keeps_ally_fix_drop_in(home, monkeypatch):
    d = home / ".config" / "systemd" / "user" / "steam-launcher.service.d"
    d.mkdir(parents=True)
    (d / gamepad_layout.LEGACY_DROPIN_NAME).write_text("Ally Fix's\n")
    (d / "zz-ally-companion-gamepad-layout.conf").write_text("ours\n")
    reloads = []

    async def reload():
        reloads.append(1)

    monkeypatch.setattr(steam, "daemon_reload", reload)
    m = _module(gamepad_layout.GamepadLayout, {"enabled": True})
    asyncio.run(m.release("Ally Fix"))
    assert (d / gamepad_layout.LEGACY_DROPIN_NAME).exists()
    assert not (d / "zz-ally-companion-gamepad-layout.conf").exists() and reloads == [1]


def test_handheld_daemon_keeps_the_controller_type(monkeypatch):
    from allycompanion.modules import emulation
    m = _module(emulation.Emulation, {"mode": "xbox-elite", "applied": ["xbox-elite", "mouse", "keyboard"]},
                {"emulation": "Handheld Daemon"})
    calls = []
    monkeypatch.setattr(emulation, "composite_path", lambda: calls.append("lookup") or "/x")
    monkeypatch.setattr(emulation, "set_targets", lambda p, t: calls.append(t))
    m.supported = lambda: (True, "")
    asyncio.run(m.reapply_if_enabled(force=True))
    asyncio.run(m.apply())
    asyncio.run(m.revert())
    assert calls == []  # neither switched nor put back over Handheld Daemon's controller
    assert conflicts.COVERS["Handheld Daemon"][0] == "emulation"
    p = _module(profiles.Profiles, {}, {"emulation": "Handheld Daemon"})
    assert p.part_blocked_by("controller") == "Handheld Daemon"
