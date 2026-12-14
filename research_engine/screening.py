"""SF2-04: batch screening in the research-engine sandbox (one ``screen`` job in, one result out).

Usage inside the ``research-engine`` image (read-only inputs, one writable output directory)::

    python -m research_engine.runner --kind screen --job /in/job.json --batch /in/batch.json \
        --dataset /in/dataset.csv --costs-base /in/costs-base.json --costs-stress /in/costs-stress.json \
        --out /out/result.json

A screening job (``maq_api.research.jobs.ScreenJob``) runs every strategy spec of one ``techi-screen-batch/1`` file
through the SAME engine and the SAME data preparation as a backtest (``runner.prepare_run`` in parts): the dataset is
hash-checked, its provenance, clock, hold-out, contract and whole-dataset span are checked and its bars parsed ONCE per
batch; each strategy timeframe is derived (aggregated) and placed (warm-up before the window start, nothing after the
window end, the read-range span check) ONCE per batch; the two cost scenarios (``base``, ``combined_stress``) are loaded
once and both must be costs/2 scenarios of the same profile, contract and clock. Every input is bound to the job by its
sha256 (batch, dataset, both cost files), else the whole job is refused.

Screening data are generator-facing: the range read (first source bar .. window end) must be generator-visible D data
(``spans.classify`` ``generator_visible_window``: a released D span only; never C, V, H, U or a reserved span), checked
once per batch on top of the backtest's development rule. The window itself is a ``jobs.Window`` (hold-out refused).

Per spec (``factory.spec.load``; identity ``StrategySpec.version_id()``): both scenarios on the prepared bars, metrics M
from the engine's trades (see ``metrics``). No random benchmark (that stays with the finalists' full jobs). A spec that
fails to load, is not supported or fails to run is ``status: error`` and the batch continues. Bounded: at most
``limits.max_specs`` specs (``stopped: "spec_limit"``) and ``limits.max_seconds`` of wall time, checked before each spec
(``stopped: "time_budget"``); either way the results so far are returned with ``complete: false``.

The result ``techi-screen-result/1`` is NEVER qualification evidence: the worker stores it on the job only (no evidence
bundle, no import, no gate verdict). Purpose ``selection`` is the same computation (the caller restricts its use).
"""

from __future__ import annotations

import hashlib
import json
import statistics
import time
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any, Final

from maq_api.factory.spec import StrategySpec
from maq_api.factory.spec import load as load_strategy
from maq_api.research import jobs
from maq_markets import sessions as session_calendar
from research_engine import engine, protocol, runner
from research_engine.runner import RunError

BATCH_FORMAT: Final = "techi-screen-batch/1"
RESULT_FORMAT: Final = "techi-screen-result/1"
SCENARIOS: Final = ("base", "combined_stress")
#: the runner's span purpose for every screening read (development data only; validation is never screened)
SPAN_PURPOSE: Final = "development"
TOP_TRADES: Final = 5
ERROR_DETAIL: Final = 300
#: SF2.1.1 (F3): the behavioural fingerprint of one scenario run (Strategy Factory 2.1 jobs only)
FINGERPRINT_FORMAT: Final = "techi-sf21-behaviour/1"
FINGERPRINT_DECIMALS: Final = 6


def parse_batch(raw: bytes) -> list[Any]:
    """``techi-screen-batch/1``: exactly ``format`` and ``specs`` (a list of at most ``jobs.SCREEN_MAX_SPECS`` spec
    objects), stored as its canonical JSON (the file sha256 is the batch identity)."""
    try:
        doc = json.loads(raw)
    except ValueError as error:
        raise RunError("invalid_batch", "not JSON") from error
    if (
        not isinstance(doc, dict)
        or set(doc) != {"format", "specs"}
        or doc["format"] != BATCH_FORMAT
        or not isinstance(doc["specs"], list)
    ):
        raise RunError("invalid_batch", f"exactly format {BATCH_FORMAT} and a specs list")
    if len(doc["specs"]) > jobs.SCREEN_MAX_SPECS:
        raise RunError("invalid_batch", f"at most {jobs.SCREEN_MAX_SPECS} specs")
    if runner.canonical(doc) != raw:
        raise RunError(
            "invalid_batch", f"a {BATCH_FORMAT} file is its canonical JSON (sorted, compact)"
        )
    return list(doc["specs"])


