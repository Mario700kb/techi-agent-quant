"""A5 (Research Learning Engine, first increment): structured strategy diagnostics ``techi-strategy-diagnostics/1``.

Computed on read, deterministically, from ONE accepted ``techi-research-evidence/1`` record (its ``trades.csv`` rows
as imported, migration 0020). Nothing is stored, nothing is re-run, no market data is read, no AI is called.

What it reports, only where the evidence supports it (a field the evidence does not carry is ``None`` with the reason
in ``unavailable``; it is never estimated, back-filled or borrowed from another source):

* summary: trades, net, gross, expectancy, win rate, payoff ratio, profit factor, closed-trade drawdown, longest
  losing run, holding time;
* R: per-trade R = net / planned risk, where planned risk = |entry - stop| x (the trade's own gross per price unit).
  A trade without a stop, or without a price move to derive its value per price unit, has no R;
* excursions: MFE / MAE in R, entry quality (immediate reversal / shallow), only when the evidence recorded them
  (the Docker engine does not: its manifest says ``no_mfe_mae``). The granularity is named, never pooled;
* exits and entries by reason; costs (itemized only where the source itemizes them); sides; sessions (DST-aware
  exclusive buckets, ``factory.market_research.session_bucket``); weekdays; months (concentration);
* failure reasons from a CLOSED taxonomy (``techi-failure-taxonomy/1``): each tag carries the metric and the
  pre-declared threshold that set it. Thresholds are constants here, never chosen from results.

Diagnostics are never a qualification: engineering acceptance (the evidence contract held) and the financial result
are reported apart, and promotion stays exclusively with ``factory/promotion`` (approval, gates, hold-out). Trades on
or after the protected boundary (2026-08-10T00:00Z) are refused, whatever the record says.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

from maq_api.factory.market_research import session_bucket
from maq_api.research import profiles, spans
from maq_api.research.jobs import PROTECTED_FROM

FORMAT: Final = "techi-strategy-diagnostics/1"
TAXONOMY: Final = "techi-failure-taxonomy/1"
BUILDER: Final = "a5-diagnostics/1"
#: Pre-declared thresholds of the failure taxonomy (never fitted to a result; a change is a new taxonomy version).
THRESHOLDS: Final = {
    "too_few_trades": 30,  # trades below this: no statistic is trustworthy
    "regime_concentrated": 0.35,  # top month's share of a positive net (R6.5 G6)
    "side_imbalance": 0.80,  # one side's share of the trades
    "exit_asymmetry": 1.5,  # mean losing R magnitude / mean winning R
    "immediate_reversal": 0.10,  # MFE below this many R
    "late_entry_share": 0.40,  # share of trades with MFE < 0.1 R
    "cost_share": 0.50,  # costs / gross profit before costs
}
QUALIFICATION: Final = (
    "diagnostics only: never a qualification, promotion, PAPER or DEMO permission; promotion is decided only by "
    "factory/promotion (approval, gates and the sealed hold-out)"
)
#: buy/sell (Docker engine), long/short, and the MT5 direction codes 1 / -1 of native tester evidence (IRE-4)
_SIDES: Final = {"buy": 1, "long": 1, "1": 1, "+1": 1, "sell": -1, "short": -1, "-1": -1}
_WEEKDAYS: Final = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class DiagnosticsError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def _num(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _r(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(value, digits)


def _quantiles(values: Sequence[float]) -> dict[str, float] | None:
    if len(values) < 2:
        return None
    ordered = sorted(values)

    def q(p: float) -> float:
        k = (len(ordered) - 1) * p
        lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
        return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 6)

    return {"p05": q(0.05), "p25": q(0.25), "p50": q(0.5), "p75": q(0.75), "p95": q(0.95)}


def _group(trades: Sequence[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for t in trades:
        g = out.setdefault(
            str(t[key]), {"trades": 0, "net": 0.0, "wins": 0, "r_sum": 0.0, "r_trades": 0}
        )
        g["trades"] += 1
        g["net"] += t["net"]
        g["wins"] += int(t["net"] > 0)
        if t["r"] is not None:
            g["r_sum"] += t["r"]
            g["r_trades"] += 1
    return {k: {"trades": g["trades"], "net": round(g["net"], 6), "win_rate": round(g["wins"] / g["trades"], 6),
                "expectancy": round(g["net"] / g["trades"], 6),
                "mean_r": round(g["r_sum"] / g["r_trades"], 6) if g["r_trades"] else None}
            for k, g in sorted(out.items())}  # fmt: skip


def _prepare(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    trades = []
    for raw in rows:
        entry, exit_ = _time(raw.get("entry_time")), _time(raw.get("exit_time"))
        if entry is None or exit_ is None:
            raise DiagnosticsError("invalid_trade", f"trade {raw.get('trade_id')}: entry/exit time")
        if entry >= PROTECTED_FROM or exit_ >= PROTECTED_FROM:
            raise DiagnosticsError(
                "protected_window", "a trade touches the protected hold-out window"
            )
        side = _SIDES.get(str(raw.get("side") or "").strip().lower())
        net, gross = _num(raw.get("net")), _num(raw.get("gross"))
        if side is None or net is None or gross is None:
            raise DiagnosticsError(
                "invalid_trade", f"trade {raw.get('trade_id')}: side, net or gross"
            )
        price_in, price_out, stop = (
            _num(raw.get("entry_price")),
            _num(raw.get("exit_price")),
            _num(raw.get("stop")),
        )
        move = None if price_in is None or price_out is None else (price_out - price_in) * side
        value_per_price = abs(gross / move) if move not in (None, 0.0) and gross != 0 else None
        risk = None
        if (
            stop is not None
            and price_in is not None
            and value_per_price
            and abs(price_in - stop) > 0
        ):
            risk = abs(price_in - stop) * value_per_price
        mfe, mae = _num(raw.get("mfe")), _num(raw.get("mae"))
        costs = {
            c: _num(raw.get(c)) for c in ("commission", "swap", "spread_cost", "slippage_cost")
        }
        trades.append({
            "trade_id": str(raw.get("trade_id") or ""),
            "side": "buy" if side > 0 else "sell", "entry": entry, "exit": exit_, "net": net, "gross": gross,
            "risk": risk, "r": net / risk if risk else None,
            "mfe_r": mfe / risk if risk and mfe is not None else None,
            "mae_r": abs(mae) / risk if risk and mae is not None else None,
            "has_mfe": mfe is not None, "costs": costs,
            "exit_reason": raw.get("exit_reason") or "unknown", "entry_reason": raw.get("entry_reason") or "unknown",
            "session": session_bucket(entry), "weekday": _WEEKDAYS[entry.weekday()], "month": entry.strftime("%Y-%m"),
            "hours": (exit_ - entry).total_seconds() / 3600,
        })  # fmt: skip
    trades.sort(
        key=lambda t: (t["exit"], t["entry"], t["trade_id"])
    )  # a total order: the CSV row order never matters
    return trades


def _summary(trades: list[dict[str, Any]]) -> dict[str, Any]:
    nets = [t["net"] for t in trades]
    wins, losses = [n for n in nets if n > 0], [n for n in nets if n < 0]
    equity = peak = drawdown = 0.0
    run = longest = 0
    for n in nets:
        equity += n
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        run = run + 1 if n < 0 else 0
        longest = max(longest, run)
    hours = [t["hours"] for t in trades]
    return {
        "trades": len(trades), "net": round(sum(nets), 6), "gross": round(sum(t["gross"] for t in trades), 6),
        "expectancy": _r(statistics.fmean(nets)) if nets else None,
        "win_rate": _r(len(wins) / len(nets)) if nets else None,
        "average_win": _r(statistics.fmean(wins)) if wins else None,
        "average_loss": _r(statistics.fmean(losses)) if losses else None,
        "payoff_ratio": _r(statistics.fmean(wins) / abs(statistics.fmean(losses))) if wins and losses else None,
        "profit_factor": _r(sum(wins) / abs(sum(losses))) if losses else None,
        "max_drawdown": round(drawdown, 6), "drawdown_basis": "closed-trade equity (no intrabar or open P/L)",
        "longest_losing_run": longest,
        "holding_hours": {"mean": _r(statistics.fmean(hours), 3), "median": _r(statistics.median(hours), 3)}
        if hours else None,
    }  # fmt: skip


def _r_block(trades: list[dict[str, Any]]) -> dict[str, Any]:
    rs = [t["r"] for t in trades if t["r"] is not None]
    win_r = [r for r in rs if r > 0]
    loss_r = [-r for r in rs if r < 0]
    return {
        "basis": "net / (|entry - stop| x the trade's own gross per price unit)",
        "trades_with_r": len(rs), "trades_without_r": len(trades) - len(rs),
        "mean": _r(statistics.fmean(rs)) if rs else None,
        "sd": _r(statistics.stdev(rs)) if len(rs) > 1 else None, "sum": _r(sum(rs)) if rs else None,
        "quantiles": _quantiles(rs), "mean_win_r": _r(statistics.fmean(win_r)) if win_r else None,
        "mean_loss_r": _r(statistics.fmean(loss_r)) if loss_r else None,
    }  # fmt: skip


def _excursions(trades: list[dict[str, Any]], source: str) -> dict[str, Any] | None:
    recorded = [
        t for t in trades if t["has_mfe"] and t["mfe_r"] is not None and t["mae_r"] is not None
    ]
    if not recorded:
        return None
    mfe, mae = [t["mfe_r"] for t in recorded], [t["mae_r"] for t in recorded]
    reversal = sum(m < THRESHOLDS["immediate_reversal"] for m in mfe)
    return {
        "granularity": "mt5_tester_deals" if source == "mt5_native_tester" else "engine_bars",
        "trades": len(recorded), "mfe_r": {"mean": _r(statistics.fmean(mfe)), "quantiles": _quantiles(mfe)},
        "mae_r": {"mean": _r(statistics.fmean(mae)), "quantiles": _quantiles(mae)},
        "immediate_reversal_share": _r(reversal / len(recorded)),
        "shallow_share": _r(sum(m < 0.6 for m in mfe) / len(recorded)),
        "losers_that_reached_1r": sum(t["net"] < 0 and t["mfe_r"] >= 1.0 for t in recorded),
    }  # fmt: skip


def _costs(trades: list[dict[str, Any]], limitations: Sequence[str]) -> dict[str, Any]:
    totals: dict[str, float | None] = {}
    for name in ("commission", "swap", "spread_cost", "slippage_cost"):
        values = [t["costs"][name] for t in trades]
        totals[name] = (
            None
            if any(v is None for v in values)
            else round(sum(v for v in values if v is not None), 6)
        )
    itemized = [abs(v) for k, v in totals.items() if v is not None and k != "swap"]
    gross_profit = sum(t["gross"] for t in trades if t["gross"] > 0)
    in_fills = any(str(x).startswith("costs_in_fill_prices") for x in limitations)
    return {**totals, "in_fill_prices": in_fills,
            "cost_share_of_gross_profit": _r(sum(itemized) / gross_profit) if itemized and gross_profit > 0
            and not in_fills else None}  # fmt: skip


def _failures(summary: dict[str, Any], r_block: dict[str, Any], excursions: dict[str, Any] | None,
              costs: dict[str, Any], sides: dict[str, Any], months: dict[str, Any]) -> list[dict[str, Any]]:  # fmt: skip
    tags: list[dict[str, Any]] = []

    def tag(code: str, metric: str, value: Any, threshold: Any, detail: str) -> None:
        tags.append(
            {
                "code": code,
                "metric": metric,
                "value": value,
                "threshold": threshold,
                "detail": detail,
            }
        )

    n = summary["trades"]
    if n < THRESHOLDS["too_few_trades"]:
        tag(
            "too_few_trades",
            "trades",
            n,
            THRESHOLDS["too_few_trades"],
            "too few trades for any statistic",
        )
    if summary["gross"] <= 0:
        tag(
            "no_pre_cost_edge",
            "gross",
            summary["gross"],
            0,
            "negative before costs: costs cannot be the cause",
        )
    elif summary["net"] <= 0:
        tag("cost_dominated", "net", summary["net"], 0, "positive before costs, not after them")
    share = costs.get("cost_share_of_gross_profit")
    if share is not None and share >= THRESHOLDS["cost_share"]:
        tag("cost_heavy", "cost_share_of_gross_profit", share, THRESHOLDS["cost_share"],
            "itemized costs take at least half of the gross profit")  # fmt: skip
    if summary["net"] > 0 and months:
        top = max(m["net"] for m in months.values())
        ratio = round(top / summary["net"], 6)
        if ratio > THRESHOLDS["regime_concentrated"]:
            tag("regime_concentrated", "top_month_share_of_net", ratio, THRESHOLDS["regime_concentrated"],
                "one month carries too much of the result")  # fmt: skip
    if n:
        top_side = max(s["trades"] for s in sides.values()) / n
        if top_side >= THRESHOLDS["side_imbalance"]:
            tag("side_imbalance", "top_side_share", round(top_side, 6), THRESHOLDS["side_imbalance"],
                "almost every trade is on one side: a drift, not necessarily an edge")  # fmt: skip
    win, loss = r_block.get("mean_win_r"), r_block.get("mean_loss_r")
    if win and loss and loss / win >= THRESHOLDS["exit_asymmetry"]:
        tag("exit_asymmetry", "mean_loss_r / mean_win_r", round(loss / win, 6), THRESHOLDS["exit_asymmetry"],
            "losers are much larger than winners")  # fmt: skip
    if excursions and excursions["immediate_reversal_share"] >= THRESHOLDS["late_entry_share"]:
        tag("late_entry", "immediate_reversal_share", excursions["immediate_reversal_share"],
            THRESHOLDS["late_entry_share"], "many trades never move 0.1 R in their favour")  # fmt: skip
    return tags


def canonical(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode()


def build(
    record: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]],
    *,
    prepared: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Diagnostics of one evidence record (``record``: the stored evidence summary + ``eligibility``/``manifest``).

    ``prepared``: ``_prepare(rows)`` already computed for the same rows (AQ #30: one request builds it once; it is
    only read here); given, ``rows`` is not read."""
    eligibility = record.get("eligibility") or {}
    limitations = list(eligibility.get("limitations") or [])
    trades = _prepare(rows) if prepared is None else prepared
    source = str(record.get("source") or "")
    summary = _summary(trades)
    r_block = _r_block(trades)
    excursions = _excursions(trades, source)
    costs = _costs(trades, limitations)
    sides, months = _group(trades, "side"), _group(trades, "month")
    unavailable: dict[str, str] = {}
    if excursions is None:
        unavailable["excursions"] = ("not recorded by this source (no_mfe_mae)" if source == "docker_engine"
                                     else "the evidence carries no MFE/MAE with a stop to scale them")  # fmt: skip
    if r_block["trades_with_r"] == 0:
        unavailable["r"] = "no trade has both a stop and a price move to derive its planned risk"
    if costs["in_fill_prices"]:
        unavailable["cost_share_of_gross_profit"] = (
            "spread and slippage are inside the fills, not itemized"
        )
    window = (record.get("window_start"), record.get("window_end"))
    span = spans.classify(window[0], window[1]) if window[0] and window[1] else {"span_class": "U"}
    body = {
        "format": FORMAT, "builder": BUILDER, "taxonomy": TAXONOMY, "thresholds": THRESHOLDS,
        "profile": profiles.evidence_profile(source), "span": span, "profiles": profiles.both(trades),
        "evidence_id": record.get("evidence_id"), "source": source,
        "strategy_version": record.get("strategy_version"), "instrument": record.get("instrument"),
        "timeframe": record.get("timeframe"), "dataset_sha256": record.get("dataset_sha256"),
        "window": {"start": record.get("window_start"), "end": record.get("window_end")},
        "data_authorization": record.get("data_authorization"),
        "acceptance": {"engineering": record.get("engineering_verdict"),
                       "financial_result": record.get("financial_verdict"),
                       "learning_eligible": bool(record.get("learning_eligible")),
                       "qualification": "not_qualified", "promotion_eligible": False},
        "limitations": limitations, "summary": summary, "r": r_block, "excursions": excursions,
        "exits": _group(trades, "exit_reason"), "entries": _group(trades, "entry_reason"), "costs": costs,
        "sides": sides, "sessions": _group(trades, "session"), "weekdays": _group(trades, "weekday"),
        "months": months, "failure_reasons": _failures(summary, r_block, excursions, costs, sides, months),
        "unavailable": unavailable, "notice": QUALIFICATION,
    }  # fmt: skip
    body["diagnostics_id"] = hashlib.sha256(canonical(body)).hexdigest()
    return body


