"""Did the dollar and silver confirm gold's move? Feature set ``techi-features-confirmation/1`` (LAB studies only).

The inputs of the two hypotheses frozen on 2026-12-23 (``docs/phase-3/SF_USD_SILVER_HYPOTHESES.md``); no number here is a
free choice of this module. Per XAUUSD H1 decision bar ``i`` (its CLOSE is the decision time):

* ``G_h`` / ``S_h`` = log return of gold / silver over the last ``h`` decision bars, ``U_h`` = change of the dollar
  proxy (``crossasset.usd_proxy``, techi-usd-proxy/2; a stronger dollar raises it);
* B, at 14:00 UTC: least squares without intercept of ``G_1`` on ``U_1`` and ``S_1`` over the decisions ``i-499 .. i``
  gives ``b_u``, ``b_s`` and the residuals' standard deviation ``s`` (mean not subtracted). Explained move
  ``F = b_u U_6 + b_s S_6``; ``xau_unexplained_z6 = (G_6 - F) / (sqrt(6) s)``; ``xau_explained_share6 = F / G_6``;
  ``xau_move_z6 = G_6 / (sqrt(6) s)``;
* A, at 08:00 UTC: ``beta = sum(G_1 U_1) / sum(U_1^2)`` over the same window (undefined when ``beta >= 0``);
  ``xau_usd_done_24 = G_24 / (beta U_24)``, the share of the dollar-implied move that gold has made.

Causality: a value at ``i`` reads decisions ``<= i`` only. The secondary bars must close EXACTLY at the decision (age
0): a stale silver or dollar bar looks like an unconfirmed gold move. A missing input, a gold hour missing between the
ends of the six-hour move, a day in ``closed_days``, or any hour other than the two decision hours gives ``None`` (the
condition is false). A window never leaves the series it is given: separate periods are computed separately.

``lagged``: the falsification control "old dollar and silver": the same gold move, the dollar and silver returns of the
same UTC hour one trading day earlier. Standard library only, no I/O.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from maq_api.features import crossasset, multiseries

FEATURE_SET: Final = "techi-features-confirmation/1"
FEATURES: Final = ("xau_unexplained_z6", "xau_explained_share6", "xau_move_z6", "xau_usd_done_24")
WINDOW: Final = crossasset.Z_WINDOW  # 500 decisions, inherited
MIN_VALUES: Final = crossasset.Z_MIN_VALUES  # defined decisions a window needs, inherited
MOVE_BARS: Final = 6
MOVE_HOUR_UTC: Final = 14
DOLLAR_BARS: Final = crossasset.RET_LAG  # 24, inherited
DOLLAR_HOUR_UTC: Final = 8
HOUR: Final = timedelta(hours=1)


def _change(values: Sequence[float | None], i: int, lag: int) -> float | None:
    if i - lag < 0:
        return None
    a, b = values[i - lag], values[i]
    return None if a is None or b is None else b - a


def _logs(values: Sequence[float | None]) -> list[float | None]:
    return [math.log(v) if v is not None and math.isfinite(v) and v > 0 else None for v in values]


def two_factor(
    g: Sequence[float], u: Sequence[float], s: Sequence[float]
) -> tuple[float, float, float] | None:
    """``(b_u, b_s, residual std)`` of ``g`` on ``u`` and ``s`` without intercept; None when it is not identified."""
    uu, ss = math.fsum(x * x for x in u), math.fsum(x * x for x in s)
    us = math.fsum(x * y for x, y in zip(u, s, strict=True))
    det = uu * ss - us * us
    if det <= 1e-12 * uu * ss:  # one of them constant, or both the same series
        return None
    gu = math.fsum(x * y for x, y in zip(g, u, strict=True))
    gs = math.fsum(x * y for x, y in zip(g, s, strict=True))
    b_u, b_s = (gu * ss - gs * us) / det, (gs * uu - gu * us) / det
    rest = math.fsum((x - b_u * y - b_s * z) ** 2 for x, y, z in zip(g, u, s, strict=True))
    return b_u, b_s, math.sqrt(rest / len(g))


def compute(decisions: Sequence[datetime], xau_closes: Sequence[float | None],
            series: Mapping[str, multiseries.Series], *, closed_days: Collection[date] = (),
            lagged: bool = False) -> dict[str, list[float | None]]:  # fmt: skip
    """Every feature as a per-decision column. ``decisions``: the H1 bar closes (aware, strictly increasing)."""
    n = len(decisions)
    if len(xau_closes) != n:
        raise ValueError(f"xau_closes must have {n} values")
    if any(t.tzinfo is None for t in decisions) or any(
        b <= a for a, b in itertools.pairwise(decisions)
    ):
        raise ValueError("decision times must be timezone-aware and strictly increasing")
    if any(series[s].timeframe_minutes != 60 for s in crossasset.REQUIRED_SYMBOLS):
        raise ValueError("the secondary series must be H1")
    times = [t.astimezone(UTC) for t in decisions]
    aligned = {
        s: multiseries.align(times, series[s], max_staleness=timedelta(0))
        for s in crossasset.REQUIRED_SYMBOLS
    }
    gold, dollar = _logs(xau_closes), crossasset.usd_proxy(aligned, n)
    silver = _logs(aligned[crossasset.SILVER])
    g1, u1, s1 = ([_change(v, i, 1) for i in range(n)] for v in (gold, dollar, silver))
    out: dict[str, list[float | None]] = {name: [None] * n for name in FEATURES}

    def six_hours(j: int) -> bool:
        return j >= MOVE_BARS and times[j] - times[j - MOVE_BARS] == MOVE_BARS * HOUR

    earlier: dict[
        int, int
    ] = {}  # UTC hour -> the latest decision at that hour on an earlier trading day
    for i in range(n):
        hour = times[i].hour
        if times[i].minute or hour not in (MOVE_HOUR_UTC, DOLLAR_HOUR_UTC):
            continue
        j = earlier.get(hour) if lagged else i  # where the dollar and silver returns are taken
        earlier[hour] = i
        if j is None or i < WINDOW or times[i].date() in closed_days:
            continue
        window = range(i - WINDOW + 1, i + 1)
        if hour == MOVE_HOUR_UTC:
            rows = [(g, u, s) for k in window
                    if (g := g1[k]) is not None and (u := u1[k]) is not None and (s := s1[k]) is not None]  # fmt: skip
            move = _change(gold, i, MOVE_BARS)
            du, ds = _change(dollar, j, MOVE_BARS), _change(silver, j, MOVE_BARS)
            if (len(rows) < MIN_VALUES or move is None or move == 0 or du is None or ds is None
                    or not six_hours(i) or not six_hours(j)):  # fmt: skip
                continue
            fit = two_factor(*zip(*rows, strict=True))
            if fit is None or fit[2] <= 0:
                continue
            explained, unit = fit[0] * du + fit[1] * ds, math.sqrt(MOVE_BARS) * fit[2]
            out["xau_unexplained_z6"][i] = (move - explained) / unit
            out["xau_explained_share6"][i] = explained / move
            out["xau_move_z6"][i] = move / unit
        else:
            pairs = [
                (g, u) for k in window if (g := g1[k]) is not None and (u := u1[k]) is not None
            ]
            move, du = _change(gold, i, DOLLAR_BARS), _change(dollar, j, DOLLAR_BARS)
            square = math.fsum(u * u for _, u in pairs)
            if len(pairs) < MIN_VALUES or move is None or du is None or du == 0 or square <= 0:
                continue
            beta = math.fsum(g * u for g, u in pairs) / square
            if beta < 0:
                out["xau_usd_done_24"][i] = move / (beta * du)
    return out


def lag_one_day(
    decisions: Sequence[datetime], column: Sequence[float | None]
) -> list[float | None]:
    """``column`` as it stood at the same UTC hour one trading day earlier (the control of an inherited feature)."""
    last: dict[int, float | None] = {}
    out: list[float | None] = []
    for t, value in zip(decisions, column, strict=True):
        hour = t.astimezone(UTC).hour
        out.append(last.get(hour))
        last[hour] = value
    return out


def describe() -> dict[str, Any]:
    return {"id": FEATURE_SET, "features": list(FEATURES), "window": WINDOW, "min_values": MIN_VALUES,
            "move": {"bars": MOVE_BARS, "decision_utc": MOVE_HOUR_UTC},
            "dollar": {"bars": DOLLAR_BARS, "decision_utc": DOLLAR_HOUR_UTC},
            "secondary_bar_age": 0, "proxy_format": crossasset.PROXY_FORMAT}  # fmt: skip