def _scenario_costs(
    job: jobs.ScreenJob, costs_raw: Mapping[str, bytes]
) -> dict[str, runner.Costing]:
    if set(costs_raw) != set(SCENARIOS):
        raise RunError("invalid_costs", f"exactly the cost scenarios {list(SCENARIOS)}")
    for name in SCENARIOS:
        if runner.sha256(costs_raw[name]) != getattr(job.costs, name):
            raise RunError(
                "cost_model_mismatch", f"the {name} cost file does not hash to the job's"
            )
    loaded = {name: runner.load_costing(costs_raw[name], job.gap_policy) for name in SCENARIOS}
    docs = {}
    for name, costing in loaded.items():
        if costing.v2 is None:
            raise RunError(
                "costs_v2_required", f"screening needs {runner.COSTS_FORMAT_V2} scenarios"
            )
        if costing.v2.doc["scenario"]["id"] != name:
            raise RunError("cost_scenario_mismatch", f"the {name} file holds another scenario")
        docs[name] = costing.v2.doc
    base, stress = docs["base"], docs["combined_stress"]
    if any(base[k] != stress[k] for k in ("cost_profile", "contract", "timezone_rule")):
        raise RunError(
            "cost_scenario_mismatch", "both scenarios come from one profile, contract and clock"
        )
    return loaded


def _iso_date(stamp: str) -> tuple[str, str]:
    when = runner._when(stamp)
    return when.date().isoformat(), f"{when.year}Q{(when.month - 1) // 3 + 1}"


def _r6(value: float) -> float:
    return round(value, 6)


def metrics(result: engine.Result, contract: engine.Contract) -> dict[str, Any]:
    """M of one engine run, from its trades (in the engine's order).

    ``net`` / ``gross`` as the runner rounds ``net`` (2 decimals); ``profit_factor`` = gross profit / gross loss of the
    trade nets (null without a loss); ``max_drawdown`` on the closed-trade equity; ``expectancy_r`` = mean of net /
    planned risk, planned risk = |entry - stop| x volume x the contract's money per price unit (the engine records no R;
    the diagnostics' basis); ``quarters`` / ``daily`` = net by the exit's UTC quarter / date; ``top5_share`` = the share
    of the net from the 5 best trades (null if net <= 0); ``sessions`` = net by the exit's xau-session-17ny/1 session."""
    trades = result.trades
    nets = [t.net for t in trades]
    total = sum(nets)
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n < 0]
    equity = peak = drawdown = 0.0
    for n in nets:
        equity += n
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    per_price = contract.value_per_price
    rs = []
    for t in trades:
        risk = abs(t.entry_price - t.stop) * t.volume * per_price
        if risk > 0:
            rs.append(t.net / risk)
    quarters: dict[str, float] = {}
    daily: dict[str, float] = {}
    by_session: dict[str, float] = {}
    for t in trades:
        stamp = t.exit_time or t.entry_time
        day, quarter = _iso_date(stamp)
        quarters[quarter] = quarters.get(quarter, 0.0) + t.net
        daily[day] = daily.get(day, 0.0) + t.net
        session = session_calendar.session_date(runner._when(stamp)).isoformat()
        by_session[session] = by_session.get(session, 0.0) + t.net

    def side(name: str) -> dict[str, Any]:
        chosen = [t.net for t in trades if t.side == name]
        return {"trades": len(chosen), "net": round(sum(chosen), 2)}

    return {
        "trades": len(trades),
        "net": round(total, 2),
        "gross": round(sum(t.gross for t in trades), 2),
        "profit_factor": _r6(sum(wins) / -sum(losses)) if losses else None,
        "max_drawdown": _r6(drawdown),
        "expectancy_r": _r6(statistics.fmean(rs)) if rs else None,
        "win_rate": _r6(len(wins) / len(nets)) if nets else None,
        "long": side("buy"),
        "short": side("sell"),
        "quarters": {k: _r6(v) for k, v in sorted(quarters.items())},
        "top5_share": _r6(sum(sorted(nets, reverse=True)[:TOP_TRADES]) / total)
        if total > 0
        else None,
        "daily": {k: _r6(v) for k, v in sorted(daily.items())},
        # AD-02 (techi-trial-accounting/3): the net by the exit's xau-session-17ny/1 session, the key of the canonical
        # evolution series (every session of the screened window, no exit = 0); ``daily`` stays as before
        "sessions": {k: _r6(v) for k, v in sorted(by_session.items())},
    }


