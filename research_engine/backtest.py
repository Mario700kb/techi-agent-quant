"""Strategy Factory SF-2D (local, synthetic tests only): from recorded evidence to a backtest trial.

Pure functions; nothing here reads a database, writes a record or runs on its own:

* ``load_bars``: an MT5 export (server clock) -> ``engine.Bar`` in UTC by the server's recorded
  D-SF-9 rule, per bar (never the offset measured at the export); the bar spread column is kept as
  the observed bar MINIMUM (filters only).
* ``contract_from``: the symbol specification of the export header.
* ``spread_model``: a recorded ``evidence_spread_profile`` result + one scenario of the version.
* ``plan``: every (scenario, slippage) run the protocol needs, the gate runs marked.
* ``require_ready``: refuses unless the version's evidence status for the server is ready (every
  convention resolved, C-19 included, and every requirement met by evidence of THAT server).
* ``run_trial``: the protocol (IS/OOS, benchmark, deflated Sharpe, gates) for every planned run on
  the bars before the hold-out, with the hashes that make it reproducible (dataset, profile, spec,
  code commit). The hold-out bars never reach it.

A real run needs the operator's approval and a separate host command (not part of this module).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.factory.spec import StrategySpec
from research_engine import engine, protocol


class BacktestError(ValueError):
    pass


def load_bars(export: mt5_export.Export, rule: str) -> list[engine.Bar]:
    """UTC bars by the recorded rule; the spread column (points) as price units (observed min)."""
    point = float(export.meta["point"])
    out: list[engine.Bar] = []
    for i, t in enumerate(export.time):
        utc = tz.to_utc(rule, t)
        if out and utc <= out[-1].time:
            raise BacktestError(f"bar {i} ({t}) is not after the previous bar in UTC under {rule}")
        out.append(engine.Bar(utc, export.open[i], export.high[i], export.low[i], export.close[i],
                              export.spread_points[i] * point))  # fmt: skip
    return out


DERIVED_TIMEFRAMES = (
    "M15",
    "H1",
)  # timeframes.TARGET_MINUTES: derived from M5 by techi-aggregate/1


@dataclass(frozen=True)
class TrialBars:
    """The bars a trial evaluates, all strictly before the hold-out, and the M5 protocol split.

    ``bars`` = the template timeframe's bars before the hold-out (M5: the export's own bars; M15/H1: derived
    from them); ``is_end`` = the first out-of-sample index in ``bars`` (None on M5: ``protocol.evaluate``
    keeps its own ``len * 2 // 3``, byte for byte as before); ``derived`` = the provenance recorded with a
    derived trial (None on M5); ``m5_bars`` / ``split`` = the export's bars and its M5 protocol split."""

    bars: list[engine.Bar]
    is_end: int | None
    derived: dict[str, Any] | None
    m5_bars: list[engine.Bar]
    split: protocol.Split


def trial_bars(spec: StrategySpec, export: mt5_export.Export, rule: str) -> TrialBars:
    """v03.4.7 (SF-MTF): the bars of ``spec.timeframe`` for a trial on an M5 export.

    * M5 template: the export's bars ``[0, oos_end)`` (unchanged).
    * M15/H1 template: the M5 protocol split FIRST (by M5 bar index, never re-split on derived bars), then
      ``timeframes.aggregate`` of the M5 bars ``[0, oos_end)`` with the out-of-sample start (the time of
      M5 bar ``is_end``) as a boundary: a bucket that straddles ``is_end`` or ``oos_end`` is dropped, a
      bucket that opens exactly at the out-of-sample start belongs to it. The random benchmark runs on the
      same derived out-of-sample bars. Derived bars are NOT broker-verified (``broker_verified: false``).
    * Anything else (another timeframe, a non-M5 export) is refused."""
    from maq_api.factory import timeframes

    if export.timeframe_minutes != timeframes.SOURCE_MINUTES:
        raise BacktestError(f"the export must be an M5 export, not {export.meta.get('timeframe')}")
    m5 = load_bars(export, rule)
    sp = protocol.split(len(m5))
    if spec.timeframe == "M5":
        return TrialBars(m5[: sp.oos_end], None, None, m5, sp)
    if spec.timeframe not in DERIVED_TIMEFRAMES:
        raise BacktestError(
            f"no backtest path for {spec.timeframe} (M5, or M15/H1 derived from M5)"
        )
    oos_from = m5[sp.is_end].time
    agg = timeframes.aggregate_export(
        export, rule, spec.timeframe, end=sp.oos_end, boundaries_utc=[oos_from]
    )
    point = float(export.meta["point"])
    bars = [
        engine.Bar(b.time, b.open, b.high, b.low, b.close, b.spread_points * point)
        for b in agg.bars
    ]
    is_end = sum(1 for b in bars if b.time < oos_from)
    if is_end == 0 or is_end == len(bars):
        raise BacktestError(
            f"no complete {spec.timeframe} bars on one side of the out-of-sample start"
        )
    prov = agg.provenance
    derived = {"timeframe": spec.timeframe, "source_timeframe": timeframes.SOURCE_TIMEFRAME,
               "method": prov["method"], "label": prov["label"], "broker_verified": False,
               "bars_sha256": prov["bars_sha256"], "bars": len(bars), "is_bars": is_end,
               "oos_bars": len(bars) - is_end, "m5_end_index": sp.oos_end, "boundaries_utc": prov["boundaries_utc"],
               "dropped_gap": prov["dropped_gap"], "dropped_boundary": prov["dropped_boundary"],
               "first_bar_utc": prov["first_bucket_utc"], "last_bar_utc": prov["last_bucket_utc"],
               "is_last_bar_utc": bars[is_end - 1].time.isoformat(), "oos_first_bar_utc": bars[is_end].time.isoformat(),
               "spread_column": "spread_points (bucket minimum of the M5 minimums; filters only, never a cost)"}  # fmt: skip
    return TrialBars(bars, is_end, derived, m5, sp)


def contract_from(export: mt5_export.Export) -> engine.Contract:
    m = export.meta
    try:
        return engine.Contract(tick_size=float(m["tick_size"]), tick_value=float(m["tick_value"]),
                               volume_min=float(m["volume_min"]), volume_step=float(m["volume_step"]),
                               point=float(m["point"]), contract_size=float(m["contract_size"]))  # fmt: skip
    except (KeyError, ValueError) as error:
        raise BacktestError(f"the export header lacks the symbol specification: {error}") from None


def spread_model(
    spec: StrategySpec, profile_result: dict[str, Any], scenario: str, rule: str
) -> engine.SpreadModel:
    es = spec.costs.execution_spread
    if es is None:
        raise BacktestError("the version has no costs.execution_spread")
    chosen = next((s for s in es.scenarios if s.name == scenario), None)
    if chosen is None:
        raise BacktestError(f"unknown scenario {scenario!r}")
    return engine.SpreadModel.from_profile(
        profile_result["profile"], profile_result["profile_sha256"], chosen, rule
    )


@dataclass(frozen=True)
class Run:
    scenario: str
    slippage: float
    gate: bool  # judged by the gates (a gate scenario and a non-zero slippage)


def plan(spec: StrategySpec) -> list[Run]:
    es = spec.costs.execution_spread
    if es is None or not es.gate_scenarios:
        raise BacktestError("the gate scenarios are not decided (C-19)")
    slips = spec.costs.slippage_scenarios or [0.0]
    skip_zero = bool(spec.costs.performance_scenarios_exclude_zero_slippage)
    return [Run(s.name, x, s.name in es.gate_scenarios and not (skip_zero and x == 0))
            for s in es.scenarios for x in slips]  # fmt: skip


def require_ready(status: dict[str, Any], server: str) -> None:
    """``status``: ``evidence.status(session, version_id, server)``."""
    if status.get("server") != server:
        raise BacktestError(f"the status is not the one of server {server!r}")
    if not status.get("backtest_ready"):
        raise BacktestError(
            f"not ready for a backtest on {server}: " + "; ".join(status.get("open", []))
        )


def readiness(spec: StrategySpec, export: mt5_export.Export, *, server: str, status: dict[str, Any],
              rule: str, profile_server: str) -> dict[str, Any]:  # fmt: skip
    """Every guard of ``run_trial`` and the configuration it would run, WITHOUT evaluating anything."""
    require_ready(status, server)
    if (export.meta.get("server") or "") != server:
        raise BacktestError(
            f"the export is of server {export.meta.get('server')!r}, not {server!r}"
        )
    if profile_server != server:
        raise BacktestError(f"the spread profile is of server {profile_server!r}, not {server!r}")
    tb = trial_bars(spec, export, rule)
    bars, sp = tb.m5_bars, tb.split
    runs = plan(spec)
    seg = [(0, sp.is_end), (sp.is_end, sp.oos_end), (sp.oos_end, sp.n)]
    names = ("in_sample", "out_of_sample", "hold_out")
    out = {"status": "READY", "server": server, "bars": sp.n, "rule": rule,
           "segments_utc": {n: {"from": bars[a].time.isoformat(), "to": bars[b - 1].time.isoformat(), "bars": b - a}
                            for n, (a, b) in zip(names, seg, strict=True)},
           "runs": [{"scenario": r.scenario, "slippage": r.slippage, "gate": r.gate} for r in runs],
           "gate_runs": sum(r.gate for r in runs)}  # fmt: skip
    if (
        tb.derived is not None
    ):  # v03.4.7: the M5 segments above stay the protocol; these are evaluated
        out["derived"] = tb.derived
    return out


def _sha(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def run_trial(spec: StrategySpec, version_id: str, export: mt5_export.Export, *, server: str,
              status: dict[str, Any], rule: str, profile_result: dict[str, Any], profile_server: str,
              commission_per_lot: float, swap_long_points: float, swap_short_points: float,
              code_commit: str, balance: float = 10_000.0, margin_leverage: float | None = 200.0,
              prior_trial_sharpes: Sequence[float] = (),
              seeds: int = protocol.BENCHMARK_SEEDS) -> dict[str, Any]:  # fmt: skip
    """Every planned run on the bars BEFORE the hold-out; one trial record (not written here).
    Refuses unless the evidence status of ``server`` is ready, and unless the export and the
    spread profile are of that same server (never another broker's data)."""
    require_ready(status, server)
    if (export.meta.get("server") or "") != server:
        raise BacktestError(
            f"the export is of server {export.meta.get('server')!r}, not {server!r}"
        )
    if profile_server != server:
        raise BacktestError(f"the spread profile is of server {profile_server!r}, not {server!r}")
    tb = trial_bars(spec, export, rule)
    bars, sp = tb.m5_bars, tb.split
    contract = contract_from(export)
    before_holdout = (
        tb.bars
    )  # the hold-out bars never reach the evaluation (derived: neither do they)
    runs: list[dict[str, Any]] = []
    sharpes = list(prior_trial_sharpes)
    for r in plan(spec):
        costs = engine.Costs(slippage=r.slippage, commission_per_lot=commission_per_lot,
                             swap_long_points=swap_long_points, swap_short_points=swap_short_points,
                             spread_model=spread_model(spec, profile_result, r.scenario, rule),
                             timezone_rule=rule, margin_leverage=margin_leverage)  # fmt: skip
        ev = protocol.evaluate(spec, before_holdout, contract, costs, balance=balance,
                               prior_trial_sharpes=sharpes, seeds=seeds,
                               **({} if tb.is_end is None else {"is_end": tb.is_end}))  # fmt: skip
        sharpes.append(ev["out_of_sample"]["daily_sharpe"])
        runs.append({"scenario": r.scenario, "slippage": r.slippage, "gate": r.gate, **ev})
    # E-1: N = every recorded trial run, all runs of THIS trial included (not N = k for run k)
    runs = [protocol.with_trial_dsr(x, sharpes) for x in runs]
    gated = [x for x in runs if x["gate"]]
    verdict = ("INCONCLUSIVE" if any(x["verdict"] == "INCONCLUSIVE" for x in gated)
               else "PASS" if gated and all(x["verdict"] == "PASS" for x in gated) else "FAIL")  # fmt: skip
    out: dict[str, Any] = {"version_id": version_id, "server": server, "dataset": export.sha256, "profile_sha256": profile_result["profile_sha256"],
            "spec_sha256": _sha(spec.model_dump(mode="json", exclude_none=True)), "code_commit": code_commit,
            "rule": rule, "split": {"bars": sp.n, "is_end": sp.is_end, "oos_end": sp.oos_end,
                                    "first_utc": bars[0].time.isoformat(), "holdout_from_utc": bars[sp.oos_end].time.isoformat()},
            "runs": runs, "verdict": verdict, "trials_counted": len(sharpes),
            "label": engine.EXECUTION_LABEL, "holdout": "not evaluated (needs a separate approval)"}  # fmt: skip
    if tb.derived is not None:  # v03.4.7: an M5 trial keeps exactly its earlier keys
        out["timeframe"] = spec.timeframe
        out["derived"] = tb.derived
    return out
