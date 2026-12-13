"""F08 (SF2.2, audit 2026-12-13): the versioned common daily return series ``techi-daily-series/1`` and its
sensitivity report against the legacy DSR inputs. A REPORT and a helper for NEW calculations: it changes no recorded
Sharpe, DSR, N, gate or verdict.

Why: the DSR inputs mix bases. Evolution screening records ``daily`` = net MONEY summed by the exit's UTC DATE, only
on dates with an exit (``research_engine.screening.metrics``; label ``LEGACY_EVOLUTION``); research evidence uses
compounded realized equity on the ``xau-session-17ny/1`` calendar with zero sessions over its window
(``trial_ledger.daily_returns``, the calendar extended to cover every exit); validation uses the same equity basis on
each window's own complete sessions with late exits realized in the last session (``validation_protocol.POOLING_RULE``);
recorded factory runs keep ``utc-date-marks/1``. Scaling alone would preserve a Sharpe ratio; omitted flat days and a
varying capital basis do not.

Contract ``techi-daily-series/1`` (``CONTRACT``; identical to ``validation_protocol.window_daily_returns``, which the
frozen pooling rule ``techi-validation-pooling/1`` already applies, so validation is unchanged):

* calendar ``xau-session-17ny/1`` (``maq_markets.sessions``): a session closes at 17:00 New York; the Sunday open
  belongs to Monday; Monday-to-Friday sessions only (documented holidays are NOT removed: a closed weekday is a zero);
* sample: from the session of the window's first evaluated instant to the LAST session that closes at or before the
  window end (never a partial last session); every session in between is an observation, a session without an exit is
  a ZERO return;
* an exit before the first session is realized in the first session, an exit after the last close in the last session
  (never a session of its own);
* returns: compounded realized (closed-trade) equity, ``equity_close / equity_previous_close - 1``, starting from a
  stated capital basis (default ``CAPITAL_BASIS`` 10 000 account currency, the research balance), net of every
  modeled cost; no intrabar or open-position marking;
* any trade source normalizes to (exit instant UTC, net money): research evidence rows (``exit_time`` / ``net`` or
  ``net_value``), runner ``trade_list`` rows (``exit_time`` / ``net``), engine trades (attributes ``exit_time`` /
  ``net``) and ``{"exit", "net"}`` mappings. The same trade path gives the same series whatever its source.

``legacy_utc_net`` reproduces the evolution screening series exactly (for the sensitivity report). For RECORDED
evolution members only the UTC-date sums exist (no exit instants): ``from_legacy_daily`` approximates the common
series from them (each UTC date's net assigned to the session of the same date, ``APPROXIMATION``) and is labelled
approximate wherever it is reported.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final

from maq_markets import sessions

FORMAT: Final = "techi-daily-series/1"
SENSITIVITY_FORMAT: Final = "techi-daily-series-sensitivity/1"
LEGACY_EVOLUTION: Final = "utc-exit-date-net/legacy"
APPROXIMATION: Final = "utc-date-net-to-same-date-session/approximate"
CAPITAL_BASIS: Final = 10_000.0
CONTRACT: Final = {
    "id": FORMAT,
    "calendar": sessions.SESSION_CALENDAR,
    "sample": "session of the first evaluated instant .. last session closing (17:00 New York) at or before the end",
    "zero_returns": "every Monday-to-Friday session of the sample without an exit (holidays not removed)",
    "edges": "exits before the first session are realized in it; exits after the last close in the last session",
    "returns": "compounded realized (closed-trade) equity, close / previous close - 1, net of modeled costs",
    "capital_basis": f"{CAPITAL_BASIS:.0f} account currency unless stated",
    "sources": ["research evidence trades", "runner trade_list", "engine trades", "{exit, net}"],
}


class SeriesError(ValueError):
    pass


def _instant(value: Any) -> datetime:
    when = (
        value
        if isinstance(value, datetime)
        else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    )
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _field(trade: Any, *names: str) -> Any:
    for name in names:
        value = trade.get(name) if isinstance(trade, Mapping) else getattr(trade, name, None)
        if value not in (None, ""):
            return value
    return None


def normalize(trades: Iterable[Any]) -> list[tuple[datetime, float]]:
    """(exit instant UTC, net money) of every closed trade of any supported source, in exit order (stable)."""
    out: list[tuple[datetime, float]] = []
    for t in trades:
        exit_ = _field(t, "exit", "exit_time", "exit_at")
        net = _field(t, "net_value", "net")
        if exit_ is None:
            continue  # an open position has no realized return
        if net is None:
            raise SeriesError("a closed trade without a net")
        out.append((_instant(exit_), float(net)))
    return sorted(out, key=lambda x: x[0])


def session_close(day: date) -> datetime:
    return datetime.combine(day, time(17, 0), tzinfo=sessions.NEW_YORK).astimezone(UTC)


def last_complete_session(end: datetime) -> date:
    day = sessions.last_session_before(end - timedelta(seconds=1))
    while session_close(day) > end or day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def calendar(start: datetime, end: datetime) -> list[date]:
    first, last = sessions.session_date(_instant(start)), last_complete_session(_instant(end))
    return sessions.sessions_between(first, last) if last >= first else []


def series(trades: Iterable[Any], *, start: datetime, end: datetime,
           capital: float = CAPITAL_BASIS) -> dict[date, float]:  # fmt: skip
    """``techi-daily-series/1`` of a trade path over ``[start, end)`` (see ``CONTRACT``)."""
    days = calendar(start, end)
    if not days:
        return {}
    first, last = days[0], days[-1]
    closing: dict[date, float] = {}
    equity = capital
    for when, net in normalize(trades):
        equity += net
        closing[min(max(sessions.session_date(when), first), last)] = equity
    out: dict[date, float] = {}
    previous = level = capital
    for day in days:
        level = closing.get(day, level)
        out[day] = level / previous - 1 if previous > 0 else 0.0
        previous = level
    return out


def legacy_utc_net(trades: Iterable[Any]) -> dict[str, float]:
    """The evolution screening ``daily`` (``LEGACY_EVOLUTION``): net money by the exit's UTC date, exit dates only."""
    out: dict[str, float] = {}
    for when, net in normalize(trades):
        day = when.astimezone(UTC).date().isoformat()
        out[day] = out.get(day, 0.0) + net
    return {k: round(v, 6) for k, v in sorted(out.items())}