def marked_drawdown(result: engine.Result) -> float:
    """SF2.2 (audit F10): the peak-to-trough drawdown of the engine's MARKED equity (open positions valued at every bar
    close), in account currency. ``max_drawdown`` stays the closed-trade drawdown that G3 reads; a large open loss that
    recovers before the exit shows here only. A diagnostic, never a gate."""
    peak = drawdown = 0.0
    first = True
    for _when, equity in result.equity:
        if first:
            peak, first = equity, False
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return _r6(drawdown)


def behaviour_fingerprint(result: engine.Result, scenario: str) -> str | None:
    """SF2.1.1 (F3): the sha256 of what a run actually DID, trade by trade in the engine's order: side, entry and exit
    bar time, entry and exit price, volume, stop, target, exit reason and net, plus the scenario name (prices and
    money rounded to ``FINGERPRINT_DECIMALS``). Two specs share it only when every trade is identical, never because
    aggregates (count, net, side split) happen to agree. None for a run without a trade (no behaviour to compare)."""
    if not result.trades:
        return None

    def num(value: float | None) -> float | None:
        return None if value is None else round(float(value), FINGERPRINT_DECIMALS)

    rows = [[t.side, t.entry_time, t.exit_time, num(t.entry_price), num(t.exit_price), num(t.volume), num(t.stop),
             num(t.target), t.reason, num(t.net)] for t in result.trades]  # fmt: skip
    raw = json.dumps({"format": FINGERPRINT_FORMAT, "scenario": scenario, "trades": rows},
                     separators=(",", ":"), ensure_ascii=True)  # fmt: skip
    return hashlib.sha256(raw.encode()).hexdigest()


