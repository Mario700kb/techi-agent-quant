"""Dataset statistics for a research campaign, from bars BEFORE the hold-out only (Phase B, D-B2).

Local (Mac), read-only: it reads the registered MT5 export, converts every bar to UTC with the
recorded time-zone rule, keeps the bars before the protocol's hold-out start (the same split as the
backtest trials), and writes descriptive statistics. It runs no strategy and no backtest; its
output goes into the campaign pre-registration (``maq-api factory campaign-create``).

  uv run python tools/factory/research_context.py --export techi_factory_XAUUSD_M5.csv \
    --rule gmt2_gmt3_us_dst --out research_context.json
"""

from __future__ import annotations

import argparse
import itertools
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from maq_api.factory import backtest, mt5_export, protocol
from maq_api.factory import indicators as ind


def _q(values: list[float], qs: tuple[float, ...] = (0.1, 0.5, 0.9)) -> list[float]:
    ordered = sorted(values)
    return (
        [round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 4) for q in qs]
        if ordered
        else []
    )


def build(export: mt5_export.Export, rule: str) -> dict[str, Any]:
    bars = backtest.load_bars(export, rule)
    sp = protocol.split(len(bars))
    before = bars[: sp.oos_end]  # the hold-out bars never reach the statistics
    holdout_from, holdout_to = bars[sp.oos_end].time, bars[-1].time
    closes = [b.close for b in before]
    ema20, ema50 = ind.ema(closes, 20), ind.ema(closes, 50)
    rsi14 = ind.rsi(closes, 14)
    atr14 = ind.atr([b.high for b in before], [b.low for b in before], closes, 14)
    pairs = [(a, b) for a, b in zip(ema20, ema50, strict=True) if a is not None and b is not None]
    hourly_range: dict[str, list[float]] = defaultdict(list)
    days: dict[str, list[Any]] = defaultdict(list)
    months: dict[str, list[float]] = defaultdict(list)
    for prev, bar in itertools.pairwise(before):
        hourly_range[f"{bar.time.hour:02d}"].append(bar.high - bar.low)
        days[bar.time.date().isoformat()].append(bar)
        if prev.close > 0:
            months[bar.time.strftime("%Y-%m")].append(bar.close / prev.close - 1)
    trend_days = 0
    day_ranges = []
    for group in days.values():
        hi, lo = max(b.high for b in group), min(b.low for b in group)
        day_ranges.append(hi - lo)
        if hi > lo and abs(group[-1].close - group[0].open) / (hi - lo) > 0.6:
            trend_days += 1
    stats = {
        "trend_share_ema20_above_ema50": round(sum(1 for a, b in pairs if a > b) / len(pairs), 4)
        if pairs
        else None,
        "rsi14_quantiles_p10_p50_p90": _q([x for x in rsi14 if x is not None]),
        "atr14_usd_quantiles_p10_p50_p90": _q([x for x in atr14 if x is not None]),
        "bar_range_usd_median_by_utc_hour": {
            h: round(statistics.median(v), 4) for h, v in sorted(hourly_range.items())
        },
        "daily_range_usd_quantiles_p10_p50_p90": _q(day_ranges),
        "trend_day_share": round(trend_days / len(days), 4) if days else None,
        "m5_return_stdev_by_month": {
            m: round(statistics.pstdev(v), 6) for m, v in sorted(months.items()) if len(v) > 1
        },
    }
    return {
        "format": "techi-research-context/1",
        "dataset": export.sha256,
        "rule": rule,
        "holdout_from_utc": holdout_from.isoformat(),
        "holdout_to_utc": holdout_to.isoformat(),
        "last_bar_used_utc": before[-1].time.isoformat(),
        "bars_used": len(before),
        "statistics": stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--export", required=True)
    parser.add_argument("--rule", required=True)
    parser.add_argument("--out", required=True)
    a = parser.parse_args(argv)
    try:
        export = mt5_export.parse(Path(a.export).read_bytes())
        out = build(export, a.rule)
    except (mt5_export.ExportError, backtest.BacktestError, ValueError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2
    assert out["last_bar_used_utc"] < out["holdout_from_utc"]
    Path(a.out).write_text(json.dumps(out, indent=1, sort_keys=True))
    print(
        json.dumps(
            {
                "bars_used": out["bars_used"],
                "holdout_from_utc": out["holdout_from_utc"],
                "out": a.out,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
