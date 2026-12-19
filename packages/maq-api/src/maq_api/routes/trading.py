"""Broker link, market data, positions, deals, paper results and the risk centre (read-only).

There is deliberately no route here (or anywhere in the API) that places,
closes, modifies or cancels an order: the monitor only holds a
``ReadOnlyBroker``. ``tests`` enumerate the routes to keep it that way.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select

from maq_api.context import file_json
from maq_api.db.models import MarketSnapshot, RiskEvaluation, Signal, SystemEvent
from maq_api.market_provenance import GATEWAY_SOURCE, AccountIdentity, active_server, server_clause
from maq_api.market_source import PRIMARY, SourceUnavailable
from maq_api.routes.deps import Ctx, Db
from maq_api.schemas import (
    BarsView,
    BarView,
    BrokerView,
    DealsView,
    DealView,
    DiagnosticStep,
    GatewayDiagnostics,
    LiveTicksView,
    LiveTickView,
    MarketSourceView,
    MarketView,
    PaperView,
    PositionsView,
    PositionView,
    RiskOverview,
    SnapshotView,
    SymbolSpecView,
)
from maq_api.services.freshness import classify
from maq_api.status import ConnectionState, DataOrigin, EventCategory, Severity
from maq_api.views import (
    broker_view,
    event_view,
    execution_view,
    kill_switch_view,
    paper_view,
    quote_views,
    risk_view,
    start_of_day,
)
from maq_brokers.gateway import HistoryUnsupported
from maq_core.config import HARD_LIMITS
from maq_core.domain import Timeframe

router = APIRouter(tags=["trading monitor"])


@router.get("/broker", response_model=BrokerView)
def get_broker(ctx: Ctx) -> BrokerView:
    return broker_view(ctx)


@router.get("/market", response_model=MarketView)
def get_market(ctx: Ctx) -> MarketView:
    """Quotes with an explicit freshness: fresh / stale / market_closed / unavailable (UTC)."""
    quotes = quote_views(ctx)
    summary: dict[str, int] = {}
    for quote in quotes:
        summary[quote.freshness] = summary.get(quote.freshness, 0) + 1
    return MarketView(
        broker_state=ctx.monitor.snapshot.state.value,
        stale_after_seconds=ctx.settings.stale_after_seconds,
        instruments=quotes,
        summary=summary,
        server_time=ctx.monitor.snapshot.server_time,
    )


@router.get("/market/specs", response_model=list[SymbolSpecView])
def market_specs(ctx: Ctx) -> list[SymbolSpecView]:
    """Symbol specifications read from the broker (only while connected to a DEMO account)."""
    snap = ctx.monitor.snapshot
    connected, _, origin = _live(ctx)
    out = []
    for instrument in ctx.monitor.instruments:
        quote = snap.quotes.get(instrument)
        spec = snap.specs.get(instrument) if connected else None
        if spec is None:
            out.append(SymbolSpecView(instrument=instrument, broker_symbol=quote.broker_symbol if quote else None,
                                      available=False, origin=DataOrigin.UNAVAILABLE.value))  # fmt: skip
            continue
        from maq_api.services.signal_paper import TICK_VALUE_TOLERANCE, contract_tick_value

        mid = ((quote.bid or 0) + (quote.ask or 0)) / 2 if quote else 0.0
        currency = snap.account.currency if snap.account else None
        derived = contract_tick_value(spec, currency, mid)
        reported = spec.get("tick_value")
        consistent = (None if derived is None or not reported
                      else abs(float(reported) - derived) / derived <= TICK_VALUE_TOLERANCE)  # fmt: skip
        out.append(
            SymbolSpecView(
                tick_size=spec.get("tick_size"), tick_value_contract=derived,
                tick_value_consistent=consistent,
                instrument=instrument, broker_symbol=spec.get("symbol"), available=True,
                digits=spec.get("digits"), point=spec.get("point"),
                contract_size=spec.get("contract_size"), volume_min=spec.get("volume_min"),
                volume_max=spec.get("volume_max"), volume_step=spec.get("volume_step"),
                tick_value=spec.get("tick_value"), currency_profit=spec.get("currency_profit") or None,
                trade_allowed_by_broker=spec.get("trade_allowed"), origin=origin,
            )
        )  # fmt: skip
    return out


@router.get("/market/specs/{instrument}/diagnostics")
def symbol_diagnostics(instrument: str, ctx: Ctx) -> JSONResponse:
    """MT5's own tick-value fields and ``order_calc_profit`` results, compared (read-only).

    ``order_calc_profit`` only computes in the terminal; no order is created or sent.
    """
    from statistics import median

    from maq_api.services.signal_paper import TICK_VALUE_TOLERANCE, contract_tick_value

    snap = ctx.monitor.snapshot
    quote = snap.quotes.get(instrument.upper())
    if quote is None or not quote.broker_symbol:
        return JSONResponse({"error": "unknown_instrument"}, 404)
    status, body = ctx.gateway_admin.symbol_diagnostics(quote.broker_symbol)
    if status != 200:
        return JSONResponse({"error": "gateway_error", "status": status, "detail": body}, 502)
    fields = body.get("fields") or {}
    currency = snap.account.currency if snap.account else None
    spec = {
        "tick_size": fields.get("trade_tick_size"),
        "contract_size": fields.get("trade_contract_size"),
        "currency_profit": fields.get("currency_profit"),
        "currency_base": fields.get("currency_base"),
    }
    mid = (float(body.get("bid") or 0) + float(body.get("ask") or 0)) / 2
    contract = contract_tick_value(spec, currency, mid)
    implied = [
        float(r["implied_tick_value"])
        for r in body.get("calc") or []
        if isinstance(r.get("implied_tick_value"), int | float)
    ]
    mt5_value = median(implied) if implied else None

    def close(a: object, b: float | None) -> bool | None:
        if not isinstance(a, int | float) or b is None or b == 0:
            return None
        return abs(float(a) - b) / b <= TICK_VALUE_TOLERANCE

    reported = fields.get("trade_tick_value")
    matches = {
        "trade_tick_value": close(reported, mt5_value),
        "trade_tick_value_profit": close(fields.get("trade_tick_value_profit"), mt5_value),
        "trade_tick_value_loss": close(fields.get("trade_tick_value_loss"), mt5_value),
        "contract": close(contract, mt5_value),
    }
    if mt5_value is None:
        verdict = "MT5 did not compute a profit (order_calc_profit returned nothing)"
    elif matches["contract"] and not matches["trade_tick_value"]:
        verdict = (
            "MT5's own calculation agrees with tick size x contract, not with the "
            "trade_tick_value field: the field is wrong; sizing on the contract value is right"
        )
    elif matches["trade_tick_value"] and matches["contract"]:
        verdict = "all values agree"
    elif matches["trade_tick_value"]:
        verdict = "MT5's calculation agrees with trade_tick_value, not with the contract"
    else:
        verdict = "MT5's calculation agrees with neither value: do not trade this symbol"
    return JSONResponse(
        {
            **body,
            "instrument": instrument.upper(),
            "account_currency": currency,
            "tick_value_contract": contract,
            "tick_value_mt5_calc": mt5_value,
            "matches": matches,
            "verdict": verdict,
            "note": "order_calc_profit only computes in the terminal; no order was sent",
        }
    )


# POST: it records an event (GET handlers have no side effects; ADR-0015 §3).
@router.post("/gateway/diagnostics", response_model=GatewayDiagnostics)
async def gateway_diagnostics(ctx: Ctx) -> GatewayDiagnostics:
    """Run the step-by-step backend → gateway check now (read-only requests only)."""
    steps = await ctx.monitor.diagnose()
    endpoint = ctx.monitor.endpoint
    with ctx.database.session() as session:
        failed = [s["name"] for s in steps if s["ok"] is False]
        ctx.recorder.record(
            session, EventCategory.BROKER, Severity.WARNING if failed else Severity.INFO,
            "gateway_diagnostics", "gateway diagnostics: " + ("failed at " + ", ".join(failed) if failed else "all passed"),
            details={"steps": [{"name": s["name"], "ok": s["ok"]} for s in steps]},
        )  # fmt: skip
    return GatewayDiagnostics(
        ran_at=datetime.now(UTC),
        configured=ctx.monitor.configured,
        endpoint_transport=endpoint.transport if endpoint else None,
        steps=[DiagnosticStep.model_validate(s) for s in steps],
        passed=bool(steps) and all(s["ok"] is not False for s in steps),
    )


@router.get("/market/{instrument}/history", response_model=list[SnapshotView])
def market_history(
    instrument: str,
    db: Db,
    ctx: Ctx,
    limit: Annotated[int, Query(ge=1, le=2000)] = 300,
    server: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9 ._()\-]{1,128}$")] = None,
) -> list[SnapshotView]:
    """Recorded quotes. MT5 gateway rows are of ONE broker server (v03.4.8, F-02): the named
    one, else the account the monitor observes, else the active DEMO account's; rows of unknown
    provenance (recorded before migration 0013) are not shown. Rows of other sources (Binance)
    are not broker-scoped."""
    identity = ctx.monitor.snapshot.identity
    chosen = server or (identity.server if identity else None) or active_server(db)
    rows = db.scalars(
        select(MarketSnapshot)
        .where(MarketSnapshot.instrument == instrument.upper(),
               or_(MarketSnapshot.source != GATEWAY_SOURCE, server_clause(chosen)))
        .order_by(MarketSnapshot.observed_at.desc())
        .limit(limit)
    )  # fmt: skip
    return [SnapshotView.model_validate(row) for row in reversed(list(rows))]


def market_source(ctx: Ctx, identity: AccountIdentity | None, terminal_id: str) -> MarketSourceView | None:
    if identity is None:
        return None
    return MarketSourceView(terminal_id=terminal_id, broker_server=identity.server, account_login_masked=identity.login_masked,
                            account_type=ctx.markets.kept_type(terminal_id, identity.server, identity.login_masked))  # fmt: skip


#: OD-47: one terminal per engine. A chart names the terminal it wants; another one is never shown instead.
Terminal = Annotated[str, Query(pattern=r"^[a-z0-9][a-z0-9-]{1,31}$")]


@router.get("/charts/{portfolio}")
def trade_chart(portfolio: Literal["intraday", "scalping"], ctx: Ctx, db: Db, response: Response) -> dict[str, Any]:
    """One PAPER portfolio for its chart page: source, positions with their levels and evidence, result and drawdown."""
    from maq_api.services import trade_views

    response.headers["Cache-Control"] = "no-store"
    return trade_views.view(db, ctx, portfolio)


BAR_TIMEFRAMES = "^(M1|M5|M15|M30|H1|H4|D1)$"


@router.get("/market/{instrument}/bars", response_model=BarsView)
async def market_bars(
    instrument: str,
    ctx: Ctx,
    timeframe: Annotated[str, Query(pattern=BAR_TIMEFRAMES)] = "M15",
    count: Annotated[int, Query(ge=10, le=500)] = 200,
    terminal: Terminal = PRIMARY,
    before: Annotated[datetime | None, Query()] = None,
) -> BarsView:
    """Completed OHLC bars of the terminal's MT5 DEMO account, read through the monitor's read-only broker.

    Nothing is stored and no order path is involved (the broker is a ``ReadOnlyBroker``).
    Without a connected DEMO account the answer is ``available: false`` with the reason.
    """
    name = instrument.upper()
    try:
        monitor = ctx.markets.monitor(terminal)
    except SourceUnavailable as error:
        return BarsView(instrument=name, broker_symbol=None, timeframe=timeframe, state="not_configured",
                        origin=DataOrigin.UNAVAILABLE.value, available=False, detail=str(error), bars=[])  # fmt: skip
    connected, state, origin = _live(ctx, monitor)
    snap = monitor.snapshot
    quote = snap.quotes.get(name)

    def missing(detail: str, symbol: str | None = None) -> BarsView:
        return BarsView(instrument=name, broker_symbol=symbol, timeframe=timeframe, state=state,
                        origin=DataOrigin.UNAVAILABLE.value, available=False, detail=detail,
                        bars=[])  # fmt: skip

    hold = monitor.held()  # an account switch began since the last poll
    if not connected or hold is not None:
        return missing(hold or snap.detail or f"the MT5 gateway is {state.replace('_', ' ')}")
    if snap.account is None or snap.account.kind.value != "demo":
        return missing("bars are read from a DEMO account only")
    if quote is None or not quote.broker_symbol:
        return missing(f"{name} is not offered by the broker")
    broker = monitor._broker  # the monitor's ReadOnlyBroker (as the analysis uses it)
    if broker is None:
        return missing("the MT5 link is not open yet", quote.broker_symbol)
    identity = snap.identity
    if before is not None and (before.tzinfo is None or not 1990 <= before.year < 2100):
        return missing("before needs a time zone and a usual year", quote.broker_symbol)
    try:
        if before is not None:  # older candles for the operator's eyes: shown, never stored or exported
            rows = (await broker.bars_before(quote.broker_symbol, Timeframe(timeframe), before, count))["bars"]
        else:
            rows = await broker.bars(quote.broker_symbol, Timeframe(timeframe), count)
    except HistoryUnsupported:
        return missing("older candles need a newer MT5 gateway", quote.broker_symbol)
    except Exception as error:  # the reason, never an empty series shown as data
        return missing(f"bars unavailable ({type(error).__name__})", quote.broker_symbol)
    bars = [BarView(time=b.time, open=b.open, high=b.high, low=b.low, close=b.close,
                    tick_volume=b.tick_volume) for b in rows]  # fmt: skip
    forming = None if before is not None else await _forming_bar(broker, quote.broker_symbol, timeframe, bars)
    after = await monitor.read_identity()  # asked at the terminal, after the reads
    if identity is None or not identity.same_account(after):
        return missing("the MT5 account changed while the bars were read" if after is not None
                       else "the MT5 account could not be confirmed after the bars were read", quote.broker_symbol)  # fmt: skip
    return BarsView(instrument=name, broker_symbol=quote.broker_symbol, timeframe=timeframe,
                    state=state, origin=origin, available=True, detail=None, bars=bars,
                    forming=forming, source=market_source(ctx, identity, terminal))  # fmt: skip


async def _forming_bar(
    broker: Any, symbol: str, timeframe: str, bars: list[BarView]
) -> BarView | None:
    """The bar still open after the last completed one (bar_context.forming_bar), or None.

    Built from the completed M1 bars since its open and the live bid; any failure leaves it out.
    """
    from maq_api.services import bar_context

    minutes = bar_context.timeframe_minutes(timeframe)
    if not bars or minutes is None or minutes > bar_context.MAX_FORMING_MINUTES:
        return None
    try:
        tick = await broker.tick(symbol)
        m1 = await broker.bars(symbol, Timeframe.M1, minutes) if minutes > 1 else []
    except Exception:
        return None
    built = bar_context.forming_bar(bars[-1].time, timeframe, m1, tick.bid, tick.time)
    if built is None:
        return None
    return BarView(time=built["time"], open=built["open"], high=built["high"], low=built["low"],
                   close=built["close"], tick_volume=built["tick_volume"])  # fmt: skip


@router.get("/market/ticks", response_model=LiveTicksView)
async def market_ticks(ctx: Ctx, terminal: Terminal = PRIMARY) -> LiveTicksView:
    """Fresh quotes of every instrument of one terminal's monitor, read from that terminal now (read-only).

    The dashboard polls this about once a second to draw the live price on its charts; the
    monitor's own snapshot (``/market``) keeps its slower poll and its freshness rules.
    """
    now = datetime.now(UTC)
    try:
        monitor = ctx.markets.monitor(terminal)
    except SourceUnavailable:
        return LiveTicksView(state="not_configured", origin=DataOrigin.UNAVAILABLE.value, observed_at=now, ticks=[])
    connected, state, origin = _live(ctx, monitor)
    snap = monitor.snapshot
    broker = monitor._broker  # the monitor's ReadOnlyBroker
    usable = (
        connected
        and broker is not None
        and snap.account is not None
        and snap.account.kind.value == "demo"
    )
    ticks: list[LiveTickView] = []
    for name in monitor.instruments:
        quote = snap.quotes.get(name)
        symbol = quote.broker_symbol if quote else None

        def missing(detail: str, symbol: str | None = symbol, name: str = name) -> LiveTickView:
            return LiveTickView(instrument=name, broker_symbol=symbol, bid=None, ask=None, time=None,
                                age_seconds=None, available=False, detail=detail, freshness="unavailable")  # fmt: skip

        if not usable:
            ticks.append(missing(snap.detail or f"the MT5 gateway is {state.replace('_', ' ')}"))
            continue
        if not symbol:
            ticks.append(missing(f"{name} is not offered by the broker"))
            continue
        try:
            tick = await broker.tick(symbol)
        except Exception as error:
            ticks.append(missing(f"tick unavailable ({type(error).__name__})"))
            continue
        verdict = classify(name, tick.time, threshold_seconds=monitor.threshold(name),
                           connected=monitor.held() is None, server_offset_hours=monitor.server_offset_hours())  # fmt: skip
        ticks.append(LiveTickView(instrument=name, broker_symbol=symbol, bid=tick.bid, ask=tick.ask,
                                  time=tick.time, available=True, detail=None, freshness=verdict.state.value,
                                  age_seconds=round((now - tick.time).total_seconds(), 3)))  # fmt: skip
    return LiveTicksView(state=state, origin=origin if usable else DataOrigin.UNAVAILABLE.value,
                         observed_at=now, ticks=ticks, source=market_source(ctx, snap.identity, terminal) if usable else None)  # fmt: skip


def _live(ctx: Ctx, monitor: Any = None) -> tuple[bool, str, str]:
    snap = (monitor or ctx.monitor).snapshot
    connected = snap.state in (ConnectionState.CONNECTED, ConnectionState.STALE)
    origin = snap.origin.value if connected else DataOrigin.UNAVAILABLE.value
    return connected, snap.state.value, origin


@router.get("/trading/positions", response_model=PositionsView)
def get_positions(ctx: Ctx) -> PositionsView:
    connected, state, origin = _live(ctx)
    positions = ctx.monitor.snapshot.positions
    if not connected or positions is None:
        detail = ctx.monitor.snapshot.positions_error or ctx.monitor.snapshot.detail
        return PositionsView(state=state, origin=DataOrigin.UNAVAILABLE.value, available=False,
                             detail=detail or "positions unknown", items=[])  # fmt: skip
    items = [
        PositionView(
            position_id=p.position_id, symbol=p.symbol, side=p.side.value, volume=p.volume,
            open_price=p.open_price, open_time=p.open_time, sl=p.sl, tp=p.tp,
            profit=p.profit, magic=p.magic,
        )
        for p in positions
    ]  # fmt: skip
    return PositionsView(state=state, origin=origin, available=True, detail=None, items=items)


@router.get("/trading/deals", response_model=DealsView)
def get_deals(ctx: Ctx) -> DealsView:
    connected, state, origin = _live(ctx)
    deals = ctx.monitor.snapshot.deals
    if not connected or deals is None:
        detail = ctx.monitor.snapshot.deals_error or ctx.monitor.snapshot.detail
        return DealsView(state=state, origin=DataOrigin.UNAVAILABLE.value, available=False,
                         detail=detail or "deal history unknown", items=[])  # fmt: skip
    items = [
        DealView(
            position_id=d.position_id, symbol=d.symbol, side=d.side.value, volume=d.volume,
            open_price=d.open_price, close_price=d.close_price, open_time=d.open_time,
            close_time=d.close_time, profit=d.profit,
            reason=d.reason.value,
        )
        for d in reversed(deals)
    ]  # fmt: skip
    return DealsView(state=state, origin=origin, available=True, detail=None, items=items)


@router.get("/paper", response_model=PaperView)
def get_paper(ctx: Ctx, db: Db) -> PaperView:
    return paper_view(ctx, db)


@router.get("/paper/signals")
def get_signal_paper(
    ctx: Ctx,
    db: Db,
    engine: Annotated[str, Query(pattern="^(mt5|binance_spot|binance_rule|binance_veto)$")] = "mt5",
) -> dict[str, Any]:
    """PAPER positions opened from approved real AI signals (plan step 3). Never broker orders.

    ``engine=binance_spot``: the separate crypto PAPER ledger (Phase 3.5, long only, USDT).
    """
    from maq_api.services import signal_paper

    if engine in signal_paper.CRYPTO_LEDGERS:
        market = ctx.analysis.crypto or ctx.monitor
        return signal_paper.view(db, market, engine=engine)
    return signal_paper.view(db, ctx.monitor)


@router.get("/paper-demo/ledger")
def get_execution_ledger(
    db: Db,
    mode: Annotated[
        str | None,
        Query(
            pattern="^(exploratory_paper|ea_experimental_paper|ea_qualified_paper|ai_signal_paper|demo)$"
        ),
    ] = None,
    strategy_version: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    terminal: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
) -> dict[str, Any]:
    """F10: every PAPER / DEMO row in one bounded, paginated read model (``techi-paper-demo-ledger/1``), tagged with its
    mode and source table; totals per mode only (simulated and broker-executed amounts are never summed). Read only."""
    from fastapi import HTTPException

    from maq_api import messages
    from maq_api.services import paper_demo_ledger

    try:
        return paper_demo_ledger.read(db, mode=mode, strategy_version=strategy_version, terminal=terminal,
                                      limit=limit, cursor=cursor)  # fmt: skip
    except paper_demo_ledger.CursorError:
        text, ref = messages.coded("ledger.invalid_cursor")
        raise HTTPException(
            422, detail={"error": "invalid_cursor", "message": text, "message_msg": ref}
        ) from None


@router.get("/risk", response_model=RiskOverview)
def get_risk(ctx: Ctx, db: Db) -> RiskOverview:
    config = ctx.config()
    today = start_of_day()
    counts = dict(
        db.execute(
            select(RiskEvaluation.outcome, func.count())
            .where(RiskEvaluation.created_at >= today)
            .group_by(RiskEvaluation.outcome)
        ).all()
    )
    recent = db.scalars(select(RiskEvaluation).order_by(RiskEvaluation.created_at.desc()).limit(25))
    safety_events = db.scalars(
        select(SystemEvent)
        .where(
            SystemEvent.category.in_([EventCategory.SAFETY.value, EventCategory.KILL_SWITCH.value])
        )
        .order_by(SystemEvent.id.desc())
        .limit(25)
    )
    refused = db.scalar(
        select(func.count()).select_from(Signal).where(Signal.execution_status == "refused")
    )
    snap = ctx.monitor.snapshot
    positions = snap.positions
    if positions is None:
        exposure = {"available": False, "detail": snap.positions_error or snap.detail
                    or "no broker connection", "origin": DataOrigin.UNAVAILABLE.value}  # fmt: skip
    else:
        by_symbol: dict[str, float] = {}
        for p in positions:
            signed = p.volume if p.side.value == "BUY" else -p.volume
            by_symbol[p.symbol] = by_symbol.get(p.symbol, 0.0) + signed
        exposure = {
            "available": True,
            "origin": snap.origin.value,
            "open_positions": len(positions),
            "net_lots_by_symbol": by_symbol,
            "max_concurrent_positions": (
                config.risk.account_level.max_concurrent_positions if config else None
            ),
        }  # fmt: skip
    from collections import Counter
    from datetime import timedelta

    from maq_api.services.analysis import _daily_stats

    week = datetime.now(UTC) - timedelta(days=7)
    reasons: Counter[str] = Counter()
    for evaluation in db.scalars(
        select(RiskEvaluation).where(
            RiskEvaluation.created_at >= week, RiskEvaluation.outcome == "rejected"
        )
    ):
        reasons.update(str(n) for n in (evaluation.notes or {}).get("notes", []))
    live_daily = None
    if snap.account is not None and snap.deals is not None:
        stats = _daily_stats(snap)
        limit = config.risk.daily_level.daily_loss_limit if config else None
        live_daily = {**stats, "daily_loss_limit": limit, "origin": snap.origin.value,
                      "as_of": snap.account_at.isoformat() if snap.account_at else None}  # fmt: skip
    daily = file_json(ctx.state_file("daily"))
    account_state = file_json(ctx.state_file("account"))
    return RiskOverview(
        execution=execution_view(),
        kill_switch=kill_switch_view(ctx),
        enforcement_enabled=config.risk.enforcement.enabled if config else None,
        limits=(
            config.risk.model_dump(
                mode="json", include={"trade_level", "daily_level", "account_level"}
            )
            if config
            else None
        ),
        hard_limits=asdict(HARD_LIMITS),
        sizing=(
            {
                "use_risk_sizing": config.execution.use_risk_sizing,
                "use_signal_volume": config.execution.use_signal_volume,
                "default_volume": config.execution.default_volume,
                "per_trade_risk": config.risk.trade_level.per_trade_risk,
                "rule": "lot size from the risk budget and stop distance; an LLM volume can "
                "only shrink it; a failed size never falls back to a default lot",
            }
            if config
            else None
        ),
        breakers=config.risk.breakers.model_dump(mode="json") if config else None,
        config_error=ctx.config_error,
        daily={**daily, "source": ctx.state_file("daily").name} if daily else None,
        account_state=(
            {**account_state, "source": ctx.state_file("account").name} if account_state else None
        ),
        exposure=exposure,
        decisions_today={
            "approved": int(counts.get("approved", 0)),
            "rejected": int(counts.get("rejected", 0)),
            "not_applicable": int(counts.get("not_applicable", 0)),
        },
        recent_decisions=[risk_view(r) for r in recent],
        safety_events=[event_view(e) for e in safety_events],
        refused_executions=int(refused or 0),
        live_daily=live_daily,
        rejection_reasons=dict(reasons.most_common(12)),
    )
