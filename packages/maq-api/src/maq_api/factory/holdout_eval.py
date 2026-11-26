"""The hold-out evaluation engine (v03.5.1): the frozen protocol on the sealed hold-out bars.

Pure where it can be: ``evaluate_bars`` runs every planned (scenario, slippage) run of the version on
the hold-out bars with the SAME engine, costs and gates as a backtest trial (``protocol.GATES`` G1..G5,
never relaxed, never re-parameterised), and ``protocol_evaluator`` wraps it as the ``holdout.Evaluator``.

* Costs are the RECORDED ones of the version's passing trial (``gather_inputs``): its evidence rows
  (time-zone rule, broker commission and swaps, the frozen spread profile of the same server); nothing
  is measured or chosen at evaluation time.
* The indicators warm up on the hold-out bars themselves (the engine waits for them), so no bar of the
  research data is mixed in and the evaluation can only be stricter.
* G4 (deflated Sharpe) uses N = every recorded backtest run of the strategy family (``evidence
  .prior_backtest_sharpes``) + the runs of this evaluation (as E-1). The hold-out is NOT a backtest trial:
  nothing is written to ``factory_trials``, so the recorded N never changes.
* Verdict: PASS only when every gate run passes; INCONCLUSIVE (G5: fewer than 100 trades) or FAIL do
  NOT validate the version (the one-time hold-out is consumed either way).
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.factory import backtest, engine, holdout, promotion_decisions, protocol
from maq_api.factory.spec import StrategySpec, load

METHOD: Final = "techi-holdout-eval/1"
DEFAULT_BALANCE: Final = 10_000.0
DEFAULT_MARGIN_LEVERAGE: Final = 200.0  # the broker's HMR 1:200, as tools/factory/run_backtest.py


def _refuse(detail: str) -> holdout.HoldoutError:
    return holdout.HoldoutError("holdout_inputs_missing",
                                messages.ref("promotion.holdout_inputs_missing", detail=detail[:200]), 409)  # fmt: skip


@dataclass(frozen=True)
class EvalRun:
    scenario: str
    slippage: float
    gate: bool
    costs: engine.Costs


@dataclass(frozen=True)
class EvalInputs:
    runs: tuple[EvalRun, ...]
    prior_trial_sharpes: tuple[float, ...]
    balance: float = DEFAULT_BALANCE
    seeds: int = protocol.BENCHMARK_SEEDS
    basis: dict[str, Any] = field(default_factory=dict)


def plan_runs(spec: StrategySpec, *, profile_result: dict[str, Any], rule: str, commission_per_lot: float,
              swap_long_points: float, swap_short_points: float,
              margin_leverage: float | None = DEFAULT_MARGIN_LEVERAGE) -> tuple[EvalRun, ...]:  # fmt: skip
    """The trial's own plan (``backtest.plan``) with the trial's own cost model per run."""
    return tuple(
        EvalRun(r.scenario, r.slippage, r.gate,
                engine.Costs(slippage=r.slippage, commission_per_lot=commission_per_lot,
                             swap_long_points=swap_long_points, swap_short_points=swap_short_points,
                             spread_model=backtest.spread_model(spec, profile_result, r.scenario, rule),
                             timezone_rule=rule, margin_leverage=margin_leverage))
        for r in backtest.plan(spec)
    )  # fmt: skip


def min_trades() -> int:
    """G5 on the hold-out: OD-P3 (``promotion_decisions``), never below the protocol's G5."""
    return max(
        int(protocol.GATES["min_oos_trades"]), promotion_decisions.current().holdout_min_trades
    )


def _gates(m: dict[str, Any], p95: float) -> dict[str, bool]:
    g = protocol.GATES
    return {"G1_expectancy": m["expectancy"] is not None and m["expectancy"] > g["min_expectancy"],
            "G2_benchmark": m["net"] > p95, "G3_drawdown": m["max_drawdown"] <= g["max_drawdown"],
            "G4_dsr": False, "G5_trades": m["trades"] >= min_trades()}  # fmt: skip


