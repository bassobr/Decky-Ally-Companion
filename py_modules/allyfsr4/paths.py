"""Filesystem layout for the FSR 4 module; all user files live under ~/homebrew/data/Ally Companion/fsr4/."""
from __future__ import annotations

import os

from .constants import FFX_NAME, PLUGIN_NAME, SHIM_NAME


def _plugin_dir_default() -> str:
    here = os.path.dirname(os.path.abspath(__file__))  # .../py_modules/allyfsr4
    return os.path.abspath(os.path.join(here, os.pardir, os.pardir))


def _home_default() -> str:
    env = os.environ.get("DECKY_USER_HOME")
    if env:
        return env
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        expanded = os.path.expanduser(f"~{sudo_user}")
        if expanded.startswith("/"):
            return expanded
    return os.path.expanduser("~")


HOME = _home_default()
USER = os.environ.get("DECKY_USER") or os.environ.get("SUDO_USER") or os.environ.get("USER") or "deck"
PLUGIN_DIR = os.environ.get("ALLYCOMPANION_PLUGIN_DIR") or os.environ.get("DECKY_PLUGIN_DIR") or _plugin_dir_default()
DATA_DIR = os.environ.get("DECKY_PLUGIN_RUNTIME_DIR") or os.path.join(HOME, "homebrew", "data", PLUGIN_NAME)

RUNTIME_DIR = os.path.join(DATA_DIR, "fsr4")
DLL_PATH = os.path.join(RUNTIME_DIR, FFX_NAME)
MANIFEST_PATH = os.path.join(RUNTIME_DIR, "manifest.json")
TMP_DIR = os.path.join(RUNTIME_DIR, "tmp")
SHIM_PATH = os.path.join(PLUGIN_DIR, "bin", SHIM_NAME)
STEAM_ROOT = os.path.join(HOME, ".local", "share", "Steam")
SYSTEM_PYTHON = "/usr/bin/python3"

# Existing FSR4 Injector installation, imported on takeover so the user does not re-download AMD's DLL.
LEGACY_DATA_DIR = os.path.join(HOME, "homebrew", "data", "FSR4Injector")
LEGACY_SETTINGS_DIR = os.path.join(HOME, "homebrew", "settings", "FSR4Injector")


def ensure_dirs() -> None:
    for d in (RUNTIME_DIR, TMP_DIR):
        os.makedirs(d, exist_ok=True)