def screen_edge(job: jobs.ScreenJob, p: runner.Prepared, costing: Mapping[str, runner.Costing],
                runs: Mapping[str, engine.Result], scenarios: Mapping[str, Mapping[str, Any]],
                telemetry: dict[str, Any], *, clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:  # fmt: skip
    """Strategy Factory 2.1 progressive screening of one spec (``edge.EDGE_FORMAT``; never a gate, never evidence).

    Level 1: the trade floor in both scenarios (search jobs). Level 2: the screening seed bank. Level 3: the
    confirmation bank, for a worst-scenario level-2 ``edge_z`` >= ``l3_threshold``; a ``selection`` job (the frozen
    finalists' one recorded look) goes straight to the confirmation bank. The recorded ``scenarios`` / ``worst_edge_z``
    / ``period_edge_z`` are those of the HIGHEST level run (level 3 replaces level 2, never pooled)."""
    from research_engine import edge

    fit = job.fitness
    assert fit is not None
    settings = fit.model_dump()
    started = clock()
    out: dict[str, Any] = {"format": edge.EDGE_FORMAT, "financing": protocol.FINANCING, "bank": fit.bank}
    trades = {name: int(scenarios[name]["trades"]) for name in SCENARIOS}
    if job.purpose == "search" and min(trades.values()) < fit.min_trades:
        telemetry["level1_only"] += 1
        out.update({"level": 1, "status": "insufficient_trades", "min_trades": fit.min_trades})
        return out
    if min(trades.values()) == 0:
        telemetry["level1_only"] += 1
        out.update({"level": 1, "status": "no_trades"})
        return out

    def run_level(level: str) -> dict[str, Any]:
        blocks = {name: edge.evaluate(p.used, runs[name], p.contract, costing[name].costs, start=p.start,
                                      settings=settings, level=level, quarter_min_trades=fit.quarter_min_trades)
                  for name in SCENARIOS}  # fmt: skip
        telemetry["benchmark_simulations"] += sum(int(b.get("seeds", 0)) for b in blocks.values())
        return blocks

    levels: dict[str, Any] = {}
    final = "l3" if job.purpose == "selection" and fit.l3_seeds > 0 else "l2"
    if final == "l2":
        levels["l2"] = run_level("l2")
        telemetry["level2"] += 1
        worst = edge.worst_edge(levels["l2"])
        if fit.l3_seeds > 0 and worst is not None and worst >= fit.l3_threshold:
            final = "l3"
    if final == "l3":
        levels["l3"] = run_level("l3")
        telemetry["level3"] += 1
    chosen = levels[final]
    worst = edge.worst_edge(chosen)
    out.update({"level": 3 if final == "l3" else 2, "status": "ok" if worst is not None else "degenerate",
                "scenarios": chosen, "worst_edge_z": worst, "period_edge_z": edge.period_edge(chosen),
                **({"l2_worst_edge_z": edge.worst_edge(levels["l2"])} if "l2" in levels and final == "l3" else {})})  # fmt: skip
    telemetry["benchmark_seconds"] += clock() - started
    return out


def _error(spec_sha256: str, code: str, detail: str) -> dict[str, Any]:
    message = f"{code}: {detail}" if detail else code
    return {"spec_sha256": spec_sha256, "status": "error", "error": message[:ERROR_DETAIL],
            "scenarios": None}  # fmt: skip


def run_screen(job_raw: Any, batch_raw: bytes, dataset_raw: bytes, costs_raw: Mapping[str, bytes], *,
               clock: Callable[[], float] = time.monotonic,
               features_raw: bytes | None = None) -> dict[str, Any]:  # fmt: skip
    """The ``techi-screen-result/1`` document of one screening job (module docstring); ``RunError`` refuses the whole
    job (inputs not bound to it, invalid batch or costs, a dataset the backtest rules refuse, data not visible)."""
    started = clock()
    job = jobs.parse_spec(job_raw)  # the window ends at or before the hold-out boundary
    if not isinstance(job, jobs.ScreenJob):
        raise RunError("wrong_kind", job.kind)
    if runner.sha256(batch_raw) != job.batch:
        raise RunError("batch_mismatch", "the batch file does not hash to the job's batch")
    if runner.sha256(dataset_raw) != job.dataset:
        raise RunError("dataset_mismatch", "the dataset file does not hash to the job's dataset")
    costing = _scenario_costs(job, costs_raw)
    if job.purpose == "factor_study":  # AD-05: FS-1 market factor discovery (same inputs, never evidence)
        return run_factor_study(job, batch_raw, dataset_raw, costing, started=started, clock=clock)
    specs = parse_batch(batch_raw)
    base = costing["base"]
    # the dataset once: provenance before any row, clock, hold-out, contract, whole-dataset span
    third_party, provenance = runner.check_header(dataset_raw, base)
    source = runner.parse_source(dataset_raw, base, third_party, provenance, SPAN_PURPOSE)
    # generator-facing data only: the whole range any timeframe reads (first bar .. window end)
    read = runner._span(source.bars[0].time, job.window.end, SPAN_PURPOSE, "read range")
    if not read["generator_visible_window"]:
        raise RunError(
            "screen_span_refused", f"screening reads released D data only, not {read['spans']}"
        )
    prepared: dict[str, runner.Prepared | RunError] = {}
    features = runner.load_features(job, features_raw)  # Market Intelligence: verified once per job
    external_cache: dict[Any, Any] = {}

    def prepare(strategy: StrategySpec) -> runner.Prepared:
        found = prepared.get(strategy.timeframe)
        if (
            found is None
        ):  # each timeframe derived and placed once per batch (a refusal is remembered too)
            try:
                frame = runner.derive_frame(source, base, strategy, job.gap_policy)
                found = runner.place(source, frame, base, job.window, SPAN_PURPOSE)
            except RunError as error:
                found = error
            prepared[strategy.timeframe] = found
        if isinstance(found, RunError):
            raise found
        return found

    def screen(raw: Any) -> dict[str, Any]:
        identity = runner.sha256(runner.canonical(raw))
        try:
            if not isinstance(raw, dict):
                raise RunError("invalid_strategy", "a strategy spec is a JSON object")
            try:
                strategy = load_strategy(raw)
            except ValueError as error:
                raise RunError("invalid_strategy", str(error)[:200]) from error
            identity = strategy.version_id()
            runner.check_engine_support(strategy)
            runner.check_strategy_source(strategy, third_party, provenance)
            p = prepare(strategy)
            scenarios = {}
            runs = {}
            for name in SCENARIOS:
                result = runner.execute_run(strategy, p, costing[name], job.gap_policy, benchmark_context=False,
                                            external=runner.external_for(strategy, p, features, external_cache))  # fmt: skip
                runner.check_inside_window(result, job.window)
                scenarios[name] = metrics(result, p.contract)
                runs[name] = result
            edge_block = None
            if job.fitness is not None:
                edge_block = screen_edge(job, p, costing, runs, scenarios, telemetry)
                for name in SCENARIOS:  # SF2.1.1 (F3): behavioural deduplication input (never a gate)
                    scenarios[name]["fingerprint"] = behaviour_fingerprint(runs[name], name)
                    # SF2.2 (audit F10): the marked-to-market drawdown beside the closed-trade one (never a gate)
                    scenarios[name]["max_drawdown_marked"] = marked_drawdown(runs[name])
        except RunError as error:
            return _error(identity, error.code, str(error).removeprefix(f"{error.code}: "))
        except MemoryError:
            raise
        except Exception as error:  # one spec's engine failure never aborts the batch
            return _error(identity, "engine_error", f"{type(error).__name__}: {error}")
        out = {"spec_sha256": identity, "status": "ok", "error": None, "scenarios": scenarios}
        if edge_block is not None:
            out["edge"] = edge_block
        return out

    telemetry = {"level1_only": 0, "level2": 0, "level3": 0, "benchmark_simulations": 0,
                 "benchmark_seconds": 0.0}  # fmt: skip
    results: list[dict[str, Any]] = []
    stopped: str | None = None
    for index, raw in enumerate(specs):
        if index >= job.limits.max_specs:
            stopped = "spec_limit"
            break
        if clock() - started >= job.limits.max_seconds:
            stopped = "time_budget"
            break
        results.append(screen(raw))
    extra: dict[str, Any] = {}
    if job.fitness is not None:
        extra["fitness"] = {
            "engine": job.fitness.engine,
            **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in telemetry.items()},
        }
    return {
        **extra,
        "format": RESULT_FORMAT,
        "kind": job.kind,
        "job_sha256": jobs.spec_sha256(job),
        "batch": job.batch,
        "dataset": job.dataset,
        "window": {"start": runner._iso(job.window.start), "end": runner._iso(job.window.end)},
        "purpose": job.purpose,
        "engine_sha256": runner.engine_source_sha256(),
        "complete": stopped is None,
        "processed": len(results),
        "stopped": stopped,
        "results": results,
        # Market Intelligence: the feature file's identity (absent = the earlier document)
        **({"features": runner.features_provenance(features, job.features)} if job.features is not None else {}),
    }