def evaluate_bars(spec: StrategySpec, bars: Sequence[engine.Bar], contract: engine.Contract,
                  inputs: EvalInputs, derived: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """Every planned run on ALL the hold-out bars; the gates and verdict as a backtest trial's."""
    if not inputs.runs:
        raise _refuse("no planned run")
    n = len(bars)
    runs: list[dict[str, Any]] = []
    for r in inputs.runs:
        result = engine.run(spec, bars, contract, r.costs, balance=inputs.balance, start=0, end=n)
        m = protocol.metrics(result, inputs.balance)
        bench = protocol.benchmark(
            bars, result, contract, r.costs, start=0, end=n, seeds=inputs.seeds
        )
        p95 = protocol.percentile(bench, protocol.GATES["benchmark_percentile"])
        runs.append({"scenario": r.scenario, "slippage": r.slippage, "gate": r.gate, "hold_out": m,
                     "benchmark": {"seeds": inputs.seeds, "p95": round(p95, 6),
                                   "median": round(statistics.median(bench), 6)},
                     "gates": _gates(m, p95), "digest": result.digest()})  # fmt: skip
    # E-1: every run deflated with the same N = the recorded family runs + every run of this evaluation
    sharpes = [*inputs.prior_trial_sharpes, *(x["hold_out"]["daily_sharpe"] for x in runs)]
    for x in runs:
        h = x["hold_out"]
        dsr = protocol.deflated(h["daily_sharpe"], sharpes, h["days"], h["skew"], h["kurtosis"])
        x["dsr"] = round(dsr, 6)
        x["gates"]["G4_dsr"] = dsr >= protocol.GATES["min_dsr"]
        x["verdict"] = protocol._verdict(x["gates"])
    gated = [x for x in runs if x["gate"]]
    verdict = ("INCONCLUSIVE" if any(x["verdict"] == "INCONCLUSIVE" for x in gated)
               else "PASS" if gated and all(x["verdict"] == "PASS" for x in gated) else "FAIL")  # fmt: skip
    body = {"method": METHOD, "bars": n, "first_utc": bars[0].time.isoformat() if bars else None,
            "last_utc": bars[-1].time.isoformat() if bars else None, "gates": dict(protocol.GATES),
            "dsr_n": len(sharpes), "recorded_n": len(inputs.prior_trial_sharpes), "runs": runs,
            "verdict": verdict, "basis": inputs.basis, "holdout_min_trades": min_trades(),
            "decisions": promotion_decisions.current().record(), "timeframe": spec.timeframe,
            "derived": derived,
            "note": "the hold-out is not a backtest trial: no factory_trials row, the recorded N is unchanged"}  # fmt: skip
    body["sha256"] = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    return body


def protocol_evaluator(
    inputs: EvalInputs, contract: engine.Contract | None = None
) -> holdout.Evaluator:
    """The ``holdout.Evaluator`` of the frozen protocol. The contract comes from the sealed export's header
    (``SealedHoldoutSource.contract``, read with the bars) unless one is given."""

    def evaluate(
        spec_data: dict[str, Any], source: holdout.HoldoutSource
    ) -> holdout.HoldoutOutcome:
        spec = load(spec_data)
        bars = list(source.bars())
        used = contract if contract is not None else getattr(source, "contract", None)
        if used is None:
            raise _refuse("no symbol specification for the hold-out bars")
        out = evaluate_bars(spec, bars, used, inputs, getattr(source, "derived", None))
        return holdout.HoldoutOutcome(out["verdict"] == "PASS", out)

    return evaluate


def gather_inputs(session: Session, version_id: str, *, balance: float = DEFAULT_BALANCE,
                  margin_leverage: float = DEFAULT_MARGIN_LEVERAGE,
                  seeds: int = protocol.BENCHMARK_SEEDS) -> tuple[EvalInputs, str]:  # fmt: skip
    """(inputs, time-zone rule) from the RECORDED evidence of the version's passing trial (read only;
    never a hold-out bar). Refuses when anything is missing or of another server."""
    from maq_api.db.models import FactoryStrategyVersion, FactoryTrial
    from maq_api.factory import evidence, lifecycle

    st = lifecycle.version_state(session, version_id)
    trial = (
        session.get(FactoryTrial, st.derived.passing_trial) if st.derived.passing_trial else None
    )
    version = session.get(FactoryStrategyVersion, version_id)
    if trial is None or version is None:
        raise _refuse("the version has no passing trial")
    result = trial.result or {}
    server = evidence.trial_server(session, trial) or result.get("server")
    used = (result.get("inputs") or {}).get("evidence_trials") or {}
    rows: dict[str, FactoryTrial] = {}
    for name in ("timezone", "costs", "spread_profile"):
        row = session.get(FactoryTrial, used.get(name)) if isinstance(used.get(name), int) else None
        kind, verdicts = evidence.TRIAL_EVIDENCE[name]
        if (
            row is None
            or row.strategy_version_id != version_id
            or row.kind != kind
            or row.verdict not in verdicts
        ):
            raise _refuse(f"evidence {name} of the passing trial #{trial.id} is not recorded")
        if evidence.trial_server(session, row) != server:
            raise _refuse(f"evidence {name} is of another server than the passing trial")
        rows[name] = row
    try:
        rule = str(rows["timezone"].settings["rule"])
        costs = rows["costs"]
        commission = float(costs.settings["commission_per_lot_round_trip"])
        swap = (costs.result or {})["swap"]
        profile: dict[str, Any] = rows["spread_profile"].result or {}
        if profile.get("profile_sha256") != result.get("profile_sha256"):
            raise KeyError("the spread profile is not the trial's")
        spec = load(version.spec)
        runs = plan_runs(spec, profile_result=profile, rule=rule, commission_per_lot=commission,
                         swap_long_points=float(swap["swap_long"]), swap_short_points=float(swap["swap_short"]),
                         margin_leverage=margin_leverage)  # fmt: skip
    except (KeyError, TypeError, ValueError, backtest.BacktestError) as error:
        raise _refuse(f"recorded costs unreadable: {error}") from None
    prior = tuple(evidence.prior_backtest_sharpes(session, version.strategy_id))
    basis = {"passing_trial": trial.id, "passing_trial_hash": trial.row_hash, "server": server, "rule": rule,
             "evidence_rows": {k: {"row": v.id, "row_hash": v.row_hash} for k, v in rows.items()},
             "profile_sha256": profile.get("profile_sha256"), "commission_per_lot_round_trip": commission,
             "balance": balance, "margin_leverage": margin_leverage, "seeds": seeds}  # fmt: skip
    return EvalInputs(runs, prior, balance, seeds, basis), rule
