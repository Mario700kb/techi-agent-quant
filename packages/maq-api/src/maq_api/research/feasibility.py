"""Cost feasibility of a strategy study, BEFORE it runs. Arithmetic only: no market data, no result, no gate.

DIAGNOSTIC (operator, 2026-12-23): no gate, engine or generator reads it. The assistant (OD-64) shows it to the operator before an idea
costs a trial. A study may go on after an objection; the sheet belongs into its preregistration. It answers three questions:

1. What do the costs take from one unit of planned risk, at the planned stop and under the cost stress?
2. How large must the edge before costs be, and how often must a fixed target be hit, against no edge at all?
3. How many trades does a true edge of the claimed size need to be seen?

Every price is in units of the instrument, R is the planned loss (stop + exit slippage + commission). The expected edge is the
study's own claim: take it from a source that saw no protected data. Without a claim the sheet gives no verdict on the edge.

    uv run python -m maq_api.research.feasibility --stop 1.0 --spread 0.20 --slippage 0.10 --commission 0.07 --target-r 1.2
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from statistics import NormalDist
from typing import Any, Final

FORMAT: Final = "techi-cost-feasibility/1"
ALPHA: Final = 0.05  # one-sided, before the correction for the number of hypotheses
POWER: Final = 0.80


@dataclass(frozen=True)
class Plan:
    stop: float  # distance of the stop from the fill
    spread: float
    slippage: float  # per side
    commission: float  # round trip, as a price distance (money per lot / money of 1.0 for one lot)
    target_r: float | None = None  # net reward/risk of a fixed target; None = no fixed target
    spread_stress: float = 2.0
    slippage_stress: float = 2.0
    commission_stress: float = 1.0
    edge_r: float | None = None  # the claimed mean BEFORE costs, in R
    sd_r: float = 1.0  # spread of one trade's result, in R
    trades: int | None = None  # the trades the dataset can give
    hypotheses: int = 1

    def __post_init__(self) -> None:
        numbers = (self.stop, self.spread, self.slippage, self.commission, self.spread_stress, self.slippage_stress,
                   self.commission_stress, self.sd_r)  # fmt: skip
        if (
            not all(math.isfinite(x) for x in numbers)
            or min(self.spread, self.slippage, self.commission) < 0
        ):
            raise ValueError("costs are finite numbers, never negative")
        if (
            self.stop <= 0
            or self.sd_r <= 0
            or self.hypotheses < 1
            or (self.trades is not None and self.trades < 1)
        ):
            raise ValueError("stop, sd_r, hypotheses and trades are positive")
        if min(self.spread_stress, self.slippage_stress, self.commission_stress) < 1:
            raise ValueError("a stress never lowers a cost")
        if self.target_r is not None and not (math.isfinite(self.target_r) and self.target_r > 0):
            raise ValueError("target_r is positive")
        if self.edge_r is not None and not math.isfinite(self.edge_r):
            raise ValueError("edge_r is a finite number")


def trades_needed(edge_r: float, sd_r: float = 1.0, *, hypotheses: int = 1) -> int | None:
    """Trades to see a true mean of ``edge_r`` (after costs) with 80 % power, one-sided 5 % shared by all hypotheses.
    Independent trades: trades of one session move together, so the real need is higher. None: no edge, no number."""
    if edge_r <= 0:
        return None
    z = NormalDist().inv_cdf(1 - ALPHA / hypotheses) + NormalDist().inv_cdf(POWER)
    return math.ceil((z * sd_r / edge_r) ** 2)


def sheet(plan: Plan) -> dict[str, Any]:
    risk = plan.stop + plan.slippage + plan.commission
    cost = (plan.spread + 2 * plan.slippage + plan.commission) / risk
    extra = (plan.spread * (plan.spread_stress - 1) + 2 * plan.slippage * (plan.slippage_stress - 1)
             + plan.commission * (plan.commission_stress - 1)) / risk  # fmt: skip
    out: dict[str, Any] = {
        "format": FORMAT, "gating": False, "planned_loss": round(risk, 6), "cost_r": round(cost, 4),
        "cost_r_stress": round(cost + extra, 4), "gross_edge_needed_r": round(cost, 4),
        "gross_edge_needed_r_stress": round(cost + extra, 4),
    }  # fmt: skip
    if plan.target_r is not None:
        # from the decision price the stop is nearer and the target farther by spread and entry slippage
        shift = plan.spread + plan.slippage
        up = plan.target_r * risk + plan.slippage + plan.commission + shift
        down = max(plan.stop - shift, 0.0)
        out["win_rate"] = {
            "no_edge": round(down / (up + down), 4), "needed": round(1 / (1 + plan.target_r), 4),
            "needed_stress": round((1 + extra) / (1 + plan.target_r), 4),
            "assumes": "every trade ends at its stop or target; a time limit lowers both ends",
        }  # fmt: skip
    objections: list[str] = []
    if plan.edge_r is None:
        out["edge"] = None
        objections.append("no_edge_claimed")
    else:
        net, stressed = plan.edge_r - cost, plan.edge_r - cost - extra
        need = trades_needed(net, plan.sd_r, hypotheses=plan.hypotheses)
        out["edge"] = {"gross_r": plan.edge_r, "net_r": round(net, 4), "net_r_stress": round(stressed, 4),
                       "trades_needed": need, "trades_available": plan.trades}  # fmt: skip
        if net <= 0:
            objections.append("edge_below_cost")
        elif stressed <= 0:
            objections.append("edge_below_stressed_cost")
        if need is not None and plan.trades is not None and plan.trades < need:
            objections.append("too_few_trades")
    if plan.target_r is not None and out["win_rate"]["needed_stress"] >= 1:
        objections.append("target_cannot_pay_the_stress")
    out["objections"] = objections
    return out


#: the recorded cells of the feasibility map of gold (OD-63), copied from its result: ``test_evidence_first.py`` compares them
MAP: Final = Path(__file__).with_name("feasibility_map.json")
MAP_MINUTES: Final = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}
SESSIONS: Final = ("asia", "asia_london", "london", "london_new_york", "new_york", "off_hours")


@lru_cache(maxsize=1)
def recorded_map() -> dict[str, Any]:
    found: dict[str, Any] = json.loads(MAP.read_text(encoding="utf-8"))
    return found


def held_for(minutes: int, session: str | None = None) -> dict[str, Any]:
    """What a gold trade that is held about ``minutes`` costs against the usual move of that time: the map's bar below and above it.
    The economics follow the holding time, never the chart a rule is read on. It holds no direction: a low cost is no advantage."""
    if not 1 <= minutes <= 1440:
        raise ValueError("a holding time between 1 minute and 1 day")
    if session is not None and session not in SESSIONS:
        raise ValueError(f"session: one of {', '.join(SESSIONS)}")
    below = max((k for k, v in MAP_MINUTES.items() if v <= minutes), key=MAP_MINUTES.__getitem__)
    above = min((k for k, v in MAP_MINUTES.items() if v >= minutes), key=MAP_MINUTES.__getitem__)
    kept, cells = recorded_map(), {}
    for frame in dict.fromkeys((below, above)):
        of = kept["cells"][frame]
        name = session if session in of else "all"  # a day has no session, and no H4 bar opens in the Asia/London overlap
        cells[frame] = {"session": name, "windows": of[name]}
    return {"holding_minutes": minutes, "bars": cells, "plan_sha256": kept["plan_sha256"],
            "read": "break_even is the share of trades that must go the right way to pay the cost of one such bar; null = not even all of them pay. "
                    "years_at_55 and years_at_60: history needed to see a rule that is right that often, one trade a day; null = it does not pay"}  # fmt: skip


def scalping_plan(
    atr_m1: float, spread: float, *, value_per_price: float = 100.0, **more: Any
) -> Plan | None:
    """The stop and the costs of the frozen scalping rules (protocols 1 to 4) at one ATR and one spread, or None when the
    rules open nothing there. The minimum configuration: 7 USD a lot, 0.10 slippage a side."""
    from maq_api.scalping import signals
    from maq_api.scalping.config import ScalpingConfig
    from maq_api.scalping.risk import MIN_STOP_SPREADS

    config = ScalpingConfig()
    stop = max(signals.STOP_ATR * atr_m1, MIN_STOP_SPREADS * spread)
    if stop > signals.MAX_STOP_ATR * atr_m1 or spread > config.max_spread:
        return None
    return Plan(stop=stop, spread=spread, slippage=config.slippage_per_side,
                commission=config.commission_per_lot / value_per_price, target_r=signals.TARGET_R, **more)  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="maq_api.research.feasibility", description="Cost feasibility sheet (diagnostic)"
    )
    for name in ("stop", "spread", "slippage", "commission"):
        parser.add_argument(f"--{name}", type=float, required=True)
    parser.add_argument("--target-r", type=float)
    parser.add_argument(
        "--edge-r", type=float, help="the claimed mean before costs, from an uncontaminated source"
    )
    parser.add_argument("--sd-r", type=float, default=1.0)
    parser.add_argument("--trades", type=int)
    parser.add_argument("--hypotheses", type=int, default=1)
    for name in ("spread", "slippage", "commission"):
        parser.add_argument(
            f"--{name}-stress", type=float, default=1.0 if name == "commission" else 2.0
        )
    try:
        print(json.dumps(sheet(Plan(**vars(parser.parse_args(argv)))), indent=2))
    except ValueError as error:
        parser.error(str(error))
    return 0  # a diagnostic: an objection is no failure


if __name__ == "__main__":
    raise SystemExit(main())
