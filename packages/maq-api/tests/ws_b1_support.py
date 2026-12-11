"""WS-B1 test support: SYNTHETIC, deterministic bars (never broker data) and the pinned specification set.

``synthetic_bars`` is a seeded random walk on UTC Monday..Friday bars (no weekend bar) around 2000. It is the only
input of the byte-identity pins in ``test_ws_b1_engine_v3.py``: the digests there were computed with the BASELINE
engine (commit 25c6ba3, before techi-strategy/3) on exactly these bars, and must never change.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from research_engine import engine

ROOT = Path(__file__).resolve().parents[3]
START = datetime(2024, 3, 4, tzinfo=UTC)  # a Monday; the window spans the 2024-03-10 US DST switch
RULE = "gmt2_gmt3_us_dst"
GOLD = engine.Contract(
    tick_size=0.01,
    tick_value=1.0,
    volume_min=0.01,
    volume_step=0.01,
    point=0.01,
    contract_size=100.0,
)
DAYS = {"M5": 15, "M15": 30, "H1": 60}
#: every bundled techi-strategy/1 template and every frozen B3 techi-strategy/2 file
PINNED_FILES = (
    "config/strategies/SF-XAU-H1-MOM-001.v0.4.yaml",
    "config/strategies/SF-XAU-H1-MOM-001.v0.5.yaml",
    "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml",
    "config/strategies/SF-XAU-M5-MOM-001.v0.1.yaml",
    "config/strategies/SF-XAU-M5-MOM-001.v0.2.yaml",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.1.yaml",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.yaml",
    "config/strategies/SF-XAU-M5-MOM-001.v0.5.yaml",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H1-TSM-V1.v0.1.yaml",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H1-TSM.v0.1.yaml",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB-V1.v0.1.yaml",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB.v0.1.yaml",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H5-VEX-V1.v0.1.yaml",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H5-VEX.v0.1.yaml",
)


def synthetic_bars(
    minutes: int, days: int, seed: int = 7, start: datetime = START
) -> list[engine.Bar]:
    """SYNTHETIC: ``days`` trading days (Mon..Fri) of ``minutes`` bars; a seeded random walk with a varying spread."""
    rng = random.Random(seed)
    out: list[engine.Bar] = []
    price = 2000.0
    t, trading = start, 0
    step = timedelta(minutes=minutes)
    while trading < days:
        if t.weekday() < 5:
            o = price
            drift = rng.gauss(0.0, 0.9 * (minutes / 5) ** 0.5)
            c = round(o + drift, 2)
            h = round(max(o, c) + abs(rng.gauss(0.0, 0.5)), 2)
            lo = round(min(o, c) - abs(rng.gauss(0.0, 0.5)), 2)
            spread = round(0.15 + 0.1 * rng.random() + (0.4 if t.hour == 21 else 0.0), 2)
            out.append(engine.Bar(t, o, h, lo, c, spread))
            price = c
        t += step
        if t.hour == 0 and t.minute == 0 and (t - step).weekday() < 5:
            trading += 1
    return out


def load_yaml(rel: str) -> dict[str, Any]:
    data = yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def costs(modeled: bool = False) -> engine.Costs:
    """The run costs; ``modeled``: a SYNTHETIC session-bucket spread model (gives the broker session to the
    templates' ``server_session_window`` rollover filter)."""
    model = None
    if modeled:
        from maq_api.factory.market_research import BUCKETS

        points = {b: 20.0 + 5.0 * i for i, b in enumerate(sorted(BUCKETS))}
        model = engine.SpreadModel.from_session_buckets(points, point=0.01, multiplier=1.0, scenario="base",
                                                        rule=RULE, profile_sha256="0" * 64)  # fmt: skip
    return engine.Costs(slippage=0.05, commission_per_lot=7.0, timezone_rule=RULE, spread_model=model,
                        margin_leverage=200.0 if modeled else None)  # fmt: skip


def v2_variants() -> dict[str, dict[str, Any]]:
    """Two SYNTHETIC techi-strategy/2 variants of the M5 v0.1 template exercising every /2 element: a higher
    timeframe, a time window, take_profit_r, at_time, the stop floor (v2a); a level stop, the stop cap, a leg
    anchor with once_per, session_open and diff (v2b)."""
    base = load_yaml("config/strategies/SF-XAU-M5-MOM-001.v0.1.yaml")
    a = {**base, "format": "techi-strategy/2", "conventions": []}
    a["indicators"] = {**base["indicators"], "ema20_h1": {"kind": "ema", "period": 20, "source": "close",
                                                           "timeframe": "H1"}}  # fmt: skip
    a["entries"] = [{"side": e["side"], "all": [*e["all"], {"op": "gt" if e["side"] == "buy" else "lt",
                                                            "left": "close", "right": "ema20_h1"}]}
                    for e in base["entries"]]  # fmt: skip
    a["exits"] = {"atr": "atr14", "stop_loss_atr": 1.5, "take_profit_r": 1.5, "max_bars": 24,
                  "at_time": {"clock": "new_york", "time": "16:00"}, "min_stop_distance": 0.5}  # fmt: skip
    a["filters"] = {"time_window": [{"clock": "london", "start": "07:00", "end": "17:00"}]}
    b = {**base, "format": "techi-strategy/2", "conventions": []}
    b["indicators"] = {**base["indicators"],
                       "pl20": {"kind": "lowest_since_highest", "period": 20},
                       "open_ldn": {"kind": "session_open", "period": 1, "source": "open", "clock": "london",
                                    "at": "08:00"},
                       "from_open": {"kind": "diff", "period": 1, "source": "close", "subtrahend": "open_ldn"}}  # fmt: skip
    b["entries"] = [{"side": "buy", "once_per": "pl20",
                     "all": [{"op": "gt", "left": "close", "right": "hh10"},
                             {"op": "gt", "left": "from_open", "right": {"factor": 0.2, "of": "atr14"}}]}]  # fmt: skip
    b["exits"] = {"atr": "atr14", "stop_loss_atr": 0.2, "take_profit_r": 2.0, "max_bars": 36,
                  "stop_level": {"buy": "ll10"}, "max_stop_distance": {"factor": 4.0, "of": "atr14"}}  # fmt: skip
    return {"v2a": a, "v2b": b}


def pinned_specs() -> dict[str, Any]:
    from maq_api.factory.spec import load

    out = {rel: load(load_yaml(rel)) for rel in PINNED_FILES}
    out.update({name: load(data) for name, data in v2_variants().items()})
    return out


def pinned_runs() -> dict[str, str]:
    """``{file|variant: Result.digest()}`` for every pinned file on its own timeframe's synthetic bars."""
    out: dict[str, str] = {}
    for rel, spec in pinned_specs().items():
        minutes = engine.TIMEFRAME_MINUTES[spec.timeframe]
        bars = synthetic_bars(minutes, DAYS[spec.timeframe])
        out[f"{rel}|full"] = engine.run(spec, bars, GOLD, costs()).digest()
        try:
            out[f"{rel}|gaps"] = engine.run(spec, bars, GOLD, costs(), start=len(bars) // 3,
                                            reject_unsupported_gaps=True).digest()  # fmt: skip
        except (
            engine.GapRejected
        ) as error:  # the weekend is an unsupported gap for an open position
            out[f"{rel}|gaps"] = f"GapRejected {error.before.isoformat()}"
        out[f"{rel}|modeled"] = engine.run(spec, bars, GOLD, costs(modeled=True)).digest()
    return out
