"""Feature modules in display order. The frontend groups them into pages (Audio: audio, mic, headphones;
Graphics: display, fsr4; Controller: emulation, vibration, gyro, gamepad_layout;
Power & battery: power, cpu_boost, fan, battery; Lighting: lighting; Game profiles: profiles; News: news)."""
from __future__ import annotations

from typing import List, Type

from ..module import Module
from .audio import Audio
from .battery import Battery
from .cpu_boost import CpuBoost
from .display import Display
from .emulation import Emulation
from .fan import Fan
from .fsr4 import Fsr4
from .gamepad_layout import GamepadLayout
from .gyro import Gyro
from .headphones import Headphones
from .lighting import Lighting
from .mic import Mic
from .news import News
from .power import Power
from .profiles import Profiles
from .vibration import Vibration

MODULES: List[Type[Module]] = [Audio, Mic, Headphones, Display, Fsr4, Emulation, Vibration, Gyro, GamepadLayout, Power,
                               CpuBoost, Fan, Battery, Lighting, Profiles, News]
