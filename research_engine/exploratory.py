"""Exploratory PAPER replay (OD-40): NOT FINANCIALLY QUALIFIED — EXPLORATORY PAPER. In the research worker only.

Deterministic replay of one enrolled declarative strategy version on CLOSED candles (``market_candles``, engine
``mt5``): candles before the enrollment are warm-up only; decisions are taken on closed bars from the enrollment on;
positions are virtual; costs are the campaign's modeled ``techi-research-costs/2`` document. A position still open at
the latest closed bar is reported open (mark-to-market), never "closed". No broker, gateway or order module is
imported here (pinned by a test); nothing is learning-eligible or shown to a generator.

C3 (OD-45): the replay resolves the strategy timeframe with the ONE rule of the research engine
(``maq_api.research.resolution``) from the recorded closed M5 candles: an M15 / H1 strategy is replayed on
``techi-aggregate/1`` buckets (complete buckets only), exactly as its backtest evidence was computed; it no longer reads
the broker's own M15 candles (and an H1 strategy is no longer left waiting for candles that are never recorded).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import MarketCandle
from maq_api.factory import timeframes
from maq_api.factory.spec import load as load_strategy
from maq_api.research import exploratory_paper as xp
from maq_api.research import resolution
from research_engine import engine, runner

TF_MINUTES = {"M5": 5, "M15": 15, "M30": 30, "H1": 60}
SOURCE_TIMEFRAME = "M5"  # the recorded closed candles the replay resolves from (mt5_candles)
HEARTBEAT = timedelta(hours=24)
WARMUP_FACTOR = 3  # warm-up candles = 3 x the longest indicator period


def _warmup(spec: Any) -> int:
    periods = [i.period for i in spec.indicators.values()]
    return WARMUP_FACTOR * max(periods) if periods else 0


def replay(spec_data: dict[str, Any], candles: Sequence[tuple[datetime, float, float, float, float]],
           costs_raw: bytes, enrolled_at: datetime, now: datetime) -> dict[str, Any]:  # fmt: skip
    """The virtual state after replaying every closed candle since the enrollment (warm-up before it)."""
    spec = load_strategy(spec_data)
    costs_doc = runner.load_costs_v2(costs_raw)
    minutes = TF_MINUTES.get(spec.timeframe)
    if minutes is None:
        return {"status": "unsupported_timeframe", "timeframe": spec.timeframe}
    bars = resolve_bars(spec.timeframe, candles)
    if isinstance(bars, dict):
        return bars
    start = next((i for i, b in enumerate(bars) if b.time >= enrolled_at), None)
    if not bars or start is None:
        return {"status": "waiting_for_candles", "bars": len(bars)}
    if start < _warmup(spec):
        return {
            "status": "warming_up",
            "bars": len(bars),
            "warmup_needed": _warmup(spec),
            "warmup_have": start,
        }
    last_close = bars[-1].time + timedelta(minutes=minutes)
    stale = now - last_close > timedelta(minutes=minutes * xp.STALE_BARS)
    try:
        result = engine.run(spec, bars, costs_doc.contract(), costs_doc.engine_costs(), start=start,
                            reject_unsupported_gaps=True, clock_rule=costs_doc.timezone_rule)  # fmt: skip
    except engine.GapRejected as error:
        return {"status": "gap_with_open_position", "detail": str(error)[:200], "bars": len(bars)}
    closed, open_pos = [], None
    for t in result.trades:
        row: dict[str, Any] = {"side": t.side, "entry_time": t.entry_time, "entry_price": t.entry_price, "stop": t.stop,
               "target": t.target, "volume": t.volume, "exit_time": t.exit_time, "exit_price": t.exit_price,
               "reason": t.reason, "net": round(t.net, 2)}  # fmt: skip
        if t.reason == "boundary" and t.exit_index == len(bars) - 1:
            open_pos = {**row, "exit_time": None, "unrealized_net": row["net"], "reason": None}
        else:
            closed.append(row)
    peak, worst = 10_000.0, 0.0
    for _, value in result.equity:
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    body = {"status": "stale" if stale else "live", "label": xp.LABEL, "bars": len(bars),
            "last_bar": bars[-1].time.isoformat(), "decisions_from": bars[start].time.isoformat(),
            "closed_trades": closed, "open_position": open_pos, "net_closed": round(sum(r["net"] for r in closed), 2),
            "max_drawdown": round(-worst, 6), "broker_orders": 0, "learning_eligible": False}  # fmt: skip
    body["digest"] = hashlib.sha256(json.dumps({k: body[k] for k in ("closed_trades", "open_position")},
                                               sort_keys=True, default=str).encode()).hexdigest()  # fmt: skip
    return body


def resolve_bars(timeframe: str, candles: Sequence[tuple[datetime, float, float, float, float]]
                 ) -> list[engine.Bar] | dict[str, Any]:  # fmt: skip
    """The strategy timeframe's closed bars from closed M5 candles, by the research engine's resolution rule (native
    M5, or ``techi-aggregate/1`` complete buckets); a refusal is returned as a state, never guessed."""
    try:
        found = resolution.resolve("mt5_export", SOURCE_TIMEFRAME, timeframe)
    except resolution.ResolutionError as error:
        return {
            "status": "unsupported_timeframe",
            "timeframe": timeframe,
            "detail": str(error)[:200],
        }
    if found["mode"] == "native":
        return [
            engine.Bar(time=t, open=o, high=h, low=lo, close=c, spread=0.0)
            for t, o, h, lo, c in candles
        ]
    if not candles:
        return []
    source = [timeframes.SourceBar(t, o, h, lo, c, 0) for t, o, h, lo, c in candles]
    try:
        agg = timeframes.aggregate(
            source, timeframe, dataset_sha256="market_candles", rule="fixed_utc"
        )
    except timeframes.AggregationError as error:
        return {"status": "invalid_candles", "detail": str(error)[:200]}
    return [
        engine.Bar(time=b.time, open=b.open, high=b.high, low=b.low, close=b.close, spread=0.0)
        for b in agg.bars
    ]


def _candles(
    session: Session, symbol: str, timeframe: str, since: datetime
) -> list[tuple[datetime, float, float, float, float]]:
    rows = session.scalars(select(MarketCandle).where(
        MarketCandle.engine == "mt5", MarketCandle.symbol == symbol, MarketCandle.timeframe == timeframe,
        MarketCandle.open_time >= since).order_by(MarketCandle.open_time))  # fmt: skip
    out = []
    for r in rows:
        t = r.open_time if r.open_time.tzinfo else r.open_time.replace(tzinfo=UTC)
        out.append((t, float(r.open), float(r.high), float(r.low), float(r.close)))
    return out


def tick(session: Session, actor: str, store: Path, *, now: datetime | None = None,
         spec_of: Callable[[str], dict[str, Any] | None] | None = None) -> int:  # fmt: skip
    """Replay every active enrollment once; record a version only when the virtual state changed (or a heartbeat).
    Returns the number of versions written. Nothing happens while exploratory PAPER is unreleased."""
    if not xp.EXPLORATORY_PAPER_RELEASED:
        return 0
    from maq_api.db.models import FactoryStrategyVersion

    now = now or datetime.now(UTC)
    written = 0
    for key, content in xp.active(session):
        row = session.get(FactoryStrategyVersion, content["strategy_version"])
        spec_data = (
            spec_of(content["strategy_version"]) if spec_of else (dict(row.spec) if row else None)
        )
        costs_file = store / "costs" / content["cost_model"]
        if spec_data is None or not costs_file.is_file():
            xp.record_state(session, actor, key, content, {"status": "inputs_missing"}, status="suspended",
                            reason="strategy or cost document missing")  # fmt: skip
            written += 1
            continue
        enrolled = datetime.fromisoformat(content["enrolled_at"])
        minutes = TF_MINUTES.get(content["timeframe"], 5)
        spec = load_strategy(spec_data)
        since = enrolled - timedelta(minutes=minutes * (_warmup(spec) + 10) * 2)
        state = replay(spec_data, _candles(session, content["symbol"], SOURCE_TIMEFRAME, since),
                       costs_file.read_bytes(), enrolled, now)  # fmt: skip
        previous = content.get("state") or {}
        breach = float(state.get("max_drawdown") or 0) > float(content["limits"]["max_drawdown"])
        heartbeat = (
            not previous.get("recorded_at")
            or now - datetime.fromisoformat(previous["recorded_at"]) > HEARTBEAT
        )
        if (
            state.get("digest") != previous.get("digest")
            or state.get("status") != previous.get("status")
            or heartbeat
            or breach
        ):
            state["recorded_at"] = now.isoformat()
            xp.record_state(session, actor, key, content, state,
                            status="suspended" if breach else None,
                            reason="virtual drawdown limit breached" if breach else None)  # fmt: skip
            written += 1
    return written
