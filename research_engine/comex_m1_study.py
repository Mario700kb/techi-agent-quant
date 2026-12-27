"""LAB study on ONE-minute bars: the 1-minute horizon, and Scalping protocol 6 with and without COMEX flow (``techi-comex-m1-study/1``).

A protocol of its own beside ``comex_edge_study`` and written before any result of it: the same eight conditions, control, checks and decision
on a finer clock (one bar = 1 minute instead of 5), plus the signals of protocol 6. It adds nothing to the 66 trials of that study and takes nothing
from its results.

It cannot run yet: the broker's M1 history is in quarantine. ``PLAN["data"]["release"]`` stays None until the operator releases it for internal
research, by a reviewed change; without it every path to a price is refused.

    MAQ_COMEX_M1_STUDY_AUTHORIZED=<plan sha256> python -m research_engine.comex_m1_study run --store DIR --cells FILE --out result.json
"""

from __future__ import annotations

import copy
import hashlib
import os
import statistics
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.intelligence import comex_replay, comex_value
from maq_api.intelligence.scorecard import Decision, Vote
from maq_api.research import jobs

from . import comex_cells, engine, factors, runner, scalp_replay_p6
from . import comex_edge_study as first
from . import scalp_edge_study as base
from .cross_asset_study import StudyRefused

FORMAT: Final = "techi-comex-m1-study/1"
ENV: Final = "MAQ_COMEX_M1_STUDY_AUTHORIZED"
XAU_M1: Final = "46adcd17ab421df17ba000c17a989c80ca1bd26973149b5cc7803b2b30a0c45a"

PLAN: Final[dict[str, Any]] = {
    **{k: copy.deepcopy(first.PLAN[k]) for k in ("windows", "hours_london", "decision", "entry", "event", "usual", "costs", "price_cells", "price_only")},
    "splits": {**first.PLAN["splits"], "trend_atr": 7.0},  # 240 bars instead of 48: 3 ATR x the root of 5
    "format": FORMAT,
    "written": "2026-12-27",
    "question": "do the conditions of techi-comex-edge-study/1 say something on a one-minute clock, and are the signals of protocol 6 better when "
                "the flow does not oppose them",
    "data": {
        "xauusd": XAU_M1, "xauusd_note": "M1 of terminal 870 (Raw Spread, DEMO), 2024-01-01 to 2025-09-25, development span; the same source and "
                                         "span as the registered M5 export, which it reproduces bar for bar",
        "release": None,  # the operator's decision that takes the file out of quarantine
        "comex": first.PLAN["data"]["comex"], "cells_sha256": first.PLAN["data"]["cells_sha256"],
        "dataset_checks": first.PLAN["data"]["dataset_checks"],
        **{k: first.PLAN["data"][k] for k in ("left_out_days", "left_out_why")},
        "failed_check": {**first.PLAN["data"]["failed_check"], "decision": None},  # the operator's decision of 2026-12-27 is about the first study only
    },
    "bar_minutes": 1,
    "outcome": "signed move from that open to the open h minutes later, in ATR(14) of M1; no stop and no target",
    "horizons_minutes": [1, 5],
    "groups": {k: f"{v} | on this clock 1 minute stands for 5, 3 for 15 and 12 for 60" for k, v in first.PLAN["groups"].items()},
    "protocol": {**first.PLAN["protocol"], "catalog": FORMAT, "timeframe": "M1", "horizons": "minutes"},
    "go": {**first.PLAN["go"], "class": first.PLAN["go"]["class"].replace("54 rows", "36 rows")},
    "protocol_6": {
        "what": "the signals of protocol 6, unchanged, all three strategies together (one replay), judged by techi-comex-value/1 as they are and "
                "with the flow as veto or confirm",
        "window": ["2024-01-29", "2025-09-25"], "engine": "scalping", "horizons_minutes": [1, 5, 15], "unit": "ATR(14) of M5 at the signal",
        "go": "adds_value (Holm over the six tests, both halves), also with the flow one minute later, and beyond what the price moves of 5 and 15 "
              "minutes explain: a proposal for a shadow test in PAPER, never a change of "
              "protocol 6",
        "also_recorded": "the replay's trades in R per strategy and side: a description, not a test",
    },
    "decay": {
        "what": "the edge of the same events when the entry comes 1, 2 or 3 minutes later than the next open, and the modelled cost as a share of the "
                "usual move of the horizon",
        "delays_minutes": [1, 2, 3],
        "use": "described after the decision: how fast a signal loses its worth before it could be executed. It decides nothing and chooses no delay",
    },
    "budget": {"selection_units": 43, "executions": 198,
               "count": "36 rows (9 x 2 x 2), 6 tests of protocol 6 and its one replay; every row and every test also one minute "
                        "later, the replay under two cost scenarios, 4 rows of the price alone, and the 36 rows at 3 delays",
               "raise": "never: no added group, horizon, hour or threshold after the first result"},
    "excluded": [*first.PLAN["excluded"][:2], "machine learning and any hosted model"],
    "known_before": "protocol 6 lost its costs on HistData M1 2018-2021 (techi-scalp-edge-study/1). At one minute the modelled cost is a large part "
                    "of the usual move, so a GO is unlikely; it is measured because the live engine works on this clock",
}  # fmt: skip


def plan_sha256() -> str:
    here = Path(__file__).resolve()
    return hashlib.sha256(runner.canonical({"plan": PLAN, "source": hashlib.sha256(here.read_bytes()).hexdigest(), "first": first.plan_sha256(),
                                            "replay": scalp_replay_p6.identity(base.configuration())})).hexdigest()  # fmt: skip


