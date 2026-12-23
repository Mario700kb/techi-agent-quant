"""WS-C: directional diagnostics ``techi-directional/1`` (NON-GATING; never part of qualification).

Answers, with numbers, the question "is the result explained by holding long in a rising market?" from a strategy's
evidence trades plus the dataset bars (read-only; nothing is stored, nothing reaches a gate, the trial ledger, a
lifecycle state or the AI generator):

* side mix and the long-only / short-only contribution (trades, gross, net, wins, share of the net);
* passive directional exposure over EXACTLY the strategy's holding intervals: for every trade the passive long move
  ``P(exit_time) - P(entry_time)`` from the dataset bars (``P(t)`` = the open of the bar starting at ``t``; inside a
  bar its open, inside a gap the next bar's open: counted as approximate), i.e. buy-and-hold and sell-and-hold over
  the same intervals;
* the drift baseline: the market drift per held minute over the strategy's active span (first entry -> last exit),
  times each trade's held minutes, signed by its side;
* the decomposition (price units; per unit exposure and volume weighted): ``strategy move = drift component + timing
  component + execution component`` where timing = the same-side passive move minus the drift component (did the
  chosen intervals beat the average drift?) and execution = the fill-based move minus the same-side passive move
  (intrabar exits, spread and slippage inside the fills);
* session attribution (``techi-regime/1`` UTC sessions) and performance per retrospective regime (``research.regimes``
  retrospective labels: diagnostics only, never a decision-time input).

Every threshold is in the frozen ``PARAMS``; the output carries its sha256 (``sha256``). Trades in the protected
window are refused; the bars come only through ``dataset_profile`` (header guard before any row is read).
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from maq_api.factory.market_research import session_bucket
from maq_api.research import evidence, regimes
from maq_api.research.dataset_profile import Loaded
from maq_api.research.jobs import PROTECTED_FROM
from maq_markets.sessions import NEW_YORK

FORMAT: Final = "techi-directional/1"
PARAMS: Final[Mapping[str, Any]] = {
    "format": FORMAT,
    "price_reference": "open of the bar starting at the instant (inside a bar: its open; inside a gap: the next "
                       "bar's open)",
    "drift_reference": "trade_span: P(last exit) - P(first entry) per calendar minute between them",
    "primary_basis": "volume_weighted when every trade has a positive volume, else unit_exposure",
    "largely_explained_min_share": 0.5,
    "partly_explained_min_share": 0.2,
    "verdicts": ["no_positive_result", "largely_explained_by_directional_drift",
                 "partly_explained_by_directional_drift", "not_explained_by_directional_drift"],
}  # fmt: skip
PARAMS_SHA256: Final = hashlib.sha256(
    json.dumps(PARAMS, sort_keys=True, separators=(",", ":")).encode()
).hexdigest()
LABEL: Final = {
    "diagnostic": True,
    "gating": False,
    "qualification": "never part of qualification: G1-G5, DSR 0.95, benchmarks, N_sel / N_raw are unchanged",
    "generator_visible": False,
}
SIDES: Final = {"buy": 1, "long": 1, "sell": -1, "short": -1}


class DirectionalRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


# ---------------------------------------------------------------------------- evidence input
@dataclass(frozen=True)
class Trades:
    rows: list[dict[str, Any]]
    kind: str  # bundle | result | trades_csv
    dataset_sha256: str | None
    reference: str  # evidence_id, trades_sha256 or the sha256 of the CSV


def read_evidence(data: bytes) -> Trades:
    """A ``techi-research-evidence/1`` bundle (ZIP: its manifest and trades.csv are checked against each other), a
    ``techi-research-result`` JSON (``trade_list`` checked against ``trades_sha256``) or a bare trades.csv."""
    try:
        if data[:2] == b"PK":
            files = evidence._read_zip(data)
            if evidence.MANIFEST not in files or evidence.TRADES not in files:
                raise DirectionalRefused(
                    "invalid_evidence", "the bundle has no evidence.json or trades.csv"
                )
            raw = json.loads(files[evidence.MANIFEST])
            if raw.get("evidence_id") != evidence._seal(raw)["evidence_id"]:
                raise DirectionalRefused("tampered", "the manifest does not match its evidence_id")
            listed = (raw.get("files") or {}).get(evidence.TRADES) or {}
            if listed.get("sha256") != evidence.sha256(files[evidence.TRADES]):
                raise DirectionalRefused("tampered", "trades.csv does not match the manifest")
            rows: list[dict[str, Any]] = list(evidence.read_trades(files[evidence.TRADES]))
            return Trades(
                rows, "bundle", (raw.get("dataset") or {}).get("sha256"), str(raw["evidence_id"])
            )
        if data.lstrip()[:1] == b"{":
            result = json.loads(data)
            trades = list(result.get("trade_list") or [])
            if result.get("trades_sha256") != evidence.sha256(evidence.canonical(trades)):
                raise DirectionalRefused("tampered", "trade_list does not match trades_sha256")
            dataset = result.get("dataset")
            return Trades(trades, "result", dataset if isinstance(dataset, str) else None,
                          str(result["trades_sha256"]))  # fmt: skip
        return Trades(list(evidence.read_trades(data)), "trades_csv", None, evidence.sha256(data))
    except evidence.EvidenceError as error:
        raise DirectionalRefused(error.code, str(error)) from error
    except (ValueError, KeyError, UnicodeDecodeError, csv.Error) as error:
        if isinstance(error, DirectionalRefused):
            raise
        raise DirectionalRefused("invalid_evidence", str(error)[:200]) from error


def _time(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _num(value: Any) -> float | None:
    return None if value in (None, "") else float(value)


# ---------------------------------------------------------------------------- computation
@dataclass(frozen=True)
class _Trade:
    side: int
    entry: datetime
    exit: datetime
    move: float  # fill-based, price units, signed by the side
    passive_long: float
    minutes: float
    volume: float | None
    gross: float
    net: float
    entry_bar: int
    approximate: bool


class _Prices:
    def __init__(self, loaded: Loaded) -> None:
        assert loaded.utc is not None
        self.utc = loaded.utc
        self.open = loaded.export.open
        self.step = timedelta(minutes=loaded.export.timeframe_minutes)

    def at(self, when: datetime) -> tuple[int, float, bool] | None:
        """(bar index, price, approximate) at ``when``; None outside the bars."""
        i = bisect.bisect_right(self.utc, when) - 1
        if i < 0:
            return None
        if self.utc[i] == when:
            return i, self.open[i], False
        if when < self.utc[i] + self.step:
            return i, self.open[i], True
        if i + 1 < len(self.utc):
            return i + 1, self.open[i + 1], True
        return None


def _trades(rows: Sequence[Mapping[str, Any]], prices: _Prices) -> tuple[list[_Trade], int]:
    out: list[_Trade] = []
    outside = 0
    for row in rows:
        side = SIDES.get(str(row.get("side", "")).lower())
        if side is None or not row.get("exit_time"):
            raise DirectionalRefused(
                "invalid_trade", f"trade {row.get('trade_id')}: side and exit_time are required"
            )
        entry, exit_ = _time(row["entry_time"]), _time(row["exit_time"])
        if entry >= PROTECTED_FROM or exit_ >= PROTECTED_FROM:
            raise DirectionalRefused(
                "holdout_refused", f"trade {row.get('trade_id')} lies in the protected window"
            )
        a, b = prices.at(entry), prices.at(exit_)
        if a is None or b is None:
            outside += 1
            continue
        ep, xp = _num(row.get("entry_price")), _num(row.get("exit_price"))
        if ep is None or xp is None:
            raise DirectionalRefused(
                "invalid_trade", f"trade {row.get('trade_id')}: prices are required"
            )
        volume = _num(row.get("volume"))
        out.append(_Trade(side=side, entry=entry, exit=exit_, move=side * (xp - ep), passive_long=b[1] - a[1],
                          minutes=(exit_ - entry).total_seconds() / 60, volume=volume,
                          gross=_num(row.get("gross")) or 0.0, net=_num(row.get("net")) or 0.0,
                          entry_bar=a[0], approximate=a[2] or b[2]))  # fmt: skip
    return out, outside


def _r(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(value, digits)


def _share(part: float, whole: float) -> float | None:
    return _r(part / whole) if whole else None


def _decompose(trades: Sequence[_Trade], drift: float, weight: str) -> dict[str, Any]:
    def w(t: _Trade) -> float:
        return 1.0 if weight == "unit_exposure" else (t.volume or 0.0)

    move = sum(w(t) * t.move for t in trades)
    same = sum(w(t) * t.side * t.passive_long for t in trades)
    drift_c = sum(w(t) * t.side * drift * t.minutes for t in trades)
    long_hold = sum(w(t) * t.passive_long for t in trades)
    return {"basis": weight, "strategy_move": _r(move), "same_side_passive": _r(same),
            "buy_and_hold_over_intervals": _r(long_hold), "sell_and_hold_over_intervals": _r(-long_hold),
            "drift_component": _r(drift_c), "timing_component": _r(same - drift_c),
            "execution_component": _r(move - same), "excess_over_drift": _r(move - drift_c),
            "excess_over_same_side_passive": _r(move - same),
            "drift_share_of_strategy_move": _share(drift_c, move) if move > 0 else None}  # fmt: skip


def _group(
    trades: Sequence[_Trade], key: Any, order: Sequence[str], drift: float
) -> dict[str, Any]:
    total_net = sum(t.net for t in trades)
    out: dict[str, Any] = {}
    for name in order:
        part = [t for t in trades if key(t) == name]
        net = sum(t.net for t in part)
        out[name] = {"trades": len(part), "buy_trades": sum(t.side > 0 for t in part),
                     "net": _r(net), "gross": _r(sum(t.gross for t in part)),
                     "win_rate": _r(sum(t.net > 0 for t in part) / len(part)) if part else None,
                     "share_of_net": _share(net, total_net),
                     "strategy_move": _r(sum(t.move for t in part)),
                     "same_side_passive": _r(sum(t.side * t.passive_long for t in part)),
                     "drift_component": _r(sum(t.side * drift * t.minutes for t in part))}  # fmt: skip
    return out


def _verdict(move: float, share: float | None) -> str:
    if move <= 0:
        return "no_positive_result"
    if share is not None and share >= PARAMS["largely_explained_min_share"]:
        return "largely_explained_by_directional_drift"
    if share is not None and share >= PARAMS["partly_explained_min_share"]:
        return "partly_explained_by_directional_drift"
    return "not_explained_by_directional_drift"


def _value_per_price_unit(meta: Mapping[str, str]) -> float | None:
    try:
        tick_value, tick_size = float(meta["tick_value"]), float(meta["tick_size"])
    except (KeyError, ValueError):
        return None
    return tick_value / tick_size if tick_size > 0 else None


def diagnose(
    source: Trades, loaded: Loaded, *, allow_other_dataset: bool = False
) -> dict[str, Any]:
    if loaded.utc is None:
        raise DirectionalRefused(
            "clock_unverified", "MT5 bars need a VERIFIED --timezone-rule: trade times are UTC"
        )
    match = source.dataset_sha256 is None or source.dataset_sha256 == loaded.export.sha256
    if not match and not allow_other_dataset:
        raise DirectionalRefused("dataset_mismatch", f"the evidence names dataset {source.dataset_sha256}, the bars "
                                                     f"are {loaded.export.sha256}")  # fmt: skip
    prices = _Prices(loaded)
    trades, outside = _trades(source.rows, prices)
    if not trades:
        raise DirectionalRefused("no_overlap", "no evidence trade lies inside the bars")
    trades.sort(key=lambda t: (t.entry, t.exit))
    first = prices.at(min(t.entry for t in trades))
    last = prices.at(max(t.exit for t in trades))
    assert first is not None and last is not None
    span_start, span_end = min(t.entry for t in trades), max(t.exit for t in trades)
    span_minutes = (span_end - span_start).total_seconds() / 60
    drift = (last[1] - first[1]) / span_minutes if span_minutes > 0 else 0.0
    whole_minutes = (prices.utc[-1] - prices.utc[0]).total_seconds() / 60
    whole_drift = (
        (loaded.export.close[-1] - loaded.export.open[0]) / whole_minutes if whole_minutes else 0.0
    )
    volume_ok = all(t.volume is not None and t.volume > 0 for t in trades)
    basis = "volume_weighted" if volume_ok else "unit_exposure"
    unit = _decompose(trades, drift, "unit_exposure")
    weighted = _decompose(trades, drift, "volume_weighted") if volume_ok else None
    primary = weighted if weighted is not None else unit
    value = _value_per_price_unit(loaded.export.meta)
    money = None
    if weighted is not None and value is not None:
        drift_money = (weighted["drift_component"] or 0.0) * value
        money = {"value_per_price_unit_per_lot": _r(value), "source": "dataset header tick_value / tick_size",
                 "drift_component": _r(drift_money), "gross": _r(sum(t.gross for t in trades)),
                 "net": _r(sum(t.net for t in trades)),
                 "gross_excess_over_drift": _r(sum(t.gross for t in trades) - drift_money),
                 "net_excess_over_drift": _r(sum(t.net for t in trades) - drift_money)}  # fmt: skip
    share = primary["drift_share_of_strategy_move"]
    verdict = _verdict(primary["strategy_move"] or 0.0, share)
    buys = [t for t in trades if t.side > 0]
    held = sum(t.minutes for t in trades)
    long_share = len(buys) / len(trades)
    long_minutes = _share(sum(t.minutes for t in buys), held)
    rising = last[1] > first[1]
    try:
        retro = regimes.retrospective_labels(loaded.bars())
    except regimes.RegimeError as error:
        raise DirectionalRefused("invalid_bars", str(error)) from error
    sessions = regimes.SESSIONS[:-1]
    answer = {
        "question": "is the result explained by holding long in a rising market?",
        "verdict": verdict, "basis": basis,
        "long_share_of_trades": _r(long_share), "long_share_of_held_minutes": long_minutes,
        "market_rising_over_trade_span": rising,
        "market_move_over_trade_span": _r(last[1] - first[1]),
        "market_return_over_trade_span": _r((last[1] - first[1]) / first[1]) if first[1] else None,
        "strategy_move": primary["strategy_move"], "drift_component": primary["drift_component"],
        "drift_share_of_strategy_move": share, "timing_component": primary["timing_component"],
        "execution_component": primary["execution_component"], "excess_over_drift": primary["excess_over_drift"],
        "text": (f"{verdict}: {basis} strategy move {primary['strategy_move']} price units, of which the directional "
                 f"drift explains {primary['drift_component']} (share {share}); timing over the drift "
                 f"{primary['timing_component']}, execution {primary['execution_component']}; long trades "
                 f"{round(long_share * 100, 2)} % of trades, market {'rising' if rising else 'not rising'} "
                 f"({_r(last[1] - first[1])}) over the trade span"),
    }  # fmt: skip
    body: dict[str, Any] = {
        "format": FORMAT, "params_sha256": PARAMS_SHA256, **LABEL,
        "evidence": {"kind": source.kind, "reference": source.reference, "dataset_sha256": source.dataset_sha256,
                     "trades": len(source.rows), "trades_used": len(trades), "trades_outside_bars": outside,
                     "trades_with_approximate_prices": sum(t.approximate for t in trades)},
        "bars": {"sha256": loaded.export.sha256, "dataset_match": match, "rule": loaded.rule,
                 "time_status": loaded.time_status, "first_utc": prices.utc[0].isoformat(),
                 "last_utc": prices.utc[-1].isoformat()},
        "trade_span": {"first_entry": span_start.isoformat(), "last_exit": span_end.isoformat(),
                       "drift_per_minute": _r(drift, 10), "drift_per_minute_whole_bars": _r(whole_drift, 10)},
        "answer": answer,
        "side_mix": {name: {"trades": n, "share": _r(n / len(trades))}
                     for name, n in (("buy", len(buys)), ("sell", len(trades) - len(buys)))},
        "by_side": _group(trades, lambda t: "buy" if t.side > 0 else "sell", ("buy", "sell"), drift),
        "decomposition": {"unit_exposure": unit, "volume_weighted": weighted, "money": money},
        "sessions": _group(trades, lambda t: regimes.session_of(t.entry), sessions, drift),
        "retrospective_regimes": {
            "retrospective": True, "decision_time_input": False,
            "regime_params_sha256": regimes.PARAMS_SHA256, "at": "the entry bar's label",
            "market": _group(trades, lambda t: retro.market[t.entry_bar], regimes.MARKET_LABELS, drift),
            "volatility": _group(trades, lambda t: retro.volatility[t.entry_bar], regimes.VOLATILITY_LABELS, drift),
            "volatility_change": _group(trades, lambda t: retro.volatility_change[t.entry_bar],
                                        regimes.CHANGE_LABELS, drift),
            "bars_share": {"market": regimes.distribution(retro.market, regimes.MARKET_LABELS)},
        },
    }  # fmt: skip
    body["sha256"] = regimes.sha256(body)
    return body


def summary_lines(d: dict[str, Any]) -> list[str]:
    a = d["answer"]
    lines = [f"{FORMAT} (DIAGNOSTIC, non-gating, never qualification)  evidence {d['evidence']['reference']}",
             f"trades {d['evidence']['trades_used']} used / {d['evidence']['trades']}  "
             f"buy {d['side_mix']['buy']['share']} sell {d['side_mix']['sell']['share']}",
             a["text"]]  # fmt: skip
    for side, v in d["by_side"].items():
        lines.append(
            f"{side}: trades {v['trades']} net {v['net']} share_of_net {v['share_of_net']}"
        )
    for name, v in d["retrospective_regimes"]["market"].items():
        lines.append(f"regime {name}: trades {v['trades']} net {v['net']} win_rate {v['win_rate']}")
    lines.append(f"sha256 {d['sha256']}")
    return lines


# ---------------------------------------------------------------------------- the learning view (on read, no bars)
# ``techi-market-adjusted/1``: the same drift separation from the RECORDED fills of one evidence record, for the
# learning monitor, which holds the trades but no bars. Beside it stands the comparison the evidence already carries:
# the median of the random strategies with the same trade count, side mix, holding times, volumes and costs
# (``protocol.benchmark``). Nothing is stored or re-run; the record, its metrics and its lessons are never changed.
MARKET_FORMAT: Final = "techi-market-adjusted/1"
OPEN_MINUTES_A_DAY: Final = 23 * 60
MARKET_LIMITATIONS: Final = (
    "the market reference is the record's own first entry and last exit fill (spread and slippage included), not a bar",
    "the drift is spread evenly over the hours the market is open (Sunday 18:00 to Friday 17:00 New York without the "
    "daily hour from 17:00); holidays count as open",
    "one straight line over the whole span: a market that rose and fell inside it is not separated",
    "a development observation, never evidence of an edge and never a gate",
)


def _open_minutes(when: datetime) -> float:
    """Open-market minutes from a fixed Monday to ``when`` (differences count; O(1)). ``techi-directional/1`` keeps its
    calendar minutes; here they would leave a third of the drift to nights and weekends an intraday strategy never
    holds, and flatter it. In New York time + 6 h a session day opens at 00:00, closes at 23:00, Monday to Friday."""
    local = when.astimezone(NEW_YORK).replace(tzinfo=None) + timedelta(hours=6)
    weeks, day = divmod((local.date() - date(2001, 1, 1)).days, 7)  # 2001-01-01: a Monday
    minute = local.hour * 60 + local.minute + local.second / 60
    today = min(minute, OPEN_MINUTES_A_DAY) if day < 5 else 0.0
    return (weeks * 5 + min(day, 5)) * OPEN_MINUTES_A_DAY + today


def _unavailable(reason: str) -> dict[str, Any]:
    return {"format": MARKET_FORMAT, **LABEL, "status": "unavailable", "reason": reason}


def from_fills(rows: Sequence[Mapping[str, Any]], *, benchmark_median: float | None = None, bar_minutes: int = 0,
               min_trades: int = 30) -> dict[str, Any]:  # fmt: skip
    """``techi-market-adjusted/1`` of one record's trade rows, in account currency (missing data: ``unavailable``).

    Per trade: market part = side x drift per open-market minute x open minutes held x volume x value per price unit; strategy part =
    gross - market part; net = market part + strategy part - commission + swap. The value per price unit is the
    record's own (median of gross / (price move x volume); one contract per record)."""
    parsed: list[tuple[int, datetime, datetime, float, float, float, float, float]] = []
    for row in rows:
        side = SIDES.get(str(row.get("side", "")).lower())
        values = [_num(row.get(k)) for k in ("entry_price", "exit_price", "volume", "gross", "net")]
        if side is None or not row.get("entry_time") or not row.get("exit_time") or None in values:
            return _unavailable("a trade has no side, time, price, volume, gross or net")
        entry, exit_ = _time(row["entry_time"]), _time(row["exit_time"])
        if entry >= PROTECTED_FROM or exit_ >= PROTECTED_FROM:
            return _unavailable("a trade lies in the protected window")
        ep, xp, volume, gross, net = (float(v) for v in values if v is not None)
        if volume <= 0 or exit_ < entry:
            return _unavailable("a trade has no positive volume or ends before it starts")
        parsed.append((side, entry, exit_, ep, xp, volume, gross, net))
    if len(parsed) < 2:
        return _unavailable("fewer than two trades")
    per_unit = sorted(g / (s * (xp - ep) * v) for s, _, _, ep, xp, v, g, _ in parsed if xp != ep and g)
    first, last = min(parsed, key=lambda t: t[1]), max(parsed, key=lambda t: t[2])
    span = _open_minutes(last[2]) - _open_minutes(first[1])
    if not per_unit or per_unit[len(per_unit) // 2] <= 0 or span <= 0:
        return _unavailable("no trade gives a value per price unit, or the trades span no time")
    value, drift = per_unit[len(per_unit) // 2], (last[4] - first[3]) / span

    def part(trades: Sequence[tuple[int, datetime, datetime, float, float, float, float, float]]) -> dict[str, Any]:
        market = sum(s * drift * (_open_minutes(x) - _open_minutes(e)) * v * value for s, e, x, _, _, v, _, _ in trades)
        gross, net, n = sum(t[6] for t in trades), sum(t[7] for t in trades), len(trades)
        own = [t[7] - t[0] * drift * (_open_minutes(t[2]) - _open_minutes(t[1])) * t[5] * value for t in trades]
        mean = sum(own) / n if n else 0.0
        error = math.sqrt(sum((x - mean) ** 2 for x in own) / (n - 1) / n) if n > 1 else None
        return {"trades": n, "sufficient": n >= min_trades, "gross": _r(gross, 2), "net": _r(net, 2),
                "market_part": _r(market, 2), "strategy_part": _r(gross - market, 2),
                "net_without_market": _r(net - market, 2),
                "net_without_market_per_trade": _r((net - market) / n, 4) if n else None,
                # trades of one strategy overlap and cluster: the true error is larger, never smaller
                "standard_error": _r(error, 4),
                "market_share_of_gross": _share(market, gross) if gross > 0 else None}  # fmt: skip

    whole = part(parsed)
    sides = {name: part([t for t in parsed if t[0] == sign]) for name, sign in (("buy", 1), ("sell", -1))}
    sessions = {name: part([t for t in parsed if session_bucket(t[1]) == name])
                for name in sorted({session_bucket(t[1]) for t in parsed})}  # fmt: skip
    # the random strategies draw side, holding time and volume independently of each other; a strategy that holds its
    # longs longer (or larger) than its shorts has more of the market in it than they do. The difference is exact
    # under the same straight line and moves their median to the strategy's own exposure, trade by trade
    count = len(parsed)
    # a random strategy holds at least one bar, also where this one left within its entry bar
    held = [max(_open_minutes(t[2]) - _open_minutes(t[1]), bar_minutes) for t in parsed]
    unpaired = (drift * value * sum(t[0] for t in parsed) * (sum(held) / count) * (sum(t[5] for t in parsed) / count))
    pairing = (whole["gross"] - whole["strategy_part"]) - unpaired
    benchmark = {"available": False} if benchmark_median is None else {
        "available": True, "format": "techi-random-benchmark/1", "statistic": "median",
        "matched": ["trade count", "side", "holding time", "volume", "costs"],
        "median_net": _r(float(benchmark_median), 2), "exposure_correction": _r(pairing, 2),
        "matched_net": _r(float(benchmark_median) + pairing, 2),
        "net_above_benchmark": _r(sum(t[7] for t in parsed) - float(benchmark_median) - pairing, 2)}  # fmt: skip
    return {"format": MARKET_FORMAT, **LABEL, "status": "available", "sufficient": len(parsed) >= min_trades,
            "market_move": _r(last[4] - first[3], 2), "verdict": _verdict(whole["gross"], whole["market_share_of_gross"]),
            "whole": whole, "by_side": sides, "by_session": sessions,
            # a side whose profit disappears without the market's own move: no reason to trade that side only
            "sides_carried_by_market": [k for k, v in sides.items() if v["net"] > 0 >= v["net_without_market"]],
            "benchmark": benchmark, "limitations": list(MARKET_LIMITATIONS)}  # fmt: skip


def market_summary(versions: Mapping[str, tuple[str, Mapping[str, Any]]]) -> dict[str, Any]:
    """Per timeframe, over the gating development record of each version (``version -> (timeframe, from_fills)``):
    how many are profitable, still are without the market's move, and beat the matched random strategies."""
    out: dict[str, dict[str, int]] = {}
    for timeframe, view in versions.values():
        row = out.setdefault(timeframe, {"versions": 0, "unavailable": 0, "small_sample": 0, "net_positive": 0,
                                         "net_positive_without_market": 0, "compared": 0, "above_benchmark": 0,
                                         "net_positive_and_both": 0})  # fmt: skip
        row["versions"] += 1
        if view.get("status") != "available":
            row["unavailable"] += 1
            continue
        if not view["sufficient"]:
            row["small_sample"] += 1
            continue
        positive, without = view["whole"]["net"] > 0, view["whole"]["net_without_market"] > 0
        compared = bool(view["benchmark"]["available"])
        above = compared and view["benchmark"]["net_above_benchmark"] > 0
        for key, hit in (("net_positive", positive), ("net_positive_without_market", without), ("compared", compared),
                         ("above_benchmark", above), ("net_positive_and_both", positive and without and above)):  # fmt: skip
            row[key] += int(hit)
    return {"format": MARKET_FORMAT, **LABEL, "timeframes": dict(sorted(out.items())),
            "limitations": list(MARKET_LIMITATIONS)}  # fmt: skip
