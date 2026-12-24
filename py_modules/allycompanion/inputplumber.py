"""Restarting InputPlumber, for the Reconnect button and for the controller emulation's recovery."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Tuple

from .util import run

RESEND = ("vibration", "lighting")  # what the controller MCU loses when InputPlumber starts again
SETTLE_S = 3.0


async def restart(modules: Dict[str, Any], blocked: Dict[str, str]) -> Tuple[bool, str]:
    """Restart InputPlumber, then send the vibration and lighting settings to the controller again.
    Returns (ok, error)."""
    r = await asyncio.to_thread(run, ["systemctl", "restart", "inputplumber"], 30)
    if not r.ok:
        return False, (r.err or r.out).strip()[:200]
    await asyncio.sleep(SETTLE_S)
    for mid in RESEND:
        m = modules.get(mid)
        if m and m.supported()[0] and mid not in blocked:
            await m.on_resume(0.0)
    return True, ""