#: Comparison columns (one row per evidence record; sources are never pooled).
COMPARED: Final = (
    "trades",
    "net",
    "expectancy",
    "win_rate",
    "payoff_ratio",
    "profit_factor",
    "max_drawdown",
)


def compare(diagnostics: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Strategy comparison: one row per evidence record, grouped by strategy version and source.

    Records of different sources (Docker engine vs MT5 native tester) are NEVER pooled into one statistic, and no
    row is ranked as a winner: a comparison is a research view, never a selection or a qualification."""
    groups: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for d in diagnostics:
        row = {"evidence_id": d["evidence_id"], "data_authorization": d["data_authorization"],
               "window": d["window"], **{k: d["summary"].get(k) for k in COMPARED},
               "mean_r": d["r"]["mean"], "failure_reasons": [t["code"] for t in d["failure_reasons"]],
               "learning_eligible": d["acceptance"]["learning_eligible"]}  # fmt: skip
        groups.setdefault(str(d["strategy_version"]), {}).setdefault(str(d["source"]), []).append(
            row
        )
    return {"format": "techi-strategy-comparison/1", "columns": [*COMPARED, "mean_r"],
            "strategies": [{"strategy_version": k, "by_source": v} for k, v in sorted(groups.items())],
            "sources_never_pooled": True, "ranking": None, "notice": QUALIFICATION}  # fmt: skip


# ---------------------------------------------------------------------------- P1-04 per-trade execution cost breakdown
#: ``techi-cost-breakdown/1`` (P1-04, A4-09): the research engine pays the modeled spread and slippage inside its fill
#: prices (``costs_in_fill_prices``), so the evidence columns ``spread_cost`` / ``slippage_cost`` stay empty. This
#: derives them per trade, on read, from the recorded fills and the RECORDED cost model the run used (never estimated,
#: never written back: evidence is append-only; the engine and its identity are untouched). Engine semantics (engine.py,
#: read only): a BUY enters at the ask (open + spread) and exits at the bid; a SELL enters at the bid and exits at the
#: ask, so every trade pays exactly one spread (BUY at its entry instant, SELL at its exit instant), the modeled spread
#: of the exclusive session bucket of that instant x the scenario multiplier; the slippage is adverse on the entry and
#: on every exit except a target (a limit). The value per price unit is the trade's own (|gross / price move|).
COST_BREAKDOWN_FORMAT: Final = "techi-cost-breakdown/1"
COST_TOLERANCE: Final = (
    1e-6  # price units: a recorded stop / target fill must match the cost model this closely
)
_UNSLIPPED_EXITS: Final = frozenset({"target"})
COST_NOTICE: Final = (
    "derived on read from the recorded fills and the recorded cost model; modeled costs, not observed broker costs; "
    "never written to the evidence; diagnostics only, never a gate or a qualification"
)


def cost_assumption(profile: Mapping[str, Any], scenario: Mapping[str, Any], point: float, *,
                    reference: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    """The execution costs one run paid, from a registered ``techi-cost-profile/3`` (``spread_by_session`` and
    ``components.slippage_points`` in points), the scenario the run recorded (``spread_multiplier``,
    ``slippage_add_points``) and the instrument point. Fail closed: a missing bucket or value raises."""
    from maq_api.factory.market_research import BUCKETS

    spreads = profile.get("spread_by_session") or {}
    slip = ((profile.get("components") or {}).get("slippage_points") or {}).get("value")
    multiplier, added = (
        _num(scenario.get("spread_multiplier", 1)),
        _num(scenario.get("slippage_add_points", 0)),
    )
    found = {b: _num((spreads.get(b) or {}).get("value")) for b in BUCKETS}
    values = {b: v for b, v in found.items() if v is not None and v > 0}
    slipped = _num(slip)
    if len(values) != len(BUCKETS) or slipped is None or slipped < 0:
        raise DiagnosticsError(
            "cost_model_unavailable", "a spread bucket or the slippage is not recorded"
        )
    if not (point > 0) or multiplier is None or multiplier < 1 or added is None or added < 0:
        raise DiagnosticsError(
            "cost_model_unavailable", "point, spread multiplier or slippage addition invalid"
        )
    return {
        "format": COST_BREAKDOWN_FORMAT, "reference": dict(reference), "point": point,
        "scenario": {"id": scenario.get("id"), "spread_multiplier": multiplier, "slippage_add_points": added},
        "spread_by_session": {b: round(v * point * multiplier, 10) for b, v in values.items()},
        "slippage": round((slipped + added) * point, 10),
    }  # fmt: skip


def cost_breakdown(
    rows: Iterable[Mapping[str, Any]], assumption: Mapping[str, Any]
) -> dict[str, Any]:
    """Per-trade spread and slippage of one evidence record (positive = paid, account currency).

    ``gross_before_execution`` = gross + spread + slippage: the P&L of the same trades at the modeled bid without
    spread and slippage (commission and swap are separate, already itemized). Check: every recorded stop fill must
    equal stop -/+ slippage and every target fill the target (``fill_check``, the one independent check against the
    recorded fills); a mismatch withholds the totals (``status`` inconsistent), no stop or target to check reads
    ``unchecked``. A trade without a price move has no value per lot of its own: it takes the record's median (one
    contract per record) and is counted as INFERRED (``value_per_lot``); a missing commission keeps every total that
    needs it unavailable (never estimated)."""
    spreads, slippage = dict(assumption["spread_by_session"]), float(assumption["slippage"])
    parsed: list[dict[str, Any]] = []
    for raw in rows:
        entry, exit_ = _time(raw.get("entry_time")), _time(raw.get("exit_time"))
        side = _SIDES.get(str(raw.get("side") or "").strip().lower())
        gross, volume = _num(raw.get("gross")), _num(raw.get("volume"))
        if entry is None or exit_ is None or side is None or gross is None:
            raise DiagnosticsError(
                "invalid_trade", f"trade {raw.get('trade_id')}: side, times or gross"
            )
        if entry >= PROTECTED_FROM or exit_ >= PROTECTED_FROM:
            raise DiagnosticsError(
                "protected_window", "a trade touches the protected hold-out window"
            )
        price_in, price_out = _num(raw.get("entry_price")), _num(raw.get("exit_price"))
        move = None if price_in is None or price_out is None else (price_out - price_in) * side
        per_lot = abs(gross / move) / volume if move and gross and volume else None
        parsed.append({"side": side, "entry": entry, "exit": exit_, "gross": gross, "volume": volume,
                       "per_lot": per_lot, "stop": _num(raw.get("stop")), "target": _num(raw.get("target")),
                       "exit_price": price_out, "reason": str(raw.get("exit_reason") or "unknown"),
                       "commission": _num(raw.get("commission")), "swap": _num(raw.get("swap"))})  # fmt: skip
    known = sorted(t["per_lot"] for t in parsed if t["per_lot"])
    fallback = (
        known[len(known) // 2] if known else None
    )  # one contract per record: the median value per lot
    checked = mismatched = inferred = 0
    trades, missing = [], 0
    for t in parsed:
        per_lot = t["per_lot"] or fallback
        inferred += int(not t["per_lot"] and per_lot is not None and t["volume"] is not None)
        if per_lot is None or t["volume"] is None:
            missing += 1
            continue
        if t["exit_price"] is not None and t["reason"] in ("stop", "target"):
            level = t["stop"] if t["reason"] == "stop" else t["target"]
            if level is not None:
                expected = level - t["side"] * slippage if t["reason"] == "stop" else level
                checked += 1
                mismatched += int(abs(t["exit_price"] - expected) > COST_TOLERANCE)
        value = per_lot * t["volume"]
        instant = t["entry"] if t["side"] > 0 else t["exit"]
        bucket = session_bucket(instant)
        legs = 1 if t["reason"] in _UNSLIPPED_EXITS else 2
        spread_cost, slippage_cost = spreads[bucket] * value, slippage * legs * value
        trades.append({"side": "buy" if t["side"] > 0 else "sell", "bucket": bucket, "gross": t["gross"],
                       "spread": spread_cost, "slippage": slippage_cost, "legs": legs,
                       "commission": t["commission"], "swap": t["swap"]})  # fmt: skip
    status = "inconsistent" if mismatched else ("unchecked" if not checked else "consistent")
    out: dict[str, Any] = {
        "format": COST_BREAKDOWN_FORMAT, "status": status, "notice": COST_NOTICE,
        "assumption": {k: assumption[k] for k in ("reference", "point", "scenario", "spread_by_session", "slippage")},
        "fill_check": {"checked": checked, "mismatched": mismatched, "tolerance": COST_TOLERANCE,
                       "rule": "stop fill = stop - slippage (BUY) / stop + slippage (SELL); target fill = target"},
        "trades": len(parsed), "trades_without_value": missing,
        "value_per_lot": {"from_trade_move": len(parsed) - missing - inferred, "inferred_record_median": inferred,
                          "rule": "|gross / price move| / volume; a trade without a move takes the record's median"},
    }  # fmt: skip
    if mismatched or missing:
        out["totals"] = None
        out["unavailable"] = ("the recorded fills do not match the cost model" if mismatched
                              else "a trade has no price move or volume to value its costs")  # fmt: skip
        return out

    def total(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
        gross = sum(x["gross"] for x in items)
        spread, slip = sum(x["spread"] for x in items), sum(x["slippage"] for x in items)
        before = sum(x["gross"] + x["spread"] + x["slippage"] for x in items)
        commission = (
            None
            if any(x["commission"] is None for x in items)
            else sum(x["commission"] for x in items)
        )
        swap = None if any(x["swap"] is None for x in items) else sum(x["swap"] for x in items)
        execution = None if commission is None else spread + slip + commission
        return {"trades": len(items), "gross_before_execution": round(before, 6), "spread_cost": round(spread, 6),
                "slippage_cost": round(slip, 6), "gross": round(gross, 6),
                "commission": None if commission is None else round(commission, 6),
                "swap": None if swap is None else round(swap, 6),
                "execution_cost_per_trade": round(execution / len(items), 6) if items and execution is not None
                else None,
                "execution_cost_share": round(execution / before, 6) if before > 0 and execution is not None
                else None}  # fmt: skip

    out["totals"] = total(trades)
    out["by_side"] = {s: total([x for x in trades if x["side"] == s]) for s in ("buy", "sell")
                      if any(x["side"] == s for x in trades)}  # fmt: skip
    out["by_session"] = {b: total([x for x in trades if x["bucket"] == b])
                         for b in sorted({x["bucket"] for x in trades})}  # fmt: skip
    out["limitations"] = [
        "a SELL closed at the job window boundary inside a partial bucket paid the spread of the bucket's last source "
        "bar; the derivation uses its recorded exit time (the same session bucket except across a bucket boundary)",
        "execution_cost_share = (spread + slippage + commission) / gross_before_execution, only when that is positive "
        "and every commission is recorded",
    ]
    return out
