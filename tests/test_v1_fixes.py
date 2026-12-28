"""Regression tests for pre-v1.0.0 audit fixes across core, modules, and workers."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from allycompanion import chains, conflicts, diagnostics, inputplumber, live, paths, safefs, uevent, util
from allycompanion.module import Context
from allycompanion.modules import audio as audio_mod
from allycompanion.modules import battery as battery_mod
from allycompanion.modules import fan as fan_mod
from allycompanion.modules import fsr4 as fsr4_mod
from allycompanion.modules import gamepad_layout as layout_mod
from allycompanion.modules import headphones as hp_mod
from allycompanion.modules import profiles as profiles_mod
from allycompanion.modules import vibration as vib_mod
from allyfsr4 import games as fsr4_games
from allyfsr4 import install as fsr4_install
from allyfsr4 import paths as fsr4_paths
from allyfsr4 import worker as fsr4_worker


def _ctx():
    async def emit(ev, payload):
        pass

    return Context(lambda: None, emit)


# ------------------------------------------------------------------ Core & Security

def test_chains_quote_escapes_newlines_and_control_chars():
    q = chains.quote('evil"\n} { "inject": true')
    assert "\n" not in q
    assert json.loads(q) == 'evil"\n} { "inject": true'


def test_util_user_groups_resolves_non_root_from_passwd(tmp_path, monkeypatch):
    passwd = tmp_path / "passwd"
    passwd.write_text("root:x:0:0:root:/root:/bin/bash\ndeck:x:1000:1000:Deck:/home/deck:/bin/bash\n")
    orig_open = open

    def fake_open(path, *args, **kwargs):
        if str(path) == "/etc/passwd":
            return orig_open(passwd, *args, **kwargs)
        return orig_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fake_open)
    monkeypatch.setattr(paths, "USER", "root")
    monkeypatch.setattr(os, "getgrouplist", lambda name, gid: [gid, 44] if name == "deck" else [0])
    assert util.user_name_for_uid(1000) == "deck"
    assert util.user_groups(1000, 1000) == [1000, 44]
    # Unknown non-root uid must NOT fall back to USER="root" (GID 0)
    assert util.user_groups(9999, 9999) == [9999]


def test_safefs_sha256_enforces_limit_outside_home(tmp_path):
    p = tmp_path / "big.bin"
    p.write_bytes(b"a" * 1024)
    assert safefs.sha256(str(p), limit=2048) == hashlib.sha256(b"a" * 1024).hexdigest()
    with pytest.raises(safefs.Refused):
        safefs.sha256(str(p), limit=100)


def test_uevent_parse_and_socket_cleanup_on_failure(monkeypatch):
    parsed = uevent.parse(b"change@/devices/power_supply/ACAD\x00ACTION=change\x00SUBSYSTEM=power_supply\x00")
    assert parsed is not None
    assert parsed["ACTION"] == "change"
    assert parsed["SUBSYSTEM"] == "power_supply"
    assert uevent.parse(b"libudev\x00foo=bar") is None

    closed = []

    class FakeSock:
        def setblocking(self, _b):
            pass

        def bind(self, _addr):
            raise OSError("netlink denied")

        def close(self):
            closed.append(True)

    async def _run():
        monkeypatch.setattr(uevent.socket, "socket", lambda *a, **kw: FakeSock())
        monkeypatch.setattr(uevent.socket, "AF_NETLINK", 16, raising=False)
        u = uevent.UeventMonitor()
        with pytest.raises(OSError, match="netlink denied"):
            u.start()
        assert closed == [True]
        assert u._sock is None

    asyncio.run(_run())


def test_diagnostics_includes_conflicts_and_live(monkeypatch):
    monkeypatch.setattr(conflicts, "active_plugins", lambda: ["AllyFanControl"])
    monkeypatch.setattr(conflicts, "blocked", lambda: {"fan": "AllyFanControl"})
    monkeypatch.setattr(live, "snapshot", lambda: {"cpuTempC": 55.0})
    monkeypatch.setattr(diagnostics.device, "info", lambda: {"board": "RC73XA"})
    monkeypatch.setattr(diagnostics.device, "stack", lambda: {})
    monkeypatch.setattr(diagnostics, "run", lambda *a, **kw: util.Result(0, "deck", ""))

    data = diagnostics.collect({"fan": {"state": "blocked"}})
    assert data["conflicts"]["active"] == ["AllyFanControl"]
    assert data["conflicts"]["blocked"] == {"fan": "AllyFanControl"}
    assert data["live"] == {"cpuTempC": 55.0}
    assert data["modules"] == {"fan": {"state": "blocked"}}


def test_inputplumber_restart_reapplies_emulation_and_resets_recovery(monkeypatch):
    calls = []

    class FakeMod:
        def __init__(self, mid):
            self.id = mid
            self.ctx = object()

        def supported(self):
            return True, ""

        def blocked_by(self):
            return None

        async def on_resume(self, gap):
            calls.append(("resume", self.id))

        def reset_recovery(self):
            calls.append(("reset", self.id))

    mods = {mid: FakeMod(mid) for mid in ("emulation", "vibration", "lighting")}
    monkeypatch.setattr(inputplumber, "run", lambda *a, **kw: (calls.append(("run", a)), util.Result(0, "", ""))[1])
    monkeypatch.setattr(inputplumber, "SETTLE_S", 0.0)

    ok, err = asyncio.run(inputplumber.restart(mods, {}, manual=True))
    assert ok is True and err == ""
    assert ("reset", "emulation") in calls
    assert ("resume", "emulation") in calls
    assert ("resume", "vibration") in calls
    assert ("resume", "lighting") in calls


# ------------------------------------------------------------------ FSR 4 CLI & Uninstall

def test_fsr4_worker_accepts_dash_prefixed_launch_options(tmp_path, monkeypatch, capsys):
    # Reproduces P0 bug: Steam launch options like "-dx12 -novid" crashed argparse
    # when passed without `--launch-options=...` / `--options=...` and `--`.
    data_dir = tmp_path / "data"
    game_dir = tmp_path / "game"
    game_dir.mkdir(parents=True)
    (game_dir / "amd_fidelityfx_dx12.dll").write_bytes(b"ffx")
    shim = tmp_path / "amdxc64.dll"
    shim.write_bytes(b"shim")
    dll_path = data_dir / "amdxcffx64.dll"
    data_dir.mkdir(parents=True)
    dll_path.write_bytes(b"amd-dll")

    monkeypatch.setattr(fsr4_paths, "ensure_dirs", lambda: None)
    monkeypatch.setattr(fsr4_worker.gpu, "detect", lambda: {"device": 0x150E, "family": 150, "rev": 20, "model": "INT8_LITE", "verified": True})
    manifest = str(data_dir / "manifest.json")
    orig_enable = fsr4_install.enable_game
    orig_disable = fsr4_install.disable_game
    orig_save = fsr4_install.save_launch_options
    monkeypatch.setattr(
        fsr4_worker.install, "enable_game",
        lambda appid, tdir, ginfo, launch_options="", watermark=False, managed=True: orig_enable(
            appid, tdir, ginfo, launch_options=launch_options, watermark=watermark, managed=managed,
            manifest_path=manifest, dll_path=str(dll_path), shim_path=str(shim),
        ),
    )
    monkeypatch.setattr(
        fsr4_worker.install, "disable_game",
        lambda appid, launch_options="": orig_disable(appid, launch_options=launch_options, manifest_path=manifest),
    )
    monkeypatch.setattr(
        fsr4_worker.install, "save_launch_options",
        lambda appid, opts: orig_save(appid, opts, manifest_path=manifest),
    )

    rc = fsr4_worker.main([
        "enable",
        "--launch-options=-dx12 -novid",
        "--",
        "1091500",
        str(game_dir),
    ])
    assert rc == 0
    en = json.loads(capsys.readouterr().out.strip())["data"]
    assert en["launchOptions"].startswith("WINEDLLOVERRIDES=amdxc64=n,b ")
    assert "-dx12 -novid" in en["launchOptions"]

    rc2 = fsr4_worker.main(["save-launch-options", "--options=-vulkan %command%", "--", "1091500"])
    assert rc2 == 0
    assert json.loads(capsys.readouterr().out.strip())["data"]["ok"] is True

    rc3 = fsr4_worker.main([
        "disable",
        f"--launch-options={en['launchOptions']}",
        "--",
        "1091500",
    ])
    assert rc3 == 0
    dis = json.loads(capsys.readouterr().out.strip())["data"]
    assert "-dx12 -novid" in dis["launchOptions"]
    assert "WINEDLLOVERRIDES=amdxc64=n,b" not in dis["launchOptions"]


def test_fsr4_restore_all_preserves_current_launch_options_and_uninstall_cleans_files(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    game_dir = tmp_path / "game"
    data_dir.mkdir()
    game_dir.mkdir()
    shim = tmp_path / "amdxc64.dll"
    shim.write_bytes(b"shim")
    dll_path = data_dir / "amdxcffx64.dll"
    dll_path.write_bytes(b"amd-dll")

    manifest = str(data_dir / "manifest.json")
    gpu_info = {"device": 0x150E, "family": 150, "rev": 20, "model": "INT8_LITE", "verified": True}

    en = fsr4_install.enable_game(
        "42", str(game_dir), gpu_info, launch_options="-dx12 %command%",
        manifest_path=manifest, dll_path=str(dll_path), shim_path=str(shim),
    )
    assert en["launchOptions"].startswith("WINEDLLOVERRIDES=amdxc64=n,b ")
    assert (game_dir / "amdxc64.dll").is_file()

    # Post-enable user edit ("MANGOHUD=1") must be kept when restore_all receives current_options
    current = {"42": "WINEDLLOVERRIDES=amdxc64=n,b MANGOHUD=1 -dx12 %command%"}
    restored = fsr4_install.restore_all(manifest_path=manifest, current_options=current)
    assert restored["restored"] == {"42": "MANGOHUD=1 -dx12 %command%"}
    assert not (game_dir / "amdxc64.dll").exists()

    # Re-enable and test Fsr4.uninstall() cleanup via safefs + userfs
    fsr4_install.enable_game("42", str(game_dir), gpu_info, manifest_path=manifest, dll_path=str(dll_path), shim_path=str(shim))
    assert (game_dir / "amdxc64.dll").is_file()
    removed = []
    monkeypatch.setattr(fsr4_mod.fsr4_paths, "MANIFEST_PATH", manifest)
    monkeypatch.setattr(fsr4_mod.safefs, "read_text", lambda p, limit=1 << 20: open(p).read())
    monkeypatch.setattr(fsr4_mod.safefs, "sha256", lambda p, limit=64 << 20: hashlib.sha256(open(p, "rb").read()).hexdigest())
    monkeypatch.setattr(fsr4_mod.userfs, "remove", lambda p: removed.append(p))
    m = fsr4_mod.Fsr4()
    m.bind(dict(fsr4_mod.Fsr4.defaults), _ctx())
    asyncio.run(m.uninstall())
    assert any(p.endswith("amdxc64.dll") for p in removed)
    assert any(p.endswith("amdxcffx64.dll") for p in removed)
    assert any(p.endswith("fsr4injector.gpu") for p in removed)


def test_fsr4_validate_manifest_and_shortcuts(tmp_path):
    with pytest.raises(ValueError):
        fsr4_install.validate_manifest({"bad": {"target_dir": "/tmp/g", "files": {}}})
    good = fsr4_install.validate_manifest({
        "123": {"target_dir": "/tmp/g", "files": {"amdxc64.dll": "a" * 64}},
    })
    assert list(good["123"]["files"].keys()) == ["amdxc64.dll"]

    # Non-Steam shortcut VDF parser
    userdata = tmp_path / "userdata" / "1001" / "config"
    userdata.mkdir(parents=True)
    game_dir = tmp_path / "nonsteam"
    game_dir.mkdir()
    (game_dir / "amd_fidelityfx_dx12.dll").write_bytes(b"ffx")
    vdf = (
        b"\x00shortcuts\x00\x000\x00"
        b"\x02appid\x00\x01\x00\x00\x00"
        b"\x01AppName\x00My NonSteam Game\x00"
        + b"\x01Exe\x00" + str(game_dir / "game.exe").encode() + b"\x00"
        + b"\x01StartDir\x00" + str(game_dir).encode() + b"\x00"
        + b"\x08\x08\x08"
    )
    (userdata / "shortcuts.vdf").write_bytes(vdf)
    found = fsr4_games.scan_shortcuts(str(tmp_path))
    assert len(found) == 1 and found[0]["name"] == "My NonSteam Game" and found[0]["nonSteam"] is True


# ------------------------------------------------------------------ Fan on SteamOS 3.9.2+

def test_fan_global_custom_curves_work_on_steamos_392_plus(monkeypatch):
    monkeypatch.setattr(fan_mod, "fixed_by_os", lambda: True)
    factory = {
        "temps": [40, 50, 60, 70, 80, 85, 90, 95],
        "pwm1": [20, 30, 40, 50, 60, 70, 85, 100],
        "pwm2": [20, 30, 40, 50, 60, 70, 85, 100],
    }
    written = []
    m = fan_mod.Fan()
    m.bind(dict(fan_mod.Fan.defaults), _ctx())
    monkeypatch.setattr(m, "supported", lambda: (True, ""))
    monkeypatch.setattr(m, "profile", lambda: "performance")
    monkeypatch.setattr(m, "enable_state", lambda: (1, 1))
    monkeypatch.setattr(m, "rpm", lambda: (3200, 3200))
    monkeypatch.setattr(m, "temp", lambda: 55.0)
    monkeypatch.setattr(m, "read_curve", lambda: factory)
    monkeypatch.setattr(m, "_floored", lambda c, _p: c)
    monkeypatch.setattr(m, "_write_enable", lambda v: written.append(("enable", v)))
    monkeypatch.setattr(m, "_write_curve", lambda c: written.append(("curve", c)))

    # Sleep pinning stays rejected on 3.9.2+
    with pytest.raises(RuntimeError, match="SteamOS 3.9.2"):
        asyncio.run(m.set_enabled(True))

    # Global custom curves are allowed and applied
    custom = {
        "temps": [35, 45, 55, 65, 75, 85, 90, 95],
        "pwm1": [15, 25, 35, 45, 55, 75, 90, 100],
        "pwm2": [15, 25, 35, 45, 55, 75, 90, 100],
    }
    async def _run():
        await m.set_curve(custom)
        assert m.cfg["customCurves"]["performance"] == custom
        assert m.details()["hasCustom"] is True
        assert any(w[0] == "curve" for w in written)
        await m.restore_factory()
        assert "performance" not in m.cfg["customCurves"]
        assert ("enable", 3) in written
        await m.stop()

    asyncio.run(_run())


# ------------------------------------------------------------------ Profiles & Power ordering

def test_profiles_pushes_performance_before_power_and_fan(monkeypatch):
    order = []

    class FakePower:
        id = "power"

        def supported(self):
            return True, ""

        def blocked_by(self):
            return None

        async def set_override(self, ov):
            order.append(("power", ov))

        async def notify(self):
            pass

    class FakeFan:
        id = "fan"

        def supported(self):
            return True, ""

        def blocked_by(self):
            return None

        async def set_override(self, curve):
            order.append(("fan", curve))

        async def notify(self):
            pass

    class FakeReg:
        modules = {"power": FakePower(), "fan": FakeFan()}

    async def fake_sleep(_s):
        order.append(("sleep",))

    monkeypatch.setattr(profiles_mod, "get_perf_profile", lambda: "balanced")
    monkeypatch.setattr(profiles_mod, "set_perf_profile", lambda prof: order.append(("perf", prof)))
    monkeypatch.setattr(profiles_mod.asyncio, "sleep", fake_sleep)

    entry = {
        "performance": {"profile": "performance"},
        "ppt": {"spl": 25, "sppt": 30, "fppt": 35},
        "gpu": {"level": "manual", "clockMHz": 1800},
        "fan": {"curve": {
            "temps": [40, 50, 60, 70, 80, 85, 90, 95],
            "pwm1": [20, 30, 40, 50, 60, 70, 85, 100],
            "pwm2": [20, 30, 40, 50, 60, 70, 85, 100],
        }},
    }
    ctx = _ctx()
    ctx.modules = {"power": FakePower(), "fan": FakeFan()}
    p = profiles_mod.Profiles()
    p.bind({**profiles_mod.Profiles.defaults, "apps": {"100": entry}}, ctx)

    asyncio.run(p._push(entry))
    assert [x[0] for x in order] == ["perf", "sleep", "power", "fan"]


# ------------------------------------------------------------------ Battery, Headphones, Vibration, Audio

def test_battery_uninstall_restores_charge_limit_during_full_once(monkeypatch):
    calls = []
    monkeypatch.setattr(battery_mod.dbus, "set_property", lambda *a: calls.append(a))
    monkeypatch.setattr(battery_mod.dbus, "try_get_property",
                        lambda _b, _p, _i, prop, **_kw: -1 if prop == "MaxChargeLevel" else 50)
    m = battery_mod.Battery()
    m.bind({**battery_mod.Battery.defaults, "fullOnce": 80}, _ctx())
    asyncio.run(m.uninstall())
    assert m.cfg["fullOnce"] is None
    assert any("MaxChargeLevel" in str(c) and 80 in c for c in calls)


def test_headphones_and_gamepad_layout_is_applied_require_enabled():
    hp = hp_mod.Headphones()
    hp.bind({**hp_mod.Headphones.defaults, "enabled": False,
             "eq": {"preamp": -3.0, "filters": [{"type": "bq_peaking", "freq": 1000, "gain": -2.0, "q": 1.0}]}}, _ctx())
    assert hp.is_applied() is False
    hp.cfg["enabled"] = True
    assert hp.is_applied() is True

    gl = layout_mod.GamepadLayout()
    gl.bind({**layout_mod.GamepadLayout.defaults, "enabled": False}, _ctx())
    assert gl.is_applied() is False


def test_vibration_linked_syncs_right_and_test_side_validation(monkeypatch):
    v = vib_mod.Vibration()
    v.bind({**vib_mod.Vibration.defaults, "left": 80, "right": 40, "linked": False}, _ctx())
    assert v.set_options({"linked": True}) is True
    assert v.cfg["left"] == 80 and v.cfg["right"] == 80

    with pytest.raises(ValueError, match="unknown vibration test side"):
        asyncio.run(v.test(side="middle"))


def test_audio_test_speakers_runs_pw_cat_and_reports_errors(monkeypatch):
    cmds = []

    def fake_subproc(cmd, **kwargs):
        cmds.append((cmd, kwargs))
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(audio_mod.subprocess, "run", fake_subproc)
    monkeypatch.setattr(audio_mod, "user_env", lambda: {"PATH": "/usr/bin"})
    monkeypatch.setattr(audio_mod, "_drop_kwargs", lambda: {})
    a = audio_mod.Audio()
    a.bind(dict(audio_mod.Audio.defaults), _ctx())

    asyncio.run(a.test_speakers())
    assert cmds and cmds[0][0][0] == "pw-cat" and len(cmds[0][1]["input"]) > 1000

    def fake_fail(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"no target")

    monkeypatch.setattr(audio_mod.subprocess, "run", fake_fail)
    with pytest.raises(RuntimeError, match="no target"):
        asyncio.run(a.test_speakers())