def from_legacy_daily(daily: Mapping[str, float], *, start: datetime, end: datetime,
                      capital: float = CAPITAL_BASIS) -> dict[date, float]:  # fmt: skip
    """APPROXIMATE common series from a recorded legacy UTC-date net map (``APPROXIMATION``): each UTC date's net is
    realized at 12:00 UTC of that date (its own session when a weekday); zero sessions included."""
    trades = [{"exit": datetime.fromisoformat(str(d)).replace(hour=12, tzinfo=UTC), "net": float(v)}
              for d, v in daily.items()]  # fmt: skip
    return series(trades, start=start, end=end, capital=capital)


def stats(values: Sequence[float]) -> dict[str, Any] | None:
    """Per-observation Sharpe and the DSR moments (raw kurtosis, sample SD) as ``trial_ledger.sharpe_stats``."""
    if len(values) < 3:
        return None
    sd = statistics.stdev(values)
    if sd == 0:
        return None
    mean, n = statistics.fmean(values), len(values)
    skew = sum((v - mean) ** 3 for v in values) / n / sd**3
    kurt = sum((v - mean) ** 4 for v in values) / n / sd**4
    return {"sharpe": round(mean / sd, 8), "observations": n, "skew": round(skew, 6), "kurtosis": round(kurt, 6),
            "annualized": round(mean / sd * math.sqrt(sessions.ANNUALIZATION_SESSIONS), 6)}  # fmt: skip


def sensitivity(trades: Iterable[Any], *, start: datetime, end: datetime,
                capital: float = CAPITAL_BASIS) -> dict[str, Any]:  # fmt: skip
    """One trade path under the legacy evolution basis and the common series: observations, Sharpe, moments and the
    difference (diagnostic; never binding)."""
    path = normalize(trades)
    legacy = legacy_utc_net([{"exit": w, "net": n} for w, n in path])
    common = series([{"exit": w, "net": n} for w, n in path], start=start, end=end, capital=capital)
    a, b = stats(list(legacy.values())), stats(list(common.values()))
    return {"format": SENSITIVITY_FORMAT, "contract": FORMAT, "capital_basis": capital,
            "legacy": {"basis": LEGACY_EVOLUTION, "units": "account currency per UTC exit date (no zero days)",
                       "stats": a},
            "common": {"basis": FORMAT, "units": "compounded equity return per session (zero sessions included)",
                       "stats": b, "zero_sessions": sum(1 for v in common.values() if v == 0.0)},
            "sharpe_ratio_common_to_legacy": None if not a or not b or a["sharpe"] == 0 else
            round(b["sharpe"] / a["sharpe"], 6),
            "use": "diagnostic only; recorded Sharpe ratios, N_sel and every gate are unchanged"}  # fmt: skip


def evolution_sensitivity(daily_by_member: Mapping[str, Mapping[str, float]], *, start: datetime, end: datetime,
                          n_sel: int | None = None) -> dict[str, Any]:  # fmt: skip
    """The selection-variance sensitivity of RECORDED evolution members: the cross-member variance of the legacy
    Sharpe ratios versus the APPROXIMATE common series, and the expected maximum Sharpe (DSR bar) at ``n_sel``."""
    from maq_markets.backtest.metrics import expected_max_sharpe

    legacy, common = [], []
    for daily in daily_by_member.values():
        if not daily:
            continue
        a = stats([float(v) for v in daily.values()])
        b = stats(list(from_legacy_daily(daily, start=start, end=end).values()))
        if a is not None and b is not None:
            legacy.append(a["sharpe"])
            common.append(b["sharpe"])

    def view(values: list[float]) -> dict[str, Any]:
        var = statistics.variance(values) if len(values) > 1 else None
        bar = (
            None
            if var is None or not n_sel or n_sel < 2
            else round(expected_max_sharpe(n_sel, var), 8)
        )
        return {
            "members": len(values),
            "sharpe_variance": None if var is None else round(var, 10),
            "expected_max_sharpe": bar,
        }

    return {"format": SENSITIVITY_FORMAT, "legacy": {"basis": LEGACY_EVOLUTION, **view(legacy)},
            "common_approximate": {"basis": FORMAT, "approximation": APPROXIMATION, **view(common)},
            "window": {"start": _instant(start).isoformat(), "end": _instant(end).isoformat()}, "n_sel": n_sel,
            "use": "diagnostic only; the ledger keeps its recorded basis (never rewritten)"}  # fmt: skip
