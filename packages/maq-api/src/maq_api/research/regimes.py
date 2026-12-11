"""WS-C: market regime classification ``techi-regime/1`` (two strictly separated kinds, pure, no I/O).

* **Decision-time (causal) features** (``causal_features``): computed for bar ``t`` from bars ``0..t`` only, so that a
  strategy could use them later: trend direction (EMA slope in ATR units) and strength (Wilder ADX / DI), range versus
  trend (Kaufman efficiency ratio), the volatility percentile of the normalized ATR against a STRICTLY trailing window,
  and the UTC trading session. Appending bars never changes an earlier value (the look-ahead test pins this).
* **Retrospective diagnostic labels** (``retrospective_labels``): may use the WHOLE period (centered windows and
  whole-sample quantiles): bull / bear / sideways segments (rolling return and drawdown), high / normal / low
  volatility days, volatility expansion / contraction. They are labelled ``retrospective: true`` and are NEVER a
  decision-time input: ``decision_inputs`` refuses them (``retrospective_not_decision_time``).

Every threshold lives in ONE frozen constant ``PARAMS`` (its sha256 is in every output); a change is a new format
version. Bars are taken in sequence: gaps are never filled. Outputs are deterministic (floats rounded to 10 decimals
before hashing); ``sha256`` is the sha256 of the canonical JSON of the output without that key.

Nothing here reads files, the hold-out or the database; nothing here is a gate, a qualification input or an AI
generator input (the outputs are diagnostics; ``research.firewall`` is unchanged).
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Final, Literal

from maq_markets.sessions import session_date

FORMAT: Final = "techi-regime/1"
#: The frozen parameters of ``techi-regime/1``. Never edit in place: a change is ``techi-regime/2``.
PARAMS: Final[Mapping[str, Any]] = {
    "format": FORMAT,
    "causal": {
        "ema_period": 50,
        "ema_slope_bars": 10,
        "slope_threshold_atr": 0.5,
        "atr_period": 14,
        "adx_period": 14,
        "adx_trend_min": 25.0,
        "adx_range_max": 20.0,
        "efficiency_bars": 20,
        "efficiency_trending_min": 0.3,
        "volatility_measure": "atr / close (Wilder ATR)",
        "volatility_window_bars": 500,
        "volatility_min_history_bars": 100,
        "volatility_low_below": 1 / 3,
        "volatility_high_above": 2 / 3,
        "percentile": "share of the strictly trailing window below the current value (ties count one half)",
        "session_clock": "UTC hour of the bar open",
        "sessions": [["asia", 0, 7], ["london", 7, 12], ["overlap_london_new_york", 12, 16],
                     ["new_york", 16, 21], ["late", 21, 24]],
        "trend_state": "trend_up: adx >= adx_trend_min, slope >= +threshold, +DI > -DI; trend_down mirrored; "
                       "range: adx < adx_range_max; otherwise transition; warmup until every input is defined",
    },
    "retrospective": {
        "day": "trading session day (maq_markets.sessions xau-session-17ny/1, 17:00 New York) when the clock is "
               "UTC; the broker server date when the clock is unverified",
        "market_half_window_days": 10,
        "bull_return_min": 0.03,
        "bear_return_max": -0.03,
        "bear_drawdown_min": 0.06,
        "min_segment_days": 5,
        "market_rule": "centered window of +-half_window days (clipped at the data ends): return = last close / "
                       "first open - 1, drawdown = largest peak-to-trough of the daily closes; bear: return <= "
                       "bear_return_max or (drawdown >= bear_drawdown_min and return < 0); bull: return >= "
                       "bull_return_min; else sideways; runs shorter than min_segment_days take the preceding "
                       "run's label (the first run the following one's)",
        "volatility_measure": "daily range (high - low) / close",
        "volatility_low_quantile": 1 / 3,
        "volatility_high_quantile": 2 / 3,
        "change_window_days": 10,
        "expansion_ratio_min": 1.25,
        "contraction_ratio_max": 0.8,
        "change_rule": "mean daily range of the next change_window_days (day included) / mean of the previous "
                       "change_window_days; undetermined where either window is incomplete",
    },
}  # fmt: skip
PARAMS_SHA256: Final = hashlib.sha256(
    json.dumps(PARAMS, sort_keys=True, separators=(",", ":")).encode()
).hexdigest()

TREND_STATES: Final = ("trend_up", "trend_down", "range", "transition", "warmup")
STRUCTURES: Final = ("trending", "ranging", "warmup")
VOL_STATES: Final = ("low", "normal", "high", "warmup")
SESSIONS: Final = (*(s[0] for s in PARAMS["causal"]["sessions"]), "unavailable")
MARKET_LABELS: Final = ("bull", "bear", "sideways")
VOLATILITY_LABELS: Final = ("low", "normal", "high")
CHANGE_LABELS: Final = ("expansion", "contraction", "stable", "undetermined")
Clock = Literal["utc", "server_unverified"]


class RegimeError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Bars:
    """OHLC bars in time order. ``time`` is UTC (aware) when ``clock == "utc"``, else the broker server clock (naive,
    unverified rule): sessions are then unavailable and days are server dates."""

    time: Sequence[datetime]
    open: Sequence[float]
    high: Sequence[float]
    low: Sequence[float]
    close: Sequence[float]
    clock: Clock = "utc"

    def __post_init__(self) -> None:
        n = len(self.time)
        if not n or any(len(s) != n for s in (self.open, self.high, self.low, self.close)):
            raise RegimeError(
                "invalid_bars", "bars need equally long, non-empty time and OHLC series"
            )
        if any(b <= a for a, b in zip(self.time, self.time[1:], strict=False)):
            raise RegimeError("invalid_bars", "bar times must increase strictly")

    def __len__(self) -> int:
        return len(self.time)


# ---------------------------------------------------------------------------- decision-time (causal)
@dataclass(frozen=True)
class CausalFeatures:
    """Per-bar decision-time features: value ``i`` depends on bars ``0..i`` only."""

    ema_slope_atr: list[float | None]
    adx: list[float | None]
    plus_di: list[float | None]
    minus_di: list[float | None]
    efficiency: list[float | None]
    volatility_percentile: list[float | None]
    trend_state: list[str]
    structure: list[str]
    volatility_state: list[str]
    session: list[str]
    retrospective: Literal[False] = False
    decision_time: Literal[True] = True


def _ema(values: Sequence[float], period: int) -> list[float]:
    alpha = 2.0 / (period + 1)
    out: list[float] = []
    level = values[0]
    for v in values:
        level = level + alpha * (v - level)
        out.append(level)
    return out


def _wilder_atr_adx(bars: Bars, atr_p: int, adx_p: int) -> tuple[list[float | None], ...]:
    n = len(bars)
    tr: list[float] = []
    pdm: list[float] = []
    mdm: list[float] = []
    for i in range(n):
        h, lo = bars.high[i], bars.low[i]
        if i == 0:
            tr.append(h - lo)
            pdm.append(0.0)
            mdm.append(0.0)
            continue
        pc = bars.close[i - 1]
        tr.append(max(h - lo, abs(h - pc), abs(lo - pc)))
        up, down = h - bars.high[i - 1], bars.low[i - 1] - lo
        pdm.append(up if up > down and up > 0 else 0.0)
        mdm.append(down if down > up and down > 0 else 0.0)
    atr: list[float | None] = [None] * n
    level: float | None = None
    for i in range(n):
        if i == atr_p - 1:
            level = sum(tr[:atr_p]) / atr_p
        elif level is not None:
            level = (level * (atr_p - 1) + tr[i]) / atr_p
        atr[i] = level
    plus: list[float | None] = [None] * n
    minus: list[float | None] = [None] * n
    adx: list[float | None] = [None] * n
    s_tr = s_p = s_m = 0.0
    dx_seen: list[float] = []
    adx_level: float | None = None
    for i in range(1, n):
        if i <= adx_p:
            s_tr += tr[i]
            s_p += pdm[i]
            s_m += mdm[i]
            if i < adx_p:
                continue
        else:
            s_tr = s_tr - s_tr / adx_p + tr[i]
            s_p = s_p - s_p / adx_p + pdm[i]
            s_m = s_m - s_m / adx_p + mdm[i]
        p_di = 100.0 * s_p / s_tr if s_tr > 0 else 0.0
        m_di = 100.0 * s_m / s_tr if s_tr > 0 else 0.0
        plus[i], minus[i] = p_di, m_di
        total = p_di + m_di
        dx = 100.0 * abs(p_di - m_di) / total if total > 0 else 0.0
        if adx_level is None:
            dx_seen.append(dx)
            if len(dx_seen) == adx_p:
                adx_level = sum(dx_seen) / adx_p
        else:
            adx_level = (adx_level * (adx_p - 1) + dx) / adx_p
        adx[i] = adx_level
    return atr, plus, minus, adx


def session_of(utc: datetime) -> str:
    """The ``techi-regime/1`` session of a UTC instant (fixed UTC hours, no DST shift)."""
    hour = utc.astimezone(UTC).hour
    for name, lo, hi in PARAMS["causal"]["sessions"]:
        if lo <= hour < hi:
            return str(name)
    raise RegimeError("invalid_time", str(utc))  # pragma: no cover - the table covers 0..24


def causal_features(bars: Bars) -> CausalFeatures:
    p = PARAMS["causal"]
    n = len(bars)
    close = list(bars.close)
    ema = _ema(close, p["ema_period"])
    atr, plus, minus, adx = _wilder_atr_adx(bars, p["atr_period"], p["adx_period"])
    k, eff_n, window = p["ema_slope_bars"], p["efficiency_bars"], p["volatility_window_bars"]
    slope: list[float | None] = [None] * n
    efficiency: list[float | None] = [None] * n
    pct: list[float | None] = [None] * n
    trend: list[str] = []
    structure: list[str] = []
    vol_state: list[str] = []
    sessions: list[str] = []
    trailing: list[float] = []  # sorted normalized ATR of the strictly trailing window
    history: list[float] = []  # the same values in time order
    path = 0.0
    moves = [0.0] + [abs(close[i] - close[i - 1]) for i in range(1, n)]
    for i in range(n):
        a = atr[i]
        if i >= max(k, p["ema_period"] - 1) and a is not None and a > 0:
            slope[i] = (ema[i] - ema[i - k]) / a
        path += moves[i]
        if i > eff_n:
            path -= moves[i - eff_n]
        if i >= eff_n:
            efficiency[i] = abs(close[i] - close[i - eff_n]) / path if path > 0 else 0.0
        if a is not None and close[i] > 0:
            value = a / close[i]
            if len(trailing) >= p["volatility_min_history_bars"]:
                below = bisect.bisect_left(trailing, value)
                ties = bisect.bisect_right(trailing, value) - below
                pct[i] = (below + 0.5 * ties) / len(trailing)
            bisect.insort(trailing, value)
            history.append(value)
            if len(history) > window:
                old = history[-window - 1]
                del trailing[bisect.bisect_left(trailing, old)]
        s, d = slope[i], adx[i]
        if s is None or d is None or plus[i] is None or minus[i] is None:
            trend.append("warmup")
        elif (
            d >= p["adx_trend_min"]
            and s >= p["slope_threshold_atr"]
            and (plus[i] or 0) > (minus[i] or 0)
        ):
            trend.append("trend_up")
        elif (
            d >= p["adx_trend_min"]
            and s <= -p["slope_threshold_atr"]
            and (minus[i] or 0) > (plus[i] or 0)
        ):
            trend.append("trend_down")
        elif d < p["adx_range_max"]:
            trend.append("range")
        else:
            trend.append("transition")
        e = efficiency[i]
        structure.append(
            "warmup"
            if e is None
            else "trending"
            if e >= p["efficiency_trending_min"]
            else "ranging"
        )
        q = pct[i]
        vol_state.append("warmup" if q is None else "low" if q < p["volatility_low_below"]
                         else "high" if q > p["volatility_high_above"] else "normal")  # fmt: skip
        sessions.append(session_of(bars.time[i]) if bars.clock == "utc" else "unavailable")
    return CausalFeatures(ema_slope_atr=slope, adx=adx, plus_di=plus, minus_di=minus, efficiency=efficiency,
                          volatility_percentile=pct, trend_state=trend, structure=structure,
                          volatility_state=vol_state, session=sessions)  # fmt: skip


def decision_inputs(features: object) -> CausalFeatures:
    """The ONLY accessor a decision-time consumer may use: refuses anything retrospective (fail closed)."""
    if (
        not isinstance(features, CausalFeatures)
        or getattr(features, "retrospective", True) is not False
    ):
        raise RegimeError("retrospective_not_decision_time",
                          "only techi-regime/1 causal features are decision-time inputs")  # fmt: skip
    return features


# ---------------------------------------------------------------------------- retrospective (diagnostic)
@dataclass(frozen=True)
class Day:
    day: date
    first: int
    last: int
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class RetrospectiveLabels:
    """Per-bar labels that may use the whole period: diagnostics only, never decision-time inputs."""

    market: list[str]
    volatility: list[str]
    volatility_change: list[str]
    days: list[Day]
    day_market: list[str]
    day_volatility: list[str]
    day_change: list[str]
    segments: list[dict[str, Any]]
    thresholds: dict[str, float]
    retrospective: Literal[True] = True
    decision_time_input: Literal[False] = False
    extra: dict[str, Any] = field(default_factory=dict)


def day_key(when: datetime, clock: Clock) -> date:
    return session_date(when) if clock == "utc" else when.date()


def days_of(bars: Bars) -> list[Day]:
    out: list[Day] = []
    start = 0
    keys = [day_key(t, bars.clock) for t in bars.time]
    for i in range(1, len(bars) + 1):
        if i == len(bars) or keys[i] != keys[start]:
            out.append(Day(keys[start], start, i - 1, bars.open[start], max(bars.high[start:i]),
                           min(bars.low[start:i]), bars.close[i - 1]))  # fmt: skip
            start = i
    return out


def _market_day(days: list[Day], j: int, p: Mapping[str, Any]) -> tuple[str, float, float]:
    h = p["market_half_window_days"]
    lo, hi = max(0, j - h), min(len(days) - 1, j + h)
    first_open = days[lo].open
    ret = days[hi].close / first_open - 1 if first_open > 0 else 0.0
    peak, dd = first_open, 0.0
    for d in days[lo : hi + 1]:
        peak = max(peak, d.close)
        dd = max(dd, (peak - d.close) / peak if peak > 0 else 0.0)
    if ret <= p["bear_return_max"] or (dd >= p["bear_drawdown_min"] and ret < 0):
        return "bear", ret, dd
    if ret >= p["bull_return_min"]:
        return "bull", ret, dd
    return "sideways", ret, dd


def _runs(labels: list[str]) -> list[list[int]]:
    """[start, end_inclusive] runs of equal labels."""
    runs: list[list[int]] = []
    for i, label in enumerate(labels):
        if runs and labels[runs[-1][0]] == label:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return runs


def _merge_short(labels: list[str], minimum: int) -> list[str]:
    out = list(labels)
    runs = _runs(out)
    if len(runs) <= 1:
        return out
    for r, (a, b) in enumerate(runs):
        if b - a + 1 >= minimum:
            continue
        replacement = out[runs[r - 1][0]] if r > 0 else out[runs[1][0]]
        for i in range(a, b + 1):
            out[i] = replacement
    return out


def _quantile(sorted_values: list[float], q: float) -> float:
    return sorted_values[min(len(sorted_values) - 1, math.floor(q * len(sorted_values)))]


def retrospective_labels(bars: Bars) -> RetrospectiveLabels:
    p = PARAMS["retrospective"]
    days = days_of(bars)
    raw = [_market_day(days, j, p) for j in range(len(days))]
    day_market = _merge_short([r[0] for r in raw], p["min_segment_days"])
    ranges = [(d.high - d.low) / d.close if d.close > 0 else 0.0 for d in days]
    ordered = sorted(ranges)
    low_t = _quantile(ordered, p["volatility_low_quantile"])
    high_t = _quantile(ordered, p["volatility_high_quantile"])
    day_vol = ["low" if r < low_t else "high" if r > high_t else "normal" for r in ranges]
    w = p["change_window_days"]
    day_change: list[str] = []
    for j in range(len(days)):
        if j < w or j + w > len(days):
            day_change.append("undetermined")
            continue
        before = sum(ranges[j - w : j]) / w
        after = sum(ranges[j : j + w]) / w
        ratio = after / before if before > 0 else math.inf
        day_change.append("expansion" if ratio >= p["expansion_ratio_min"]
                          else "contraction" if ratio <= p["contraction_ratio_max"] else "stable")  # fmt: skip
    segments: list[dict[str, Any]] = []
    for a, b in _runs(day_market):
        first_open, last_close = days[a].open, days[b].close
        peak, dd = first_open, 0.0
        for d in days[a : b + 1]:
            peak = max(peak, d.close)
            dd = max(dd, (peak - d.close) / peak if peak > 0 else 0.0)
        segments.append({"label": day_market[a], "from_day": days[a].day.isoformat(),
                         "to_day": days[b].day.isoformat(), "days": b - a + 1,
                         "bars": days[b].last - days[a].first + 1,
                         "return": _r(last_close / first_open - 1 if first_open > 0 else 0.0),
                         "max_drawdown": _r(dd)})  # fmt: skip
    market: list[str] = []
    volatility: list[str] = []
    change: list[str] = []
    for j, d in enumerate(days):
        count = d.last - d.first + 1
        market += [day_market[j]] * count
        volatility += [day_vol[j]] * count
        change += [day_change[j]] * count
    return RetrospectiveLabels(market=market, volatility=volatility, volatility_change=change, days=days,
                               day_market=day_market, day_volatility=day_vol, day_change=day_change,
                               segments=segments, thresholds={"volatility_low_below": _rf(low_t),
                                                              "volatility_high_above": _rf(high_t)})  # fmt: skip


# ---------------------------------------------------------------------------- output
def _r(value: float | None) -> float | None:
    return None if value is None else round(value, 10)


def _rf(value: float) -> float:
    return round(value, 10)


def canonical(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode()


def sha256(obj: Any) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def distribution(labels: Sequence[str], order: Sequence[str]) -> dict[str, dict[str, float | int]]:
    counts = Counter(labels)
    total = len(labels)
    return {k: {"bars": counts.get(k, 0), "share": _rf(counts.get(k, 0) / total) if total else 0.0}
            for k in order}  # fmt: skip


def causal_digest(features: CausalFeatures) -> str:
    """sha256 of every per-bar causal value (rounded): the reproducibility anchor of the decision-time features."""
    body = {name: [_r(v) if isinstance(v, float) or v is None else v for v in getattr(features, name)]
            for name in ("ema_slope_atr", "adx", "plus_di", "minus_di", "efficiency", "volatility_percentile",
                         "trend_state", "structure", "volatility_state", "session")}  # fmt: skip
    return sha256(body)


def retrospective_digest(labels: RetrospectiveLabels) -> str:
    return sha256({"market": labels.market, "volatility": labels.volatility,
                   "volatility_change": labels.volatility_change, "segments": labels.segments,
                   "thresholds": labels.thresholds})  # fmt: skip


MAX_LISTED_SEGMENTS: Final = 60


def classify(bars: Bars) -> dict[str, Any]:
    """The ``techi-regime/1`` summary of a bar series: both kinds, kept apart, with their digests."""
    causal = causal_features(bars)
    retro = retrospective_labels(bars)
    first, last = bars.time[0], bars.time[-1]
    body: dict[str, Any] = {
        "format": FORMAT, "params_sha256": PARAMS_SHA256, "clock": bars.clock, "bars": len(bars),
        "first_bar": first.isoformat(), "last_bar": last.isoformat(),
        "decision_time": {
            "kind": "causal", "decision_time": True, "retrospective": False,
            "meaning": "computed for each bar from that bar and earlier bars only (usable by strategies later)",
            "trend_state": distribution(causal.trend_state, TREND_STATES),
            "structure": distribution(causal.structure, STRUCTURES),
            "volatility_state": distribution(causal.volatility_state, VOL_STATES),
            "session": distribution(causal.session, SESSIONS),
            "per_bar_sha256": causal_digest(causal),
        },
        "retrospective": {
            "kind": "retrospective_diagnostic", "retrospective": True, "decision_time_input": False,
            "meaning": "labels that use the whole period (centered windows, whole-sample quantiles): diagnostics "
                       "only, never a decision-time input, never a gate",
            "market": distribution(retro.market, MARKET_LABELS),
            "volatility": distribution(retro.volatility, VOLATILITY_LABELS),
            "volatility_change": distribution(retro.volatility_change, CHANGE_LABELS),
            "days": len(retro.days), "thresholds": retro.thresholds,
            "segments": retro.segments[:MAX_LISTED_SEGMENTS], "segments_total": len(retro.segments),
            "per_bar_sha256": retrospective_digest(retro),
        },
    }  # fmt: skip
    body["sha256"] = sha256(body)
    return body
