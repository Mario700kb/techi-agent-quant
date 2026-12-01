"""IRE-1: the research-engine runner (one job in, one result out; network none in the container).

Usage inside the ``research-engine`` image (read-only inputs, one writable output directory)::

    python -m research_engine.runner --job /in/job.json --strategy /in/strategy.json \
        --dataset /in/dataset.csv --costs /in/costs.json --out /out/result.json

Every input is bound to the job by its content hash, and the hold-out (``jobs.PROTECTED_FROM``,
2026-08-10T00:00Z, OD-06 A) is enforced at every step:

1. **Job:** ``research.jobs.parse_spec`` refuses a window that ends after the boundary (IRE-2).
2. **Dataset selection:** the file must hash to the job's ``dataset``. A registered research dataset must END before the
   boundary: a dataset holding any bar that opens at or after it is refused as a whole and nothing is run.
3. **Warm-up:** indicators warm up only on bars BEFORE the window start, taken from the same dataset.
4. **Execution:** the engine receives only bars that close at or before the window end. No bar after the window, and
   therefore none after the boundary, ever reaches it.
5. **Result:** every trade and equity time must lie inside the window, or the result is discarded.

The result (``techi-research-result/1``) records the job hash, the strategy version, dataset and cost-model hashes,
the window, the bars used, the engine's result digest and the sha256 of the engine source: the same inputs and the
same engine give the same bytes, in or out of the container.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.factory import mt5_export
from maq_api.factory.evidence import TIMEZONE_RULES
from maq_api.factory.spec import load as load_strategy
from maq_api.research import jobs
from research_engine import backtest, engine

RESULT_FORMAT: Final = "techi-research-result/1"
COSTS_FORMAT: Final = "techi-research-costs/1"
EXIT_REFUSED: Final = 3
ENGINE_FILES: Final = ("engine.py", "backtest.py", "protocol.py", "runner.py")


class RunError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def engine_source_sha256() -> str:
    """The engine identity recorded with every result (the four research_engine sources, in a fixed order)."""
    root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in ENGINE_FILES:
        digest.update(name.encode() + b"\0" + (root / name).read_bytes() + b"\0")
    return digest.hexdigest()


def load_costs(raw: bytes) -> tuple[engine.Costs, str]:
    """``techi-research-costs/1``: a closed document of execution costs and the server's recorded time-zone rule."""
    try:
        doc = json.loads(raw)
    except ValueError as error:
        raise RunError("invalid_costs", "not JSON") from error
    keys = {"format", "timezone_rule", "slippage", "commission_per_lot"}
    if not isinstance(doc, dict) or set(doc) != keys or doc.get("format") != COSTS_FORMAT:
        raise RunError(
            "invalid_costs", f"expected exactly {sorted(keys)} with format {COSTS_FORMAT}"
        )
    if doc["timezone_rule"] not in TIMEZONE_RULES:
        raise RunError("invalid_costs", "unknown timezone_rule")
    values = [doc["slippage"], doc["commission_per_lot"]]
    if not all(
        isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= 1000 for v in values
    ):
        raise RunError(
            "invalid_costs", "slippage and commission_per_lot must be numbers in [0, 1000]"
        )
    return engine.Costs(
        slippage=float(doc["slippage"]), commission_per_lot=float(doc["commission_per_lot"])
    ), str(doc["timezone_rule"])


