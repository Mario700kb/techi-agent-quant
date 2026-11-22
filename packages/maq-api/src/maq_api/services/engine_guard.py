"""Kill switches per engine (crypto plan phase 0, operator approved 2026-11-22).

Two levels, both enforced on the API's analysis -> PAPER path:

* the **global** kill switch (``logs/kill_switch.json`` / ``MAQ_KILL_SWITCH_FILE``, the one the
  CLI and the legacy loop use) stops every engine;
* an **engine** kill switch (``kill_switch_<engine>.json`` next to it) stops only that engine,
  e.g. ``binance_spot``: crypto stops, MT5 carries on.

Mode ``halt_new``: no new paid analysis and no new PAPER position for the engine; open positions
keep their stop loss / take profit / time limit (exits keep working). Mode ``flatten``: the
same, and the engine's open PAPER positions are closed at the next fresh quote (reason
``kill_switch``). An unreadable file counts as engaged (when in doubt, stop).

Before phase 0 the global switch was shown on the dashboard but not checked by the API's own
analysis path (only by the CLI loop and the engine pipeline); it is enforced here now.
"""

from __future__ import annotations

from dataclasses import dataclass

from maq_risk.kill_switch import KillSwitch, default_path
from maq_risk.models import KillSwitchMode, KillSwitchState

ENGINE_SWITCHES = ("binance_spot",)  # engines with their own switch (MT5 uses the global one)


@dataclass(frozen=True)
class Halt:
    scope: str  # "global" or the engine
    state: KillSwitchState

    @property
    def flatten(self) -> bool:
        return self.state.mode is KillSwitchMode.FLATTEN

    def reason(self) -> str:
        where = "global kill switch" if self.scope == "global" else f"{self.scope} kill switch"
        return f"{where} engaged ({self.state.mode.value}): {self.state.reason}"


def global_switch() -> KillSwitch:
    return KillSwitch()


def engine_switch(engine: str) -> KillSwitch:
    if engine not in ENGINE_SWITCHES:
        raise ValueError(f"no engine kill switch for {engine!r}")
    return KillSwitch(default_path().parent / f"kill_switch_{engine}.json")


def halted(engine: str) -> Halt | None:
    """Why ``engine`` must not open anything new, or None. The global switch wins."""
    state = global_switch().state()
    if state is not None:
        return Halt("global", state)
    if engine in ENGINE_SWITCHES:
        own = engine_switch(engine).state()
        if own is not None:
            return Halt(engine, own)
    return None
