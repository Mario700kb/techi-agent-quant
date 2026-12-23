"""LAB study of the two intraday XAUUSD hypotheses that need the dollar and silver, ``techi-cross-asset-study/1``.

B "unconfirmed gold move" (first) and A "unfinished dollar pass-through" (second), written and frozen on 2026-12-23
before any test (``docs/phase-3/SF_USD_SILVER_HYPOTHESES.md``). Nothing here is a new engine: the rules are ordinary
``techi-strategy/4`` specifications, their inputs come from ``maq_api.features.confirmation``, and ``engine.run`` fills
them with the same spread, slippage, commission and stop-first rules as every other version. One difference: an hour
with missing source minutes is executed on the minutes it has (its first price is the entry or exit price), because
waiting for the next complete hour would move the 20:00 exit past the daily break. The four inputs never read such an
hour; ATR14, which sets the stop, does. Trades held across missing minutes and late exits are counted in the result.

* ``PLAN`` holds every number: rules, controls, costs, datasets, pass rules. ``plan_sha256`` binds it together with the
  source of the code that decides a value. Changing anything gives another plan.
* :func:`run` reads market data only when ``MAQ_CROSS_ASSET_STUDY_AUTHORIZED`` equals that sha256, which the operator
  approves. Without it only :func:`readiness` works: it prepares the bars and the inputs and counts the days whose
  inputs are complete; it takes no decision, opens no trade and reports no price.
* The two periods (2018-2021, 2024-2025) are separate runs: no window, position or statistic crosses the years
  2022-2023, which stay reserved for validation.
* The result is written once. It passes no gate and promotes nothing: G1-G3 and G5 are reported per period with the
  frozen thresholds of ``protocol.GATES``; G4 needs the trial ledger and is computed there, never here.

    MAQ_CROSS_ASSET_STUDY_AUTHORIZED=<plan sha256> python -m research_engine.cross_asset_study run B \\
        --store DIR --out result.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

import maq_api
from maq_api.factory.spec import StrategySpec
from maq_api.factory.spec import load as load_strategy
from maq_api.features import confirmation, featurefile, multiseries
from maq_api.research import jobs

from . import engine, protocol, runner

FORMAT: Final = "techi-cross-asset-study/1"
ENV: Final = "MAQ_CROSS_ASSET_STUDY_AUTHORIZED"
HOUR: Final = timedelta(hours=1)
GAP_POLICY: Final = engine.GAP_POLICY_SOURCE

PLAN: Final[dict[str, Any]] = {
    "format": FORMAT,
    "written": "2026-12-23",
    "rules_text_sha256": "984acd5ca11c11be1d0ab8c1f60bd5fe70cfade1bbd01fcfeccfea08e4a6f40b",
    "order": ["B", "A"],
    "hypotheses": {
        "B": {"title": "Unconfirmed gold move", "decision_utc": "14:00", "exit_utc": "20:00", "stop_atr14": 1.5,
              "size_std": 1.0, "explained_share": 0.5},
        "A": {"title": "Unfinished dollar pass-through", "decision_utc": "08:00", "exit_utc": "16:00",
              "stop_atr14": 2.0, "dollar_std": 1.0},
    },
    "controls": {
        "other_side": "B: gold moves that the dollar and silver DO explain; A: gold has already made the implied move",
        "old_confirmation": "the dollar and silver returns of the same hour one trading day earlier",
    },
    "diagnostics": {"B": ["entry one hour later, same exit", "London summer and winter apart"]},
    "one_trade_a_day": True,
    "target": None,
    # USD per ounce and round trip: spread 0.20, slippage 0.05 a fill, commission 0.07 (7 USD a lot). The spread of
    # 2018-2021 is an assumption: no broker quote exists for those years
    "costs": {"spread_points": 20.0, "slippage_points": 5.0, "commission_per_lot": 7.0, "stress_multiplier": 2.0},
    "account": {"balance": 1_000_000.0, "risk_per_trade": 0.0025,
                "why": "a balance at which rounding to 0.01 lot changes no result; drawdown is a share of it"},
    "periods": {
        "2018-2021": ["1828d9a96010b00ba0de4f71bab6687ebdaca7ee356e0849fdc2e451f5324913",
                      "aff8b732b136e18de6b9f3ea59128e8bd2603d9e3b61fa58b97a60a714c1e863"],
        "2024-2025": ["1a6e3a55e5c10bfa7a275162d5a04dbdb30cd35e234da793def0b76ae6f17ead"],
    },
    "dollar_silver": "c08fa2939fd9d890f9462396ef911052a557189663e0f15bc01aea76bb36dad8",
    "pass_rules": {
        "mean_net_r": "above zero, one-sided t statistic, normal tail; Holm over the two hypotheses at 5 %: 2.5 % for "
                      "the first; the second gets 5 % only if the first passed",
        "family": 2, "alpha": 0.05,
        "doubled_cost": "mean net R above zero",
        "sides": "mean net R of buys and of sells zero or more",
        "periods": "mean net R above zero in both periods",
        "controls": "mean net R above both controls",
        "season": "B only: not positive in London summer alone",
    },
    # what the rules text left open, decided before any run
    "clarifications": [
        "a missing gold hour between the ends of the six-hour move: no trade that day",
        "a regression window needs the inherited 100 defined decisions; undefined ones are left out",
        "usd_ret_z is the existing feature (its own staleness rule); every other dollar or silver value has age 0",
        "in the control old_confirmation the regression coefficients stay those of the decision day",
        "entry and time exit fill at the first price at or after 14:00 / 20:00 (08:00 / 16:00) UTC",
        "an hour with missing source minutes is traded on the minutes it has; ATR14 includes it, the four inputs do not",
        "usd_ret_z is defined by its code: the deviation of the 500 decisions BEFORE this one, mean subtracted; the "
        "rules text describes it as including this one with the mean not subtracted",
        "Holm is applied in a fixed order: the first hypothesis must pass at 2.5 % whatever the second does",
        "the diagnostic entry one hour later uses that hour's ATR",
        "the hourly gold-dollar correlation peaks at lag 0 in every season (data check of 2026-12-23)",
        "no trade on days when the CME closes metals early or all day (US holidays, computed by rule)",
    ],
}  # fmt: skip

#: the sources that decide a value of this study (beside the engine's own identity)
SOURCES: Final = ("features/confirmation.py", "features/crossasset.py", "features/multiseries.py",
                  "features/featurefile.py", "factory/spec.py", "factory/primitives.py", "factory/indicators.py",
                  "factory/mt5_export.py", "factory/timezone.py", "research/resolution.py")  # fmt: skip


class StudyRefused(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def plan_sha256() -> str:
    """The identity the operator approves: the plan, the engine and the sources that decide a value."""
    package = Path(maq_api.__file__).resolve().parent
    files = {name: hashlib.sha256((package / name).read_bytes()).hexdigest() for name in SOURCES}
    files["cross_asset_study.py"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    return hashlib.sha256(runner.canonical(
        {"plan": PLAN, "engine": runner.engine_source_sha256(), "sources": files})).hexdigest()  # fmt: skip


# ------------------------------------------------------------------ days without a full session
def _nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return date(year, f // 31, f % 31 + 1)


def short_days(year: int) -> frozenset[date]:
    """The weekdays on which CME metals close early or do not open: US holidays by rule, fixed before any run."""
    last_monday_may = max(d for n in (4, 5) if (d := _nth(year, 5, 0, n)).month == 5)
    thanksgiving = _nth(year, 11, 3, 4)
    days = {_nth(year, 1, 0, 3), _nth(year, 2, 0, 3), _easter(year) - timedelta(days=2), last_monday_may,
            _nth(year, 9, 0, 1), thanksgiving, thanksgiving + timedelta(days=1), date(year, 12, 24)}  # fmt: skip
    for month, day in ((1, 1), (7, 4), (12, 25), *(((6, 19),) if year >= 2022 else ())):
        d = date(year, month, day)
        days.add(
            d + timedelta(days={5: -1, 6: 1}.get(d.weekday(), 0))
        )  # observed on the nearest weekday
        if (month, day) == (7, 4):
            days.add(
                date(year, 7, 3)
            )  # the evening before the holiday: an early close in most years
    return frozenset(d for d in days if d.weekday() < 5)


# ------------------------------------------------------------------ the rules as specifications
def _external(feature: str) -> dict[str, Any]:
    return {"kind": "external", "period": 1, "source": "close", "feature": feature}


def specification(
    hypothesis: str, *, other_side: bool = False, one_hour_later: bool = False
) -> StrategySpec:
    """The ``techi-strategy/4`` version of one hypothesis, or of its first control (``other_side``)."""
    h = PLAN["hypotheses"][hypothesis]
    if hypothesis == "B":
        size, share = h["size_std"], h["explained_share"]
        if other_side:  # the same fade, of a move of that size that is mostly explained
            read = {"move": "xau_move_z6", "share": "xau_explained_share6"}
            rise = [
                {"op": "ge", "left": "move", "right": size},
                {"op": "gt", "left": "share", "right": share},
            ]
            fall = [
                {"op": "le", "left": "move", "right": -size},
                {"op": "gt", "left": "share", "right": share},
            ]
        else:
            read = {"own": "xau_unexplained_z6", "share": "xau_explained_share6"}
            small = {
                "op": "between",
                "left": "share",
                "low": -share,
                "high": share,
                "bounds": "inclusive",
            }
            rise = [{"op": "ge", "left": "own", "right": size}, small]
            fall = [{"op": "le", "left": "own", "right": -size}, small]
        buy, sell = fall, rise  # against gold's move
    else:
        std = h["dollar_std"]
        read = {"dollar": "usd_ret_z", "done": "xau_usd_done_24"}
        gap = {"op": "ge" if other_side else "lt", "left": "done", "right": 1.0}
        buy = [
            {"op": "le", "left": "dollar", "right": -std},
            gap,
        ]  # a weaker dollar implies dearer gold
        sell = [{"op": "ge", "left": "dollar", "right": std}, gap]
    hour = int(h["decision_utc"][:2]) + int(one_hour_later)
    return load_strategy({
        "format": "techi-strategy/4", "strategy_id": f"SF-XAU-H1-LAB-{hypothesis}", "version": "0.1",
        "status": "RESEARCH", "engine": "agent_quant_mt5", "instrument": "XAUUSD", "timeframe": "H1",
        "type": "cross_asset_study", "description": h["title"],
        "indicators": {"atr14": {"kind": "atr", "period": 14}, **{k: _external(v) for k, v in read.items()}},
        "entries": [{"side": "buy", "all": buy}, {"side": "sell", "all": sell}],
        "exits": {"atr": "atr14", "stop_loss_atr": h["stop_atr14"], "at_time": {"clock": "utc", "time": h["exit_utc"]}},
        "risk": {"risk_per_trade": PLAN["account"]["risk_per_trade"], "max_positions": 1, "max_trades_per_day": 1},
        "filters": {"time_window": [{"clock": "utc", "start": f"{hour:02d}:00", "end": f"{hour + 1:02d}:00"}]},
    })  # fmt: skip


# ------------------------------------------------------------------ data
@dataclass(frozen=True)
class Period:
    """One period's H1 bars (partial hours included, never decided on) and the inputs of its decisions. ``market``:
    real prices, which only an authorized run may trade on."""

    name: str
    bars: list[engine.Bar]
    source_minutes: int
    inputs: dict[str, list[float | None]]
    old_inputs: dict[str, list[float | None]]
    market: bool = False


def costs(multiplier: float = 1.0) -> engine.Costs:
    c = PLAN["costs"]
    # the modelled spread is written on every bar by ``_executable``; no source's own spread column is ever read
    return engine.Costs(slippage=c["slippage_points"] * 0.01 * multiplier,
                        commission_per_lot=c["commission_per_lot"] * multiplier)  # fmt: skip


def _executable(bars: Sequence[engine.Bar], multiplier: float) -> list[engine.Bar]:
    """The hours as they are traded: the modelled spread, and a partial hour on the minutes it has."""
    spread = PLAN["costs"]["spread_points"] * 0.01 * multiplier
    return [engine.Bar(b.time, b.open, b.high, b.low, b.close, spread) for b in bars]


CONTRACT: Final = engine.Contract(tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01,
                                  contract_size=100.0)  # fmt: skip


def prepare(name: str, bars: Sequence[engine.Bar], series: Mapping[str, multiseries.Series],
            source_minutes: int, *, market: bool = False) -> Period:  # fmt: skip
    """The inputs of every decision of one period; nothing outside ``bars`` enters a window."""
    whole = [i for i, b in enumerate(bars) if not b.partial]
    decisions, closes = [bars[i].time + HOUR for i in whole], [bars[i].close for i in whole]
    closed = frozenset().union(*(short_days(y) for y in {t.year for t in decisions}))
    stale = HOUR * runner.FEATURE_STALENESS_BARS
    dollar = featurefile.external_columns(decisions, closes, series, max_staleness=stale)[
        "usd_ret_z"
    ]

    def spread_out(columns: Mapping[str, Sequence[float | None]]) -> dict[str, list[float | None]]:
        out: dict[str, list[float | None]] = {k: [None] * len(bars) for k in columns}
        for k, column in columns.items():
            for i, value in zip(whole, column, strict=True):
                out[k][i] = value
        return out

    now = confirmation.compute(decisions, closes, series, closed_days=closed)
    old = confirmation.compute(decisions, closes, series, closed_days=closed, lagged=True)
    return Period(name=name, bars=list(bars), source_minutes=source_minutes, market=market,
                  inputs=spread_out({**now, "usd_ret_z": dollar}),
                  old_inputs=spread_out({**old, "usd_ret_z": confirmation.lag_one_day(decisions, dollar)}))  # fmt: skip


def _file(store: Path, sha: str) -> bytes:
    found = next((p for p in (store / sha, store / sha[:12]) if p.is_file()), None)
    if found is None:
        raise StudyRefused("dataset_missing", sha[:12])
    data = found.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise StudyRefused("dataset_mismatch", sha[:12])
    return data


def load_periods(store: Path) -> list[Period]:
    """The registered datasets of ``PLAN``, verified by sha256 and read through the runner's own checks (hold-out and
    span refusal, UTC conversion, techi-aggregate rules)."""
    raw = _file(store, PLAN["dollar_silver"])
    _, series = featurefile.parse(
        raw, expected_sha256=PLAN["dollar_silver"], protected_from=jobs.PROTECTED_FROM
    )
    spec, out = specification("B"), []
    for name, shas in PLAN["periods"].items():
        bars: list[engine.Bar] = []
        minutes = 0
        for sha in shas:
            data = _file(store, sha)
            costing = _costing(data)
            third_party, provenance = runner.check_header(data, costing)
            source = runner.parse_source(data, costing, third_party, provenance, "development")
            frame = runner.derive_frame(source, costing, spec, GAP_POLICY)
            if bars and frame.bars[0].time <= bars[-1].time:
                raise StudyRefused("datasets_overlap", name)
            bars += frame.bars
            minutes = frame.source_minutes
        out.append(prepare(name, bars, series, minutes, market=True))
    return out


def _costing(data: bytes) -> runner.Costing:
    """The plan's costs as a ``techi-research-costs/2`` document, so that the runner's own data checks apply."""
    c, bucket = PLAN["costs"], {"value": PLAN["costs"]["spread_points"], "basis": "modeled"}
    doc = {
        "format": runner.COSTS_FORMAT_V2, "timezone_rule": "gmt2_gmt3_us_dst",
        "cost_profile": {"format": runner.COST_PROFILE_FORMAT, "key": "cross-asset-study", "version": 1,
                         "sha256": hashlib.sha256(runner.canonical(c)).hexdigest()},
        "spread_model": {"kind": "session_buckets", "unit": "points",
                         "buckets": dict.fromkeys(runner.SESSION_BUCKETS, bucket)},
        "execution": {"slippage_points": {"value": c["slippage_points"], "basis": "modeled"},
                      "commission_per_lot_round_turn": {"value": c["commission_per_lot"], "unit": "USD",
                                                        "basis": "modeled", "status": "provisional"},
                      "latency_ms": {"value": None, "basis": "unavailable", "simulated": False}},
        "swap": {"long_points": None, "short_points": None, "basis": "unavailable"},
        "scenario": {"id": "base", "spread_multiplier": 1, "slippage_add_points": 0, "commission_multiplier": 1},
        "contract": {k: getattr(CONTRACT, k) for k in runner.CONTRACT_KEYS},
    }  # fmt: skip
    return runner.load_costing(runner.canonical(doc), GAP_POLICY)


def readiness(periods: Sequence[Period]) -> dict[str, Any]:
    """Days whose inputs are complete, per period and hypothesis. No condition is evaluated and no price is shown."""
    out: dict[str, Any] = {}
    for p in periods:
        row: dict[str, Any] = {"first": p.bars[0].time.isoformat(), "last": p.bars[-1].time.isoformat(),
                               "hours": len(p.bars), "incomplete_hours": sum(b.partial for b in p.bars)}  # fmt: skip
        for name, feature in (("B", "xau_unexplained_z6"), ("A", "xau_usd_done_24")):
            hour = int(PLAN["hypotheses"][name]["decision_utc"][:2])
            due = [
                i
                for i, b in enumerate(p.bars)
                if (b.time + HOUR).hour == hour and b.time.weekday() < 5
            ]
            row[name] = {"decision_days": len(due),
                         "complete": sum(p.inputs[feature][i] is not None for i in due),
                         "complete_old_confirmation": sum(p.old_inputs[feature][i] is not None for i in due)}  # fmt: skip
        out[p.name] = row
    return out


# ------------------------------------------------------------------ one evaluation
def simulate(spec: StrategySpec, p: Period, inputs: Mapping[str, Sequence[float | None]],
             multiplier: float = 1.0) -> tuple[engine.Result, list[dict[str, Any]]]:  # fmt: skip
    """``engine.run`` on one period and its trades in R (net result over the initial risk)."""
    if p.market:
        _require_authorization()
    bars = _executable(p.bars, multiplier)
    needed = {
        str(i.feature): inputs[str(i.feature)]
        for i in spec.indicators.values()
        if i.feature is not None
    }
    result = engine.run(spec, bars, CONTRACT, costs(multiplier), balance=PLAN["account"]["balance"],
                        clock_rule="gmt2_gmt3_us_dst", external=needed)  # fmt: skip
    due = str(spec.model_dump(mode="json")["exits"]["at_time"]["time"])
    rows = []
    for t in result.trades:
        if t.exit_index is None or t.reason == "boundary":
            continue
        risk = abs(t.entry_price - t.stop) * CONTRACT.value_per_price * t.volume
        left = bars[t.exit_index].time
        planned = left.replace(hour=int(due[:2]), minute=int(due[3:]))
        rows.append({"entry": t.entry_time, "exit": t.exit_time, "side": t.side, "reason": t.reason,
                     "r": t.net / risk, "stop_usd": abs(t.entry_price - t.stop),
                     "late": left.date() != bars[t.entry_index].time.date() or left > planned,
                     "missing_minutes": _missing(p, t.entry_index, t.exit_index)})  # fmt: skip
    return result, rows


def _missing(p: Period, first: int, last: int) -> int:
    """The source minutes missing between the entry and the exit hour of a position."""
    span = int((p.bars[last].time - p.bars[first].time).total_seconds() // 60)
    return span - sum(
        len(b.source or ()) * p.source_minutes if b.partial else 60 for b in p.bars[first:last]
    )


def _lead(a: Sequence[Mapping[str, Any]], b: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The lead over a control with its one-sided p (Welch, normal tail); above 5 %: "mechanism not shown"."""
    x, y = _summary(a), _summary(b)
    if x.get("t") is None or y.get("t") is None:
        return {"mean_r": None, "p": None, "mechanism_shown": False}
    gap = x["mean_r"] - y["mean_r"]
    p = 1 - statistics.NormalDist().cdf(
        gap / math.sqrt(x["sd_r"] ** 2 / len(a) + y["sd_r"] ** 2 / len(b))
    )
    return {"mean_r": gap, "p": p, "mechanism_shown": p <= PLAN["pass_rules"]["alpha"]}