# ---------------------------------------------------------------------------- AD-05 FS-1 factor study
def run_factor_study(job: jobs.ScreenJob, batch_raw: bytes, dataset_raw: bytes, costing: Mapping[str, Any], *,
                     started: float, clock: Callable[[], float]) -> dict[str, Any]:  # fmt: skip
    """One D span of the frozen FS-1 study (``research_engine.factors``): the batch is the frozen protocol, refused
    unless it names this engine's catalog identity; every bar read (warm-up included) must be D."""
    from research_engine import factors

    try:
        batch = json.loads(batch_raw)
    except ValueError as error:
        raise RunError("invalid_batch", "the factor batch is not JSON") from error
    if not isinstance(batch, dict) or batch.get("format") != factors.BATCH_FORMAT:
        raise RunError("invalid_batch", f"a factor study needs a {factors.BATCH_FORMAT} batch")
    if batch.get("catalog_sha256") != factors.catalog_sha256():
        raise RunError("catalog_changed", "the frozen catalog identity differs from this engine's catalog")
    protocol = batch.get("protocol")
    if not isinstance(protocol, dict) or protocol.get("catalog") != factors.CATALOG:
        raise RunError("invalid_batch", "the batch carries no techi-fs1/1 protocol")
    base = costing["base"]
    third_party, provenance = runner.check_header(dataset_raw, base)
    if third_party:
        raise RunError("source_refused", "FS-1 reads the broker's own MT5 exports only (usage rights)")
    source = runner.parse_source(dataset_raw, base, third_party, provenance, SPAN_PURPOSE)
    bars, aggregation = runner.aggregate_export(source.export, base.rule, "H1")
    if not bars:
        raise RunError("empty_dataset", "no complete H1 bucket")
    frame = runner.Frame(bars=bars, step=timedelta(hours=1), aggregation=aggregation, source_minutes=5)
    prepared = runner.place(source, frame, base, job.window, SPAN_PURPOSE)
    read = runner._span(prepared.used[0].time, job.window.end, SPAN_PURPOSE, "read range")
    if read["span_class"] != "D":
        raise RunError("span_refused", f"a factor study reads D data only, not {read['span_class']}")
    vpp = prepared.contract.value_per_price
    def spread_of(costs: engine.Costs) -> Callable[[engine.Bar], float]:
        return lambda bar: engine.bar_spread(bar, costs)

    cost = {name: factors.CostModel(spread_at=spread_of(costing[name].costs), slippage=costing[name].costs.slippage,
                                    commission_price=costing[name].costs.commission_per_lot / vpp)
            for name in SCENARIOS}  # fmt: skip
    try:
        found = factors.study(prepared.used, window_start=job.window.start, window_end=job.window.end, cost=cost,
                              protocol=protocol)  # fmt: skip
    except factors.FactorError as error:
        raise RunError(error.code, str(error)) from error
    return {"format": RESULT_FORMAT, "kind": job.kind, "job_sha256": jobs.spec_sha256(job), "batch": job.batch,
            "dataset": job.dataset,
            "window": {"start": runner._iso(job.window.start), "end": runner._iso(job.window.end)},
            "purpose": job.purpose, "engine_sha256": runner.engine_source_sha256(), "complete": True, "processed": 1,
            "stopped": None, "results": [],
            "factor_study": {"format": factors.STUDY_FORMAT, "catalog": factors.CATALOG,
                             "catalog_sha256": factors.catalog_sha256(), "span": _span_view_compact(read),
                             "aggregation": {k: aggregation.get(k) for k in ("method", "target")},
                             "seconds": round(clock() - started, 3), **found}}  # fmt: skip


def _span_view_compact(found: Mapping[str, Any]) -> dict[str, Any]:
    return {k: found.get(k) for k in ("span_class", "spans", "register_sha256")}