def _when(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=jobs.PROTECTED_FROM.tzinfo)


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def run_backtest(
    job_raw: Any, strategy_raw: bytes, dataset_raw: bytes, costs_raw: bytes
) -> dict[str, Any]:
    job = jobs.parse_spec(job_raw)  # 1. the window ends at or before the boundary
    if not isinstance(job, jobs.BacktestJob):
        raise RunError("wrong_kind", job.kind)
    if sha256(dataset_raw) != job.dataset:
        raise RunError("dataset_mismatch", "the dataset file does not hash to the job's dataset")
    if sha256(costs_raw) != job.cost_model:
        raise RunError("cost_model_mismatch", "the cost file does not hash to the job's cost_model")
    try:
        strategy = load_strategy(json.loads(strategy_raw))
    except ValueError as error:
        raise RunError("invalid_strategy", str(error)[:200]) from error
    if strategy.version_id() != job.strategy_version:
        raise RunError("strategy_mismatch", "the strategy is not the job's strategy version")
    costs, rule = load_costs(costs_raw)
    export = mt5_export.parse(dataset_raw)
    bars = backtest.load_bars(export, rule)
    # 2. dataset selection: a research dataset ends before the protected boundary, or nothing runs
    if not bars:
        raise RunError("empty_dataset")
    if any(bar.time >= jobs.PROTECTED_FROM for bar in bars):
        raise RunError(
            "holdout_refused", f"the dataset holds bars at or after {_iso(jobs.PROTECTED_FROM)}"
        )
    step = timedelta(minutes=engine.bar_step_minutes(strategy))
    start = next((i for i, bar in enumerate(bars) if bar.time >= job.window.start), None)
    end = next((i for i, bar in enumerate(bars) if bar.time + step > job.window.end), len(bars))
    if start is None or end <= start:
        raise RunError("empty_window", "the dataset has no complete bar inside the window")
    used = bars[
        :end
    ]  # 3. warm-up = bars[:start] (before the window); 4. nothing after the window end
    result = engine.run(strategy, used, backtest.contract_from(export), costs, start=start)
    # 5. result generation: every recorded time lies inside the window
    window_end = _iso(job.window.end)
    stamps = [t.entry_time for t in result.trades] + [
        t.exit_time for t in result.trades if t.exit_time
    ]
    stamps += [when for when, _ in result.equity]
    if any(_when(s) >= job.window.end for s in stamps if s):
        raise RunError("result_outside_window")
    trades = [_trade_row(i, t) for i, t in enumerate(result.trades)]
    return {
        "format": RESULT_FORMAT,
        "job_sha256": jobs.spec_sha256(job),
        "kind": job.kind,
        "strategy_version": job.strategy_version,
        "dataset": job.dataset,
        "cost_model": job.cost_model,
        "window": {"start": _iso(job.window.start), "end": window_end},
        "holdout_boundary": _iso(jobs.PROTECTED_FROM),
        "bars": {
            "first": _iso(used[0].time),
            "last": _iso(used[-1].time),
            "count": len(used),
            "warmup": start,
        },
        "trades": len(result.trades),
        "net": round(sum(t.net for t in result.trades), 2),
        "skipped": dict(sorted(result.skipped.items())),
        "result_digest": result.digest(),
        "engine_sha256": engine_source_sha256(),
        "trades_sha256": sha256(canonical(trades)),
        "trade_list": trades,
    }


def _trade_row(index: int, trade: engine.Trade) -> dict[str, Any]:
    """One trade in the evidence trade schema (techi-research-evidence/1 trades.csv columns)."""
    return {
        "trade_id": index + 1, "side": trade.side, "entry_time": trade.entry_time,
        "entry_price": trade.entry_price, "exit_time": trade.exit_time, "exit_price": trade.exit_price,
        "volume": trade.volume, "stop": trade.stop, "target": trade.target, "entry_reason": f"entry_{trade.side}",
        "exit_reason": trade.reason, "gross": round(trade.gross, 6), "commission": round(trade.commission, 6),
        "swap": round(trade.swap, 6), "net": round(trade.net, 6),
    }  # fmt: skip


def result_sha256(result: dict[str, Any]) -> str:
    return sha256(canonical(result))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="research-engine")
    for name in ("job", "strategy", "dataset", "costs", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = run_backtest(json.loads(args.job.read_bytes()), args.strategy.read_bytes(),
                              args.dataset.read_bytes(), args.costs.read_bytes())  # fmt: skip
    except (RunError, jobs.JobError, mt5_export.ExportError) as error:
        code = getattr(error, "code", "invalid_dataset")
        args.out.write_bytes(canonical({"error": code, "detail": str(error)[:300]}))
        print(f"research-engine: refused: {code}", file=sys.stderr)
        return EXIT_REFUSED
    args.out.write_bytes(canonical({"result": result, "result_sha256": result_sha256(result)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