def _summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    r = [float(x["r"]) for x in rows]
    if len(r) < 2:
        return {"trades": len(r), "mean_r": r[0] if r else None, "t": None, "p": None}
    mean, sd = statistics.fmean(r), statistics.stdev(r)
    t = mean / (sd / math.sqrt(len(r))) if sd > 0 else None
    return {"trades": len(r), "mean_r": mean, "sd_r": sd, "t": t,
            "p": None if t is None else 1 - statistics.NormalDist().cdf(t)}  # fmt: skip


def _summer(row: Mapping[str, Any]) -> bool:
    return bool(
        datetime.fromisoformat(str(row["entry"])).astimezone(ZoneInfo("Europe/London")).dst()
    )


def _positive(s: Mapping[str, Any]) -> bool:
    return s["mean_r"] is not None and s["mean_r"] > 0


def evaluate(hypothesis: str, periods: Sequence[Period], *, first_passed: bool = False,
             seeds: int = protocol.BENCHMARK_SEEDS) -> dict[str, Any]:  # fmt: skip
    """Every number of the pass rules for one hypothesis (synthetic periods in tests, authorized ones in :func:`run`)."""
    spec, other = specification(hypothesis), specification(hypothesis, other_side=True)
    stress = PLAN["costs"]["stress_multiplier"]
    arms: dict[str, list[dict[str, Any]]] = {
        k: [] for k in ("base", "doubled_cost", "other_side", "old_confirmation")
    }
    by_period: dict[str, Any] = {}
    for p in periods:
        result, rows = simulate(spec, p, p.inputs)
        arms["base"] += rows
        arms["doubled_cost"] += simulate(spec, p, p.inputs, stress)[1]
        arms["other_side"] += simulate(other, p, p.inputs)[1]
        old, old_rows = simulate(spec, p, p.old_inputs)
        arms["old_confirmation"] += old_rows
        m = protocol.metrics(result, PLAN["account"]["balance"])
        random_nets = protocol.benchmark(_executable(p.bars, 1.0), result, CONTRACT, costs(), start=0, end=len(p.bars),
                                         seeds=seeds)  # fmt: skip
        g = protocol.GATES
        by_period[p.name] = {
            **_summary(rows), "max_drawdown": m["max_drawdown"], "reasons": m["reasons"],
            "execution": {"signals_without_an_entry_price": result.skipped.get("time_window", 0),
                          "same_in_old_confirmation": old.skipped.get("time_window", 0),
                          "late_exits": sum(x["late"] for x in rows),
                          "held_across_30_missing_minutes": sum(x["missing_minutes"] >= 30 for x in rows),
                          "median_stop_usd": statistics.median(x["stop_usd"] for x in rows) if rows else None},
            "gates": {"G1": m["expectancy"] is not None and m["expectancy"] > g["min_expectancy"],
                      "G2": m["net"] > protocol.percentile(random_nets, g["benchmark_percentile"]),
                      "G3": m["max_drawdown"] <= g["max_drawdown"], "G4": "trial ledger",
                      "G5": m["trades"] >= g["min_oos_trades"]}}  # fmt: skip
    all_ = {k: _summary(v) for k, v in arms.items()}
    sides = {s: _summary([x for x in arms["base"] if x["side"] == s]) for s in ("buy", "sell")}
    rules = PLAN["pass_rules"]
    level = rules["alpha"] if first_passed else rules["alpha"] / rules["family"]
    base = all_["base"]
    checks = {
        "mean_net_r": _positive(base) and base["p"] is not None and base["p"] <= level,
        "doubled_cost": _positive(all_["doubled_cost"]),
        "sides": all(s["mean_r"] is not None and s["mean_r"] >= 0 for s in sides.values()),
        "periods": all(_positive(x) for x in by_period.values()),
        "controls": all(base["mean_r"] is not None and all_[k]["mean_r"] is not None and base["mean_r"] > all_[k]["mean_r"]
                        for k in ("other_side", "old_confirmation")),
    }  # fmt: skip
    diagnostics: dict[str, Any] = {"lead_over_control_1": _lead(arms["base"], arms["other_side"])}
    if hypothesis == "B":
        season = {"summer": _summary([x for x in arms["base"] if _summer(x)]),
                  "winter": _summary([x for x in arms["base"] if not _summer(x)])}  # fmt: skip
        checks["season"] = _positive(season["winter"])
        late = [x for p in periods for x in simulate(
            specification("B", one_hour_later=True), p, {k: _one_hour_later(p.bars, v) for k, v in p.inputs.items()})[1]]  # fmt: skip
        diagnostics |= {"season": season, "entry_one_hour_later": _summary(late)}
    return {"hypothesis": hypothesis, "strategy_version": spec.version_id(), "level": level, "arms": all_,
            "sides": sides, "periods": by_period, "diagnostics": diagnostics, "checks": checks,
            "passed": all(checks.values()), "trades": arms["base"]}  # fmt: skip


