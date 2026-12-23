"""How the speaker DSP calls the converter (speaker-tuning-to-easyeffects v2026.11.1, f37f847)."""
import copy
import types

from allydsp import convert, settings, util, worker


def test_extras_flags_ask_for_dialog_explicitly():
    # The converter bypasses the dialog enhancer unless --enable dialog is given (v2026.11).
    from allydsp.convert import extras_flags
    base = {"autogain": True, "dialog": True, "regulator": True, "virtualBass": True}
    assert extras_flags(base) == ["--enable", "autogain", "--enable", "dialog"]
    assert extras_flags({**base, "dialog": False, "regulator": False}, allow_virtual_bass=True) == [
        "--enable", "autogain", "--disable", "dialog", "--disable", "regulator", "--enable", "virtual-bass"]
    assert extras_flags({}) == ["--enable", "autogain", "--enable", "dialog"]


def test_the_converter_writes_into_its_own_folder_without_a_wireplumber_hook(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(convert, "converter_ok", lambda: True)
    monkeypatch.setattr(convert, "venv_python", lambda: str(tmp_path / "python"))
    (tmp_path / "python").write_text("")
    monkeypatch.setattr(convert.paths, "TMP_DIR", str(tmp_path / "tmp"))
    monkeypatch.setattr(convert, "run", lambda cmd, **kw: calls.append(cmd) or util.Result(1, "", "stop here"))
    try:
        convert.convert_one("/tuning.xml", "game", "balanced", "alsa_output.speaker", {"dialog": True})
    except RuntimeError:
        pass
    cmd = calls[0]
    folder = cmd[cmd.index("--pipewire-confd-dir") + 1]
    assert folder == str(tmp_path / "tmp" / "conv_game_balanced") and "--output-dir" not in cmd
    assert cmd[cmd.index("--speaker-port-hook") + 1] == "off"  # headphones are the plugin's job (jackwatch)
    assert cmd[-4:] == ["--enable", "autogain", "--enable", "dialog"]


def test_presets_are_stale_for_other_extras_or_another_converter():
    s = copy.deepcopy(settings.DEFAULTS)
    s["setup"].update({"extrasSignature": settings.extras_signature(s["extras"]), "converterVersion": "f37f847"})
    assert not settings.presets_stale(s) and not settings.presets_stale(s, "f37f847")
    assert settings.presets_stale(s, "abcdef0")  # the plugin brought another converter
    s["extras"]["dialog"] = not s["extras"]["dialog"]
    assert settings.presets_stale(s) and settings.presets_stale(s, "f37f847")


def test_a_reconversion_records_the_converter_it_used(monkeypatch):
    recorded = {}
    monkeypatch.setattr(worker.asus_fetch, "current_xml", lambda: "/tuning.xml")
    monkeypatch.setattr(worker.hardware, "pw_dump", lambda: [])
    monkeypatch.setattr(worker.hardware, "find_speaker_sink", lambda dump: {"name": "alsa_output.speaker"})
    monkeypatch.setattr(worker.settings, "load", lambda: {"extras": {"dialog": True}})
    monkeypatch.setattr(worker.settings, "update_section", lambda name, values: recorded.update({name: values}))
    monkeypatch.setattr(worker.convert, "convert_all", lambda *a, **kw: {"game/balanced": "ok"})
    monkeypatch.setattr(worker.convert, "converter_version", lambda: "f37f847")
    monkeypatch.setattr(worker, "progress", lambda ev: None)
    worker.cmd_convert(types.SimpleNamespace())
    assert recorded["setup"]["converterVersion"] == "f37f847"
    assert recorded["setup"]["extrasSignature"] == settings.extras_signature({"dialog": True})
