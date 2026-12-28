"""Restarting InputPlumber, for the Reconnect button and for the controller emulation's recovery."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Tuple

from .log import logger
from .util import run

RESEND = ("vibration", "lighting", "emulation")  # MCU settings and target mode reset on InputPlumber restart
SETTLE_S = 3.0


async def restart(modules: Dict[str, Any], blocked: Dict[str, str], manual: bool = False) -> Tuple[bool, str]:
    """Restart InputPlumber, then re-apply vibration, lighting and controller emulation.
    Returns (ok, error)."""
    r = await asyncio.to_thread(run, ["systemctl", "restart", "inputplumber"], 30)
    if not r.ok:
        return False, (r.err or r.out).strip()[:200]
    await asyncio.sleep(SETTLE_S)
    for mid in RESEND:
        m = modules.get(mid)
        if not m or not m.supported()[0]:
            continue
        is_blocked = m.blocked_by() if getattr(m, "ctx", None) else blocked.get(mid)
        if is_blocked:
            continue
        if manual and mid == "emulation" and hasattr(m, "reset_recovery"):
            m.reset_recovery()
        try:
            await m.on_resume(0.0)
        except Exception as e:  # noqa: BLE001
            logger.warning("[inputplumber] %s resend failed after restart: %s", mid, e)
    return True, ""
