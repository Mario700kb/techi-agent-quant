"""Chronological development folds with purge and embargo (``techi-dev-folds/1``). Pure, deterministic, no I/O.

A DEVELOPMENT diagnostic: it splits one development window into ``n`` chronological blocks and reports per-block trade
statistics, so that a result carried by one stretch of time is visible. It is never a gate, never validation and never
evidence about unseen data (every block is development data).

* :func:`boundaries` cuts ``[start, end)`` (end exclusive) at whole UTC days, as equal as possible: with ``days`` = the
  number of UTC calendar days from start's UTC midnight to end (rounded up), cut ``k`` (0 < k < n) lies at start's UTC
  midnight + round_half_up(k x days / n) days. The first block starts at ``start``, the last ends at ``end``. Naive
  datetimes, ``start >= end``, ``n < 1`` and any block shorter than one day are refused (``ValueError``).
* :func:`sufficiency` counts the bars of each block (bars are never filled or interpolated; a gap just means fewer bars).
* :func:`assign` puts each trade in the block of its ENTRY time. A trade whose exit is at or after its block's end
  crosses a boundary and is PURGED (excluded from the per-block statistics, counted). EMBARGO: the engine holds one
  position at a time, so the path after a boundary depends on the earlier block until every crossing position has
  closed. In block ``k+1`` trades entered before the embargo end are excluded (``embargoed``), where the embargo end is
  the latest exit of the trades that cross the boundary (entered in an earlier block, exit at or after the boundary),
  capped at the boundary + ``max_hold`` when given. Without a crossing trade there is no embargo. A trade still open
  (no exit) is ``open``: excluded, never given an exit. Trades outside every block are ``outside``.
* :func:`block_stats` gives per block: trades, net, expectancy_r, long / short trades and net, win share, purged,
  embargoed, open and ``sufficient`` (kept trades >= ``min_trades``).

Future perturbation: a block's statistics depend only on trades entered before its end and on their exits; the only
data after a block's end that can change them are the exits of that block's own crossing trades (the documented purge).

Trade adapter (:func:`view`): objects or mappings with the ``research_engine.engine.Trade`` field names -
``entry_time`` and ``exit_time`` (ISO-8601 strings with an offset, or aware datetimes; ``exit_time`` None = open),
``side`` (``buy`` / ``sell``; ``long`` / ``short`` accepted), ``net`` (account currency). R, in this order: an explicit
``r`` field; else ``net / risk`` with a money ``risk`` field > 0; else, when ``value_per_price`` is given (the
contract's ``value_per_price``), ``net / (|entry_price - stop| x volume x value_per_price)`` - the planned risk of
``research_engine.screening.metrics`` (the engine records no R). Otherwise R is None (never estimated).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

FORMAT: Final = "techi-dev-folds/1"
DEFAULT_BLOCKS: Final = 4
#: a block needs at least this many kept trades to be a sufficient sample (no evidence either way below it)
MIN_TRADES: Final = 10
DAY: Final = timedelta(days=1)
_SIDES: Final = {"buy": "buy", "long": "buy", "sell": "sell", "short": "sell"}

Block = tuple[datetime, datetime]


def _r6(value: float) -> float:
    return round(value, 6)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} is a naive datetime (an explicit UTC offset is required)")
    return value.astimezone(UTC)


def _time(value: Any, name: str) -> datetime:
    if isinstance(value, datetime):
        return _aware(value, name)
    if isinstance(value, str):
        return _aware(datetime.fromisoformat(value.replace("Z", "+00:00")), name)
    raise ValueError(f"{name} is neither an ISO-8601 string nor a datetime")


@dataclass(frozen=True)
class TradeView:
    """The fields of one trade this module reads (UTC times)."""

    entry: datetime
    exit: datetime | None
    side: str
    net: float
    r: float | None


def _field(trade: Any, name: str) -> Any:
    if isinstance(trade, Mapping):
        return trade.get(name)
    return getattr(trade, name, None)


def view(trade: Any, *, value_per_price: float | None = None) -> TradeView:
    """The :class:`TradeView` of an engine ``Trade``, another object or a mapping (field names in the module doc)."""
    if isinstance(trade, TradeView):
        return trade
    entry = _time(_field(trade, "entry_time"), "entry_time")
    raw_exit = _field(trade, "exit_time")
    exit_ = None if raw_exit is None else _time(raw_exit, "exit_time")
    side = _SIDES.get(str(_field(trade, "side")).lower())
    if side is None:
        raise ValueError(f"side {_field(trade, 'side')!r} is not buy / sell")
    net = float(_field(trade, "net"))
    r: float | None = None
    explicit, risk = _field(trade, "r"), _field(trade, "risk")
    if explicit is not None:
        r = float(explicit)
    elif risk is not None and float(risk) > 0:
        r = net / float(risk)
    elif value_per_price is not None:
        price, stop, volume = (_field(trade, k) for k in ("entry_price", "stop", "volume"))
        if price is not None and stop is not None and volume is not None:
            planned = abs(float(price) - float(stop)) * float(volume) * value_per_price
            r = net / planned if planned > 0 else None
    if exit_ is not None and exit_ < entry:
        raise ValueError("exit_time before entry_time")
    return TradeView(entry=entry, exit=exit_, side=side, net=net, r=r)


def boundaries(start: datetime, end: datetime, n: int = DEFAULT_BLOCKS) -> list[Block]:
    """``n`` chronological blocks of ``[start, end)``, cut at whole UTC days (see the module doc)."""
    start, end = _aware(start, "start"), _aware(end, "end")
    if n < 1:
        raise ValueError("n must be at least 1")
    if start >= end:
        raise ValueError("start must be before end")
    anchor = start.replace(hour=0, minute=0, second=0, microsecond=0)
    days = math.ceil((end - anchor) / DAY)
    # round half up in integers: floor(k * days / n + 1/2)
    cuts = [anchor + timedelta(days=(2 * k * days + n) // (2 * n)) for k in range(1, n)]
    edges = [start, *cuts, end]
    blocks = [(edges[i], edges[i + 1]) for i in range(n)]
    for i, (lo, hi) in enumerate(blocks):
        if hi - lo < DAY:
            raise ValueError(f"block {i} is shorter than one day ({_iso(lo)} .. {_iso(hi)})")
    return blocks


def _check_blocks(blocks: Sequence[Block]) -> list[Block]:
    out = [(_aware(lo, "block start"), _aware(hi, "block end")) for lo, hi in blocks]
    if not out:
        raise ValueError("no blocks")
    for i, (lo, hi) in enumerate(out):
        if lo >= hi:
            raise ValueError(f"block {i} is empty")
        if i and lo < out[i - 1][1]:
            raise ValueError(f"block {i} overlaps or precedes block {i - 1}")
    return out


def _index(blocks: Sequence[Block], when: datetime) -> int | None:
    for i, (lo, hi) in enumerate(blocks):
        if lo <= when < hi:
            return i
    return None


def sufficiency(
    bar_times: Sequence[datetime], blocks: Sequence[Block], *, min_bars: int
) -> list[dict[str, Any]]:
    """Bars per block (a bar belongs to the block of its open time) and ``sufficient`` = bars >= ``min_bars``. Gaps
    are never filled; bars outside every block are not counted."""
    checked = _check_blocks(blocks)
    counts = [0] * len(checked)
    for when in bar_times:
        i = _index(checked, _aware(when, "bar time"))
        if i is not None:
            counts[i] += 1
    return [
        {
            "format": FORMAT,
            "index": i,
            "start": _iso(lo),
            "end": _iso(hi),
            "bars": counts[i],
            "min_bars": min_bars,
            "sufficient": counts[i] >= min_bars,
        }
        for i, (lo, hi) in enumerate(checked)
    ]


def _record(t: TradeView, status: str) -> dict[str, Any]:
    return {"entry": _iso(t.entry), "exit": None if t.exit is None else _iso(t.exit), "side": t.side,
            "net": _r6(t.net), "r": None if t.r is None else _r6(t.r), "status": status}  # fmt: skip


def assign(
    trades: Sequence[Any],
    blocks: Sequence[Block],
    *,
    max_hold: timedelta | None,
    value_per_price: float | None = None,
) -> dict[str, Any]:
    """Each trade in the block of its entry time, with purge and embargo (see the module doc). JSON-serialisable."""
    checked = _check_blocks(blocks)
    if max_hold is not None and max_hold <= timedelta(0):
        raise ValueError("max_hold must be positive")
    views = sorted((view(t, value_per_price=value_per_price) for t in trades),
                   key=lambda v: (v.entry, v.exit or v.entry))  # fmt: skip
    placed: list[list[TradeView]] = [[] for _ in checked]
    outside: list[TradeView] = []
    for v in views:
        i = _index(checked, v.entry)
        if i is None:
            outside.append(v)
        else:
            placed[i].append(v)

    def crosses(v: TradeView, at: datetime) -> bool:
        return v.entry < at and v.exit is not None and v.exit >= at

    boundary_rows: list[dict[str, Any]] = []
    embargo_end: list[datetime | None] = [None] * len(checked)
    for k in range(1, len(checked)):
        at = checked[k][0]
        crossing = [v for j in range(k) for v in placed[j] if crosses(v, at)]
        row: dict[str, Any] = {"index": k, "at": _iso(at), "crossing": len(crossing),
                               "latest_exit": None, "embargo_end": None, "capped": False}  # fmt: skip
        if not crossing:
            row["justification"] = "no trade crosses the boundary: no embargo"
        else:
            latest = max(v.exit for v in crossing if v.exit is not None)
            end = latest
            if max_hold is not None and at + max_hold < latest:
                end, row["capped"] = at + max_hold, True
            embargo_end[k] = end
            row.update({"latest_exit": _iso(latest), "embargo_end": _iso(end)})
            row["justification"] = (
                f"{len(crossing)} trade(s) cross the boundary; one position at a time, so the path after it depends "
                "on the earlier block until the latest crossing exit"
                + (" (capped at the boundary + max_hold)" if row["capped"] else "")
            )
        boundary_rows.append(row)

    out_blocks: list[dict[str, Any]] = []
    counts = {"kept": 0, "purged": 0, "embargoed": 0, "open": 0}
    for i, (lo, hi) in enumerate(checked):
        records = []
        cap = embargo_end[i]
        for v in placed[i]:
            if v.exit is None:
                status = "open"
            elif v.exit >= hi:
                status = "purged"
            elif cap is not None and v.entry < cap:
                status = "embargoed"
            else:
                status = "kept"
            counts[status] += 1
            records.append(_record(v, status))
        out_blocks.append({"index": i, "start": _iso(lo), "end": _iso(hi),
                           "embargo_end": None if cap is None else _iso(cap),
                           "trades": records})  # fmt: skip
    return {
        "format": FORMAT,
        "max_hold_seconds": None if max_hold is None else _r6(max_hold.total_seconds()),
        "blocks": out_blocks,
        "boundaries": boundary_rows,
        "outside": {
            "trades": len(outside),
            "net": _r6(math.fsum(v.net for v in outside)),
            "records": [_record(v, "outside") for v in outside],
        },
        "counts": {**counts, "outside": len(outside), "total": len(views)},
    }


def _mean(values: Sequence[float]) -> float | None:
    return _r6(math.fsum(values) / len(values)) if values else None


def block_stats(
    assigned: Mapping[str, Any], *, min_trades: int = MIN_TRADES
) -> list[dict[str, Any]]:
    """Per-block statistics of the KEPT trades of :func:`assign` (purged, embargoed and open trades only counted)."""
    out = []
    for block in assigned["blocks"]:
        kept = [t for t in block["trades"] if t["status"] == "kept"]
        nets = [float(t["net"]) for t in kept]
        rs = [float(t["r"]) for t in kept if t["r"] is not None]

        def side(name: str, kept: list[dict[str, Any]] = kept) -> dict[str, Any]:
            chosen = [float(t["net"]) for t in kept if t["side"] == name]
            return {"trades": len(chosen), "net": _r6(math.fsum(chosen))}

        status = [t["status"] for t in block["trades"]]
        out.append({
            "format": FORMAT, "index": block["index"], "start": block["start"], "end": block["end"],
            "trades": len(kept), "net": _r6(math.fsum(nets)), "expectancy_r": _mean(rs), "r_trades": len(rs),
            "long": side("buy"), "short": side("sell"),
            "win_share": _r6(sum(1 for n in nets if n > 0) / len(nets)) if nets else None,
            "purged": status.count("purged"), "embargoed": status.count("embargoed"), "open": status.count("open"),
            "min_trades": min_trades, "sufficient": len(kept) >= min_trades,
        })  # fmt: skip
    return out
