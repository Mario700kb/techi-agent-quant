"""Binance Spot public market data (Phase 3.4, PHASE_3_4_BINANCE_PLAN WP5). Read-only GET routes.

Public prices only: there is no Binance key, no account, no balance and no order path behind
these routes (``maq_markets.binance`` and T-SAFE-02). Values are labelled ``origin: market``.
With the feed off or failing, the answer says so (``available: false`` + ``detail``); an
unknown series is never shown as an empty chart or a zero price.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from maq_api.routes.deps import Ctx
from maq_api.schemas import (
    BarsView,
    BarView,
    CryptoInstrumentView,
    FreshnessView,
    LiveTicksView,
    LiveTickView,
)
from maq_api.services.freshness import BINANCE_SPOT
from maq_api.status import ConnectionState, DataOrigin
from maq_markets.binance import BinanceError, Candle

router = APIRouter(tags=["crypto market data (Binance public)"])

TIMEFRAMES = "^(M1|M5|M15|M30|H1|H4|D1)$"


def _origin(ctx: Ctx) -> str:
    connected = ctx.binance.snapshot.state is ConnectionState.CONNECTED
    return DataOrigin.MARKET.value if connected else DataOrigin.UNAVAILABLE.value


def _float(value: Any) -> float | None:
    return float(value) if value is not None else None


@router.get("/crypto/instruments", response_model=list[CryptoInstrumentView])
def crypto_instruments(ctx: Ctx) -> list[CryptoInstrumentView]:
    """The configured Binance symbols with their rules, last quote and freshness."""
    feed = ctx.binance
    snap = feed.snapshot
    views = []
    for symbol in feed.symbols:
        rule = snap.rules.get(symbol)
        quote = snap.quotes.get(symbol)
        verdict = feed.verdict(symbol)
        views.append(CryptoInstrumentView(
            symbol=symbol, engine=BINANCE_SPOT,
            base_asset=rule.base_asset if rule else None,
            quote_asset=rule.quote_asset if rule else None,
            status=rule.status if rule else None,
            tick_size=_float(rule.tick_size) if rule else None,
            step_size=_float(rule.step_size) if rule else None,
            min_notional=_float(rule.min_notional) if rule else None,
            unknown_filters=list(rule.unknown_filters) if rule else [],
            bid=quote.bid if quote else None, ask=quote.ask if quote else None,
            quote_time=quote.time if quote else None,
            freshness=FreshnessView(state=verdict.state.value, reason=verdict.reason,
                                    detail=verdict.detail, age_seconds=verdict.age_seconds,
                                    threshold_seconds=verdict.threshold_seconds,
                                    session=verdict.session.state),
            last_closed_candle=snap.last_closed.get(symbol),
            open_gaps=len(snap.gaps.get(symbol, [])),
            origin=_origin(ctx) if verdict.current else DataOrigin.UNAVAILABLE.value,
        ))  # fmt: skip
    return views


def _bar(candle: Candle) -> BarView:
    return BarView(time=candle.open_time, open=float(candle.open), high=float(candle.high),
                   low=float(candle.low), close=float(candle.close),
                   tick_volume=float(candle.volume))  # fmt: skip


@router.get("/crypto/{symbol}/bars", response_model=BarsView)
async def crypto_bars(
    symbol: str,
    ctx: Ctx,
    timeframe: Annotated[str, Query(pattern=TIMEFRAMES)] = "M15",
    count: Annotated[int, Query(ge=10, le=500)] = 200,
) -> BarsView | JSONResponse:
    """Closed candles and the forming one, read from Binance's public klines (cached 2 s)."""
    feed = ctx.binance
    name = symbol.upper()
    if name not in feed.symbols:
        return JSONResponse({"error": "unknown_instrument"}, 404)
    state = feed.snapshot.state.value

    def missing(detail: str) -> BarsView:
        return BarsView(instrument=name, broker_symbol=name, timeframe=timeframe, state=state,
                        origin=DataOrigin.UNAVAILABLE.value, available=False, detail=detail,
                        bars=[])  # fmt: skip

    if not feed.active:
        return missing(feed.snapshot.detail)
    try:
        closed, forming = await feed.live_bars(name, timeframe, count)
    except BinanceError as error:  # the reason, never an empty series shown as data
        return missing(f"candles unavailable: {error}")
    if not closed:
        return missing("Binance returned no closed candles")
    return BarsView(instrument=name, broker_symbol=name, timeframe=timeframe, state=state,
                    origin=DataOrigin.MARKET.value, available=True, detail=None,
                    bars=[_bar(c) for c in closed],
                    forming=_bar(forming) if forming else None)  # fmt: skip


@router.get("/crypto/ticks", response_model=LiveTicksView)
def crypto_ticks(ctx: Ctx) -> LiveTicksView:
    """The feed's latest best bid / ask per symbol (read every 2 s; no extra Binance call)."""
    feed = ctx.binance
    snap = feed.snapshot
    now = datetime.now(UTC)
    ticks = []
    for symbol in feed.symbols:
        quote = snap.quotes.get(symbol)
        verdict = feed.verdict(symbol)
        if quote is None or not verdict.current:
            detail = verdict.detail if quote is not None else snap.detail
            ticks.append(LiveTickView(instrument=symbol, broker_symbol=symbol, bid=None, ask=None,
                                      time=quote.time if quote else None, age_seconds=None,
                                      available=False, detail=detail, freshness=verdict.state.value))  # fmt: skip
            continue
        ticks.append(LiveTickView(instrument=symbol, broker_symbol=symbol, bid=quote.bid,
                                  ask=quote.ask, time=quote.time, available=True, detail=None, freshness=verdict.state.value,
                                  age_seconds=round((now - quote.time).total_seconds(), 3)))  # fmt: skip
    return LiveTicksView(state=snap.state.value, origin=_origin(ctx), observed_at=now, ticks=ticks)


@router.get("/crypto/strategy")
def crypto_strategy(ctx: Ctx) -> dict[str, Any]:
    """Crypto plan phase 2: the daily trend decision per coin and the three PAPER ledgers."""
    from maq_api.services import signal_paper

    view: dict[str, Any] = ctx.strategy.view()
    with ctx.database.session() as db:
        view["ledgers"] = {
            ledger: {k: v for k, v in signal_paper.risk_state(db, engine=ledger).items()
                     if k != "positions"}
            for ledger in signal_paper.CRYPTO_LEDGERS
        }  # fmt: skip
        for ledger, summary in view["ledgers"].items():
            closed = signal_paper.view(db, ctx.analysis.crypto or ctx.monitor, engine=ledger)
            summary.update(closed_trades=closed["closed_trades"], win_rate=closed["win_rate"],
                           realized_pnl=closed["realized_pnl"], by_reason=closed["by_reason"])  # fmt: skip
    return view


@router.get("/crypto/health")
def crypto_health(ctx: Ctx) -> dict[str, Any]:
    """Transport, clock, weight budget and candle bookkeeping of the Binance feed."""
    return ctx.binance.health()