def _one_hour_later(
    bars: Sequence[engine.Bar], column: Sequence[float | None]
) -> list[float | None]:
    """The 14:00 value read again at the 15:00 decision (only when that hour follows directly)."""
    return [
        column[i - 1] if i and bars[i].time - bars[i - 1].time == HOUR else None
        for i in range(len(column))
    ]


# ------------------------------------------------------------------ the authorized run
def _require_authorization() -> str:
    plan = plan_sha256()
    if os.environ.get(ENV) != plan:
        raise StudyRefused("not_authorized", f"{ENV} must name the approved plan {plan}")
    return plan


def run(
    hypothesis: str, store: Path, out: Path, *, first_result: Path | None = None
) -> dict[str, Any]:
    plan = _require_authorization()
    if out.exists():
        raise StudyRefused("already_run", str(out))
    first_passed = False
    if hypothesis != PLAN["order"][0]:
        if first_result is None:
            raise StudyRefused("order", f"{PLAN['order'][0]} runs first; name its result")
        first = json.loads(first_result.read_text())
        sealed = first.pop("sha256", None)
        if (sealed != hashlib.sha256(runner.canonical(first)).hexdigest() or first.get("plan_sha256") != plan
                or first.get("hypothesis") != PLAN["order"][0]):  # fmt: skip
            raise StudyRefused("order", "the first result was changed or belongs to another plan")
        first_passed = bool(first["passed"])
    periods = load_periods(store)
    body = {"format": FORMAT, "plan_sha256": plan, "readiness": readiness(periods),
            **evaluate(hypothesis, periods, first_passed=first_passed)}  # fmt: skip
    body["sha256"] = hashlib.sha256(runner.canonical(body)).hexdigest()
    with out.open("x") as fh:
        json.dump(body, fh, indent=1, sort_keys=True)
    return body


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="research_engine.cross_asset_study")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    ready = sub.add_parser("readiness")
    ready.add_argument("--store", type=Path, required=True)
    go = sub.add_parser("run")
    go.add_argument("hypothesis", choices=PLAN["order"])
    go.add_argument("--store", type=Path, required=True)
    go.add_argument("--out", type=Path, required=True)
    go.add_argument("--first-result", type=Path)
    a = parser.parse_args(argv)
    try:
        if a.command == "plan":
            body: dict[str, Any] = {"plan_sha256": plan_sha256(), "plan": PLAN}
        elif a.command == "readiness":
            body = {"plan_sha256": plan_sha256(), "readiness": readiness(load_periods(a.store))}
        else:
            body = {k: v for k, v in run(a.hypothesis, a.store, a.out, first_result=a.first_result).items()
                    if k != "trades"}  # fmt: skip
    except (StudyRefused, runner.RunError, featurefile.FeatureFileError) as error:
        print(f"REFUSED {error}", file=sys.stderr)
        return 3
    print(json.dumps(body, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
