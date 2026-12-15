"""Operating profiles: one engine, three parameter sets. INTRADAY is the running baseline.

A profile is data. It cannot change a risk limit, a lock, a provider or a budget, and an inactive profile is
never read by a production path.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Final

from maq_api.fusion2.flags import SCALPING_S1_RELEASED


@dataclass(frozen=True)
class Profile:
    name: str
    instrument: str
    analysis_timeframes: tuple[str, ...]
    entry_validity_minutes: int  # how long a conditional entry may wait
    max_position_minutes: int
    status: str  # baseline | inactive
    requirements: tuple[str, ...] = ()
    availability: str = "active"  # active | blocked (shadow only, gates open) | available (prepared, not started)


PROFILES: Final[tuple[Profile, ...]] = (
    Profile("SCALPING", "XAUUSD", ("M5",), 10, 60, "inactive",
            ("S0 technical measurement approved, run and reviewed",
             "Verified quote coverage and a measured spread and cost per session",
             "A structured scalping plan source within the AI budget (operator decision)"), "blocked"),
    Profile("INTRADAY", "XAUUSD", ("M15", "H1"), 60, 1440, "baseline"),
    Profile("SWING", "XAUUSD", ("H1",), 240, 1440, "inactive",
            ("A financing (swap) model for positions held over the daily break", "A separate written approval"), "available"),
)  # fmt: skip
BY_NAME: Final = {p.name: p for p in PROFILES}
ACTIVE: Final = BY_NAME["INTRADAY"]


def view(s0_active: bool = False) -> dict[str, Any]:
    return {"active": ACTIVE.name, "profiles": [asdict(p) for p in PROFILES],
            "scalping": {"direct_ai_scalping": "NO-GO", "s0": "measuring" if s0_active else "ready_not_started",
                         "s1": "released" if SCALPING_S1_RELEASED else "off_no_go"}}  # fmt: skip
