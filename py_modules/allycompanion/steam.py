"""The Steam client as the systemd user service of the Decky user.

From Ally Fix (https://github.com/lonsdaleite/Ally-Fix, MIT). In gaming mode Steam runs as
steam-launcher.service in the user's systemd instance; restarting the service starts the client
afresh (the gyro fix's steam_dev.cfg line is read at start), SteamClient.User.StartRestart is the
fallback outside gaming mode.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict

from . import paths
from .log import logger
from .util import Result, run

SERVICE = "steam-launcher.service"


def dropin_dir() -> str:
    return os.path.join(paths.HOME, ".config", "systemd", "user", f"{SERVICE}.d")


def steam_dir() -> str:
    return os.path.join(paths.HOME, ".local", "share", "Steam")


async def user_systemctl(*args: str, timeout: float = 30.0) -> Result:
    return await asyncio.to_thread(run, ["systemctl", "--user", *args], timeout, True)


async def daemon_reload() -> None:
    r = await user_systemctl("daemon-reload")
    if not r.ok:
        raise RuntimeError(f"systemctl --user daemon-reload failed: {(r.err or r.out).strip() or r.rc}")


async def service_state() -> str:
    r = await user_systemctl("show", "-p", "ActiveState", "--value", SERVICE, timeout=10.0)
    return r.out.strip() if r.ok else ""


async def restart() -> Dict[str, Any]:
    """Restart the client with a fresh environment; only while it runs as the user service
    (gaming mode). The frontend falls back to Steam's own restart."""
    if await service_state() not in ("active", "activating", "reloading", "deactivating"):
        return {"ok": False, "error": f"{SERVICE} is not running"}
    r = await user_systemctl("restart", "--no-block", SERVICE)
    if not r.ok:
        return {"ok": False, "error": f"systemctl --user restart failed: {(r.err or r.out).strip() or r.rc}"}
    logger.info("%s restart requested", SERVICE)
    return {"ok": True, "error": ""}
