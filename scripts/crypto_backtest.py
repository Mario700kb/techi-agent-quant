"""Crypto plan phase 1: D1 backtest of the pre-declared trend rules on Binance BTCUSDT / ETHUSDT.

Downloads Binance's public daily klines (no key, GET only, cached as CSV), runs the 12 rules of
``maq_markets.backtest.rules`` in two sizing modes, the benchmarks (buy-and-hold, an
equal-exposure portfolio per strategy, monthly DCA), and evaluates the go / no-go criteria that
were declared before any result was seen (docs/phase-3/CRYPTO_PHASE_1_BACKTEST.md):

* G1: at least 2/3 of the variants have a smaller max drawdown than buy-and-hold
  (in-sample and in the hold-out);
* G2: at least 2/3 of the variants have a higher Sharpe than a portfolio with the same average
  exposure (in-sample and in the hold-out);
* G3: the median hold-out Sharpe is positive and at least half the median in-sample Sharpe
  (the result survives a 50 % haircut out-of-sample).

The hold-out (from ``--holdout``, default 2024-01-01) is evaluated once, for every variant.

    uv run python scripts/crypto_backtest.py --cache-dir <dir> --out <dir>
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from maq_markets.backtest import (
    RULES,
    Bar,
    Costs,
    Sizing,
    buy_and_hold,
    dca_monthly,
    deflated_sharpe,
    equal_exposure,
    metrics,
    run_rule,
)
from maq_markets.backtest.ensemble import EnsembleRule
from maq_markets.binance import BinancePublicClient

FIRST_DAY = datetime(2017, 8, 1, tzinfo=UTC)
WARMUP = 201  # the longest lookback (SMA 200) + 1: every strategy starts on the same day
PERIODS = [
    ("2018-2019", date(2018, 1, 1), date(2019, 12, 31)),
    ("2020-2021", date(2020, 1, 1), date(2021, 12, 31)),
    ("2022", date(2022, 1, 1), date(2022, 12, 31)),
    ("2023", date(2023, 1, 1), date(2023, 12, 31)),
]


async def download(symbol: str) -> list[Bar]:
    client = BinancePublicClient()
    bars: list[Bar] = []
    start = FIRST_DAY
    try:
        await client.server_time()
        while True:
            candles, invalid = await client.klines(symbol, "D1", start=start, limit=1000)
            if invalid:
                print(
                    f"{symbol}: {invalid} kline row(s) rejected by validation near {start:%Y-%m-%d}"
                )
            closed = [c for c in candles if c.closed]
            bars += [Bar(c.open_time.date(), float(c.open), float(c.high), float(c.low),
                         float(c.close), float(c.volume)) for c in closed]  # fmt: skip
            if len(candles) + invalid < 1000 or not closed:
                break
            start = closed[-1].open_time + timedelta(days=1)
            await asyncio.sleep(0.3)
    finally:
        await client.close()
    unique = {b.day: b for b in bars}
    return [unique[d] for d in sorted(unique)]


def load(symbol: str, cache: Path, refresh: bool) -> list[Bar]:
    path = cache / f"{symbol}_1d.csv"
    if refresh or not path.exists():
        bars = asyncio.run(download(symbol))
        cache.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["day", "open", "high", "low", "close", "volume"])
            for b in bars:
                writer.writerow([b.day.isoformat(), b.open, b.high, b.low, b.close, b.volume])
    with path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [Bar(date.fromisoformat(r["day"]), float(r["open"]), float(r["high"]), float(r["low"]),
                float(r["close"]), float(r["volume"])) for r in rows]  # fmt: skip


def pct(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f} %"


def num(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def evaluate(symbol: str, bars: list[Bar], holdout: date, costs: Costs) -> dict[str, Any]:
    in_end = date.fromordinal(holdout.toordinal() - 1)
    first = bars[WARMUP].day
    out: dict[str, Any] = {"symbol": symbol, "first_day": first.isoformat(),
                           "last_day": bars[-1].day.isoformat(), "holdout": holdout.isoformat()}  # fmt: skip
    hold = buy_and_hold(bars, costs=costs, start=WARMUP)
    dca = dca_monthly(bars, costs=costs, start=WARMUP)
    out["benchmarks"] = {
        name: {"in_sample": metrics(r, end=in_end).row(), "holdout": metrics(r, start=holdout).row(),
               "full": metrics(r).row()}
        for name, r in (("buy_and_hold", hold), ("dca_monthly", dca))
    }  # fmt: skip
    hold_in, hold_out = metrics(hold, end=in_end), metrics(hold, start=holdout)
    out["modes"] = {}
    for mode in ("full", "risk"):
        sizing = Sizing(mode=mode)
        rows = []
        for rule in RULES:
            result = run_rule(bars, rule, sizing=sizing, costs=costs, start=WARMUP)
            m_in, m_out, m_full = (
                metrics(result, end=in_end),
                metrics(result, start=holdout),
                metrics(result),
            )
            same = equal_exposure(bars, max(m_in.exposure, 0.01), costs=costs, start=WARMUP)
            e_in, e_out = metrics(same, end=in_end), metrics(same, start=holdout)
            rows.append({
                "rule": rule.name, "family": rule.family,
                "in_sample": m_in.row(), "holdout": m_out.row(), "full": m_full.row(),
                "periods": {name: metrics(result, start=a, end=b).row() for name, a, b in PERIODS},
                "equal_exposure": {"fraction": m_in.exposure, "in_sample": e_in.row(),
                                   "holdout": e_out.row()},
                "daily_sharpe_in": m_in.daily_sharpe, "skew_in": m_in.skew,
                "kurtosis_in": m_in.kurtosis, "days_in": m_in.days,
                "dd_better_in": m_in.max_drawdown > hold_in.max_drawdown,
                "dd_better_out": m_out.max_drawdown > hold_out.max_drawdown,
                "sharpe_better_in": m_in.sharpe > e_in.sharpe,
                "sharpe_better_out": m_out.sharpe > e_out.sharpe,
            })  # fmt: skip
        n = len(rows)
        share = {k: sum(r[k] for r in rows) / n for k in
                 ("dd_better_in", "dd_better_out", "sharpe_better_in", "sharpe_better_out")}  # fmt: skip
        med_in = statistics.median(r["in_sample"]["sharpe"] for r in rows)
        med_out = statistics.median(r["holdout"]["sharpe"] for r in rows)
        best = max(rows, key=lambda r: r["in_sample"]["sharpe"])
        dsr = deflated_sharpe(best["daily_sharpe_in"], [r["daily_sharpe_in"] for r in rows],
                              best["days_in"], best["skew_in"], best["kurtosis_in"])  # fmt: skip
        out["modes"][mode] = {
            "rows": rows,
            "criteria": {
                "G1_drawdown": share["dd_better_in"] >= 2 / 3 and share["dd_better_out"] >= 2 / 3,
                "G2_vs_equal_exposure": share["sharpe_better_in"] >= 2 / 3
                and share["sharpe_better_out"] >= 2 / 3,
                "G3_holdout_haircut": med_out > 0 and med_out >= 0.5 * med_in,
            },
            "shares": share, "median_sharpe_in": med_in, "median_sharpe_out": med_out,
            "best_in_sample": best["rule"], "best_deflated_sharpe": dsr,
        }  # fmt: skip
    # Information only (phase 2 baseline): the majority ensemble of the 12 rules, which is what
    # the phase 2 paper ledgers trade. It was not one of the declared variants.
    out["ensemble"] = {}
    for mode in ("full", "risk"):
        result = run_rule(bars, EnsembleRule(), sizing=Sizing(mode=mode), costs=costs, start=WARMUP)
        equity = result.equity
        windows = sorted(equity[i + 90] / equity[i] - 1 for i in range(len(equity) - 90))

        def q(p: float, windows: list[float] = windows) -> float:
            return windows[min(len(windows) - 1, int(p * len(windows)))]

        out["ensemble"][mode] = {
            "in_sample": metrics(result, end=in_end).row(),
            "holdout": metrics(result, start=holdout).row(),
            "full": metrics(result).row(),
            "rolling_90d_return": {"p05": q(0.05), "p50": q(0.50), "p95": q(0.95)},
        }
    return out


def markdown(results: list[dict[str, Any]], costs: Costs) -> str:
    lines = ["# Crypto plan phase 1: D1 backtest results", "",
             f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. Costs per side: fee "
             f"{costs.fee_rate * 100:.2f} %, slippage {costs.slippage * 10_000:.0f} bps. "
             "Signal at the close, fill at the next open. Sharpe: daily returns x sqrt(365), rf 0.", ""]  # fmt: skip
    for res in results:
        lines += [
            f"## {res['symbol']} ({res['first_day']} to {res['last_day']}, hold-out from {res['holdout']})",
            "",
        ]
        lines += ["| Benchmark | In-sample CAGR | Sharpe | Max DD | Hold-out CAGR | Sharpe | Max DD |",
                  "|---|---:|---:|---:|---:|---:|---:|"]  # fmt: skip
        for name, b in res["benchmarks"].items():
            i, o = b["in_sample"], b["holdout"]
            lines.append(f"| {name} | {pct(i['cagr'])} | {num(i['sharpe'])} | {pct(i['max_drawdown'])} "
                         f"| {pct(o['cagr'])} | {num(o['sharpe'])} | {pct(o['max_drawdown'])} |")  # fmt: skip
        for mode, data in res["modes"].items():
            label = (
                "100 % while long"
                if mode == "full"
                else "system sizing (1 % at a 2-ATR stop, max 50 %)"
            )
            lines += ["", f"### Sizing: {label}", "",
                      "| Rule | IS CAGR | IS Sharpe | IS Max DD | Exposure | Trades | Win | "
                      "Same-exposure Sharpe | HO CAGR | HO Sharpe | HO Max DD |",
                      "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]  # fmt: skip
            for r in data["rows"]:
                i, o, e = r["in_sample"], r["holdout"], r["equal_exposure"]["in_sample"]
                lines.append(
                    f"| {r['rule']} | {pct(i['cagr'])} | {num(i['sharpe'])} | {pct(i['max_drawdown'])} "
                    f"| {pct(i['exposure'], 0)} | {i['trades']} | {pct(i['win_rate'], 0)} | {num(e['sharpe'])} "
                    f"| {pct(o['cagr'])} | {num(o['sharpe'])} | {pct(o['max_drawdown'])} |")  # fmt: skip
            c, s = data["criteria"], data["shares"]
            lines += ["", f"- G1 drawdown below buy-and-hold: {s['dd_better_in']:.0%} in-sample, "
                          f"{s['dd_better_out']:.0%} hold-out → **{'PASS' if c['G1_drawdown'] else 'FAIL'}**",
                      f"- G2 Sharpe above the same-exposure portfolio: {s['sharpe_better_in']:.0%} in-sample, "
                      f"{s['sharpe_better_out']:.0%} hold-out → **{'PASS' if c['G2_vs_equal_exposure'] else 'FAIL'}**",
                      f"- G3 median Sharpe {data['median_sharpe_in']:.2f} in-sample → {data['median_sharpe_out']:.2f} "
                      f"hold-out → **{'PASS' if c['G3_holdout_haircut'] else 'FAIL'}**",
                      f"- Best in-sample: {data['best_in_sample']}; deflated Sharpe probability "
                      f"{data['best_deflated_sharpe']:.2f} (12 trials)"]  # fmt: skip
        ens = res.get("ensemble") or {}
        if ens:
            lines += ["", "### Information only: majority ensemble (≥ 6 of the 12 rules long; not a declared variant)", "",
                      "| Sizing | IS CAGR | IS Sharpe | IS Max DD | HO CAGR | HO Sharpe | HO Max DD | Trades (all) | 90-day return p05 / p50 / p95 |",
                      "|---|---:|---:|---:|---:|---:|---:|---:|---|"]  # fmt: skip
            for mode, e in ens.items():
                i, o, f, r = e["in_sample"], e["holdout"], e["full"], e["rolling_90d_return"]
                lines.append(f"| {mode} | {pct(i['cagr'])} | {num(i['sharpe'])} | {pct(i['max_drawdown'])} | "
                             f"{pct(o['cagr'])} | {num(o['sharpe'])} | {pct(o['max_drawdown'])} | {f['trades']} | "
                             f"{pct(r['p05'])} / {pct(r['p50'])} / {pct(r['p95'])} |")  # fmt: skip
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    parser.add_argument("--holdout", default="2024-01-01")
    parser.add_argument("--refresh", action="store_true", help="download the klines again")
    args = parser.parse_args(argv)
    costs = Costs()
    holdout = date.fromisoformat(args.holdout)
    results = []
    for symbol in args.symbols.split(","):
        bars = load(symbol.strip().upper(), args.cache_dir, args.refresh)
        print(f"{symbol}: {len(bars)} daily candles {bars[0].day} .. {bars[-1].day}")
        results.append(evaluate(symbol.strip().upper(), bars, holdout, costs))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "crypto_backtest.json").write_text(
        json.dumps(results, indent=2, default=str), encoding="utf-8"
    )
    (args.out / "crypto_backtest.md").write_text(markdown(results, costs), encoding="utf-8")
    for res in results:
        for mode, data in res["modes"].items():
            print(res["symbol"], mode, data["criteria"], "best", data["best_in_sample"],
                  f"DSR {data['best_deflated_sharpe']:.2f}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