def _require_authorization() -> str:
    plan = plan_sha256()
    if PLAN["data"]["release"] is None:
        raise StudyRefused("quarantined", "the broker's M1 history has not been released by the operator")
    if None in (PLAN["data"]["cells_sha256"], PLAN["data"]["dataset_checks"]) or os.environ.get(ENV) != plan:
        raise StudyRefused("not_authorized", f"{ENV} must name the approved plan {plan}")
    if PLAN["data"]["failed_check"]["decision"] is None:
        raise StudyRefused("failed_check", "a check of the dataset fails and the operator has not decided about it")
    return plan


def signals_of(m: base.Market, spread_of: comex_replay.SpreadOf) -> list[Decision]:
    """The signals of protocol 6 as decisions at the next open; while one is judged (15 minutes) no other is taken. Two sides on one bar: none."""
    horizons = PLAN["protocol_6"]["horizons_minutes"]
    sides: dict[int, set[int]] = {}
    for events in m.events.values():
        for i, side in events:
            sides.setdefault(i, set()).add(side)
    bars, end = m.view.bars, m.view.bars[min(m.hi, len(m.view.bars)) - 1].time
    opens = {b.time: b.open for b in bars}
    out: list[Decision] = []
    free = bars[0].time
    for i, found in sorted(sides.items()):
        at, atr = bars[i].time + timedelta(minutes=1), m.view.atr[i]
        if len(found) > 1 or i < m.lo or i >= m.hi or at < free or at not in opens or not atr:
            continue
        free = at + timedelta(minutes=max(horizons))
        exits: dict[int, tuple[float, float] | None] = {}
        for h in horizons:
            then = at + timedelta(minutes=h)
            exits[h] = (opens[then], opens[then] + spread_of(then)) if then in opens and then < end else None
        out.append(Decision(f"P6:{at.isoformat()}", at, opens[at], opens[at] + spread_of(at), atr,
                            {comex_value.SYSTEM: Vote("ok", "BUY" if found == {1} else "SELL")}, exits))  # fmt: skip
    return out


def decay(m: base.Market) -> list[dict[str, Any]]:
    """Per group and horizon: the edge by the minutes lost before the entry, and what part of a usual move the cost takes. A description."""
    if m.market:
        _require_authorization()
    cost, out = base.cost_models(), []
    for minutes in PLAN["horizons_minutes"]:
        v = m.usable(minutes)
        moves = [abs(v.bars[i + 1 + minutes].open - v.bars[i + 1].open) / a for i in range(m.lo, m.hi - minutes - 1) if (a := v.atr[i])]
        for name, events in m.events.items():
            hourly = factors.hour_means(v, minutes, m.lo, m.hi, {i for i, _ in events})
            row: dict[str, Any] = {"factor": name, "minutes": minutes, "edge": {}}
            for late in (0, *PLAN["decay"]["delays_minutes"]):
                moved = [(i + late, s) for i, s in events if i + late < len(v) and v.bars[i + late].time - v.bars[i].time == late * timedelta(minutes=1)]
                found = factors.outcomes(v, moved, minutes, m.lo, m.hi, cost)
                row["edge"][str(late)] = base._mean([r["gross"] - r["side"] * hourly.get(r["hour"], 0.0) for r in found])
                if not late:
                    row["n"], paid = len(found), base._mean([r["cost_base"] for r in found])
                    row["cost_share"] = round(paid / statistics.fmean(moves), 6) if paid is not None and any(moves) else None
            out.append(row)
    return out


def protocol_6(bars: Sequence[engine.Bar], minutes: Sequence[comex_cells.Minute], *, source: str = "authorized_dev", reference: str | None = None,
               window: jobs.Window | None = None, resamples: int = comex_value.PROTOCOL["statistics"]["resamples"]) -> dict[str, Any]:  # fmt: skip
    if source != "synthetic":
        _require_authorization()
    window = window or first._window(PLAN["protocol_6"]["window"])
    m, replay = base.protocol_6(bars, window, market=False)  # authorized above, by this plan
    away = first.left_out(PLAN)
    found = [d for d in signals_of(m, first.spread_of()) if not away(d.t0.date())]
    result = first.judged(found, first.cells_of(minutes, window, PLAN), {b.time: b.open for b in m.view.bars}, PLAN["protocol_6"]["engine"],
                          window=window, source=source, reference=reference, resamples=resamples, templates=1)  # fmt: skip
    return {**result, "replay": base.summary(replay)}


def run(store: Path, cells: Path, out: Path) -> dict[str, Any]:
    plan = _require_authorization()

    def work(read: first.Files, note: first.Note) -> dict[str, Any]:
        _, bars, minutes = read
        rows, alone = first.windows_measured(bars, minutes, PLAN, _require_authorization, note)
        by = {m.start: m for m in minutes}
        lost = {name: decay(first.market(bars, by, first._window(days), plan=PLAN, authorize=_require_authorization)) for name, days in PLAN["windows"].items()}
        note(event="measured", part="decay")
        kept = protocol_6(bars, minutes, reference=f"plan {plan}")
        note(event="measured", part="protocol_6")
        return {"format": FORMAT, "decisions": first.decide(rows, PLAN), "rows": rows, "price_only": alone, "decay": lost, "filter": {"protocol_6": kept}}

    return first.once("comex_m1", plan, cells, out, lambda: first.load(store, cells, PLAN), work, PLAN["budget"])


def readiness(store: Path, cells: Path) -> dict[str, Any]:
    return first.readiness(store, cells, PLAN)


def main(argv: Sequence[str] | None = None) -> int:
    return first.command("comex_m1_study", argv, plan=lambda: {"plan_sha256": plan_sha256(), "plan": PLAN}, ready=readiness, start=run)


if __name__ == "__main__":
    sys.exit(main())
