"""The scheduler modes inside ``AnalysisScheduler`` (MT5 profile only).

``AnalysisScheduler._tick`` keeps the v03.4.11 code for FIXED_INTERVAL (the default; nothing here
runs then except ``after_tick``, which does nothing unless ``context_enabled``). For EVENT_DRIVEN and
ADAPTIVE_HYBRID it hands the tick to ``ModeRunner.tick`` AFTER its own first gates (schedule on,
kill switch, server ceiling + panel switch), so those gates are shared, never duplicated.

``ModeRunner.tick``:

1. For each schedule instrument: read the closed bars of the scanned timeframes from the read-only
   gateway (only when a new bar can have closed since the last scan, and never in a closed session
   without a current price: ``freshness.closed``, SCH-1),
   take the quote and the symbol spec from the market monitor (no extra read), and ``scanner.scan``.
   An MT5 account switch (``monitor.held()``) or a missing gateway skips the scan.
2. Store the new events (``scheduler_scan_events``, unique ``dedup_key``).
3. ``gate.decide``; the decision code is stored on the candidate's event and in the mode state.
4. ``start``: not while the market of the instrument is closed (one event, no gateway read; a periodic
   run stays due, an event keeps its retry budget); else ``AnalysisScheduler._start`` (the same create -> confirm -> submit path, ``sched-``
   key, ``scheduled=True``: every daily limit and the reserve rule apply unchanged). Dry run: the
   start is only virtual (it counts for cooldown / dedup / max per hour, so the log shows what the
   mode would do), and no request is created.

``after_tick`` (any mode, only with ``context_enabled``): builds the ``techi-ai-context/1`` of every
finished scheduled run that carries ``context_features`` and has no context yet, stores it, and calls
the ``ContextSender`` only when a HYBRID assignment exists for the symbol (no-op otherwise).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AiMarketContext,
    AnalysisRequest,
    AnalysisRun,
    FactoryStrategyVersion,
    FusionDecision,
    SchedulerScanEvent,
    Signal,
    SignalPaperTrade,
)
from maq_api.scheduling import context as ctxmod
from maq_api.scheduling import gate, scanner, state_aware
from maq_api.scheduling import settings as modes

log = logging.getLogger(__name__)

SCAN_BARS = 300
MAX_STRATEGY_BARS = 1000
KEEP_STARTS = 20
KEEP_TRIGGERS = 50
TERMINAL = ("completed", "partial", "failed")


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when else None


def _dt(value: Any) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def features_from_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
    """The context features of an analysis snapshot (50 completed bars, the quote, the units)."""
    rates = snapshot.get("rates") or []
    bars = []
    for r in rates:
        when = _dt(r.get("time"))
        if when is None:
            return None
        bars.append(scanner.ScanBar(when, float(r["open"]), float(r["high"]), float(r["low"]),
                                    float(r["close"])))  # fmt: skip
    feat = scanner.features(bars, min_bars=50)
    info = snapshot.get("symbol_info") or {}
    tick = snapshot.get("tick") or {}
    units = snapshot.get("stop_units") or {}
    out: dict[str, Any] = {k: v for k, v in (feat or {}).items() if k != "_prev"}
    bid, ask = tick.get("bid"), tick.get("ask")
    out.update({
        "basis": f"analysis_snapshot_{len(bars)}_bars",
        "digits": info.get("digits"), "point": info.get("point"),
        "reference_price": round((bid + ask) / 2, 10) if isinstance(bid, int | float)
        and isinstance(ask, int | float) else None,
        "atr14_price": units.get("atr14_price"), "pip_size": units.get("pip_size"),
    })  # fmt: skip
    return out


def hybrid_assignment_exists(db: Session, symbol: str) -> bool:
    """An active HYBRID EA assignment for ``symbol`` (v03.5.0 integration: the EA bridge's
    ``ea_assignments``; archived portfolios excluded). An AI context is only sent for these."""
    from maq_api.ea import service as ea_service  # local: the EA bridge imports the scheduler types

    return symbol in ea_service.hybrid_symbols(db)


class ModeRunner:
    def __init__(self, scheduler: Any) -> None:
        self.scheduler = scheduler
        self.ctx = scheduler.ctx

    # ------------------------------------------------------------------ scanning
    async def _scan(self, db: Session, instrument: str, cfg: dict[str, Any], analysis_tf: str,
                    state: dict[str, Any], now: datetime) -> list[scanner.ScanEvent]:  # fmt: skip
        monitor = self.ctx.monitor
        broker = getattr(monitor, "_broker", None)
        snap = monitor.snapshot
        if broker is None or monitor.held() is not None:
            return []
        from maq_api.services.freshness import closed
        from maq_api.services.market import resolve_symbol
        from maq_core.domain import Timeframe

        symbol = resolve_symbol(instrument, snap.available_symbols, monitor.settings.symbol_map)
        spec = snap.specs.get(instrument) or {}
        point = float(spec.get("point") or 0.0)
        if symbol is None or not point > 0:
            return []
        strategies = self._strategies(db, instrument)
        timeframes = sorted({cfg["entry_timeframe"], *cfg["context_timeframes"], analysis_tf},
                            key=lambda tf: scanner.TIMEFRAME_MINUTES[tf])  # fmt: skip
        sym_state: dict[str, Any] = dict((state.get("scan") or {}).get(instrument) or {})
        bars: dict[str, list[scanner.ScanBar]] = {}
        for tf in [] if closed(monitor.verdict(instrument, now=now)) else timeframes:
            last = _dt((sym_state.get("last_bar") or {}).get(tf))
            step = timedelta(minutes=scanner.TIMEFRAME_MINUTES[tf])
            if last is not None and now < last + 2 * step:
                continue  # no newer bar can have closed: no read
            need = max([SCAN_BARS] + [self._ready(s, tf) + 2 for s in strategies])
            # AQ #16: nothing is written before the scan, so end the read transaction and give the
            # pooled connection back while the gateway answers (the session takes one again later)
            db.commit()
            try:
                rows = await broker.bars(symbol, Timeframe(tf), min(need, MAX_STRATEGY_BARS))
            except Exception as error:  # a read failure is not an event; try again next tick
                log.info("scanner could not read %s %s bars: %s", instrument, tf,
                         type(error).__name__)  # fmt: skip
                continue
            bars[tf] = [scanner.ScanBar(b.time, b.open, b.high, b.low, b.close) for b in rows]
        quote_state = snap.quotes.get(instrument)
        quote = None
        if (
            quote_state is not None
            and quote_state.bid
            and quote_state.ask
            and quote_state.quote_time
        ):
            verdict = monitor.verdict(instrument, now=now)
            if verdict.current:
                quote = scanner.Quote(quote_state.bid, quote_state.ask, quote_state.quote_time)
        verdict = monitor.verdict(instrument, now=now)
        latest = db.scalars(select(AiMarketContext).where(AiMarketContext.symbol == instrument)
                            .order_by(AiMarketContext.created_at.desc()).limit(1)).first()  # fmt: skip
        inp = scanner.ScanInput(
            instrument, now, bars, point, quote,
            market_open=verdict.session.state == "open",
            strategies=strategies,
            context_id=latest.id if latest is not None else None,
            context_expires_at=latest.expires_at if latest is not None else None,
        )  # fmt: skip
        events, new_state = scanner.scan(inp, sym_state, cfg)
        state.setdefault("scan", {})[instrument] = new_state
        return events

    @staticmethod
    def _ready(ref: scanner.StrategyRef, tf: str) -> int:
        if ref.spec.timeframe != tf:
            return 0
        from maq_api.factory import indicators as ind

        return max((ind.ready_from(i.kind, i.period) for i in ref.spec.indicators.values()),
                   default=0) + 60  # fmt: skip

    def _strategies(self, db: Session, instrument: str) -> list[scanner.StrategyRef]:
        from maq_api.factory.registry import readable

        out = []
        for row in db.scalars(select(FactoryStrategyVersion).where(
                FactoryStrategyVersion.instrument == instrument)):  # fmt: skip
            spec = readable(row)
            if spec is not None and spec.timeframe in modes.SCAN_TIMEFRAMES:
                out.append(scanner.StrategyRef(row.id, row.strategy_id, spec))
        return out

    @staticmethod
    def _store_events(db: Session, events: list[scanner.ScanEvent], mode: str) -> None:
        if not events:
            return
        keys = [e.dedup_key for e in events]
        known = set(db.scalars(select(SchedulerScanEvent.dedup_key)
                               .where(SchedulerScanEvent.dedup_key.in_(keys))))  # fmt: skip
        for event in events:
            if event.dedup_key in known:
                continue
            known.add(event.dedup_key)
            db.add(SchedulerScanEvent(
                dedup_key=event.dedup_key[:200], symbol=event.symbol, timeframe=event.timeframe,
                kind=event.kind, direction=event.direction, at=event.at, bar_time=event.bar_time,
                detail=_finite(event.detail), mode=mode))  # fmt: skip

    # ------------------------------------------------------------------ the tick
    async def tick(self, config: dict[str, Any], now: datetime) -> str:
        from maq_api.services import analysis_schedule
        from maq_api.services.analysis import EXTRA_AGENTS

        service = self.ctx.analysis
        with self.ctx.database.session() as db:
            cfg = modes.load(db)
            mode = modes.Mode(cfg["mode"])
            state = modes.state(db)
            events: list[scanner.ScanEvent] = []
            for instrument in config["instruments"]:
                if service.market_for(instrument)[0] != "mt5":
                    continue
                events += await self._scan(db, instrument, cfg, config["timeframe"], state, now)
            self._store_events(db, events, mode.value)
            db.flush()
            starts = [d for d in (_dt(s) for s in state.get("starts") or []) if d is not None]
            since = _dt(state.get("mode_since"))
            if since is not None and now - since < timedelta(hours=1):  # starts of the mode before this one count as well
                starts += [at for at in analysis_schedule.starts_after(db, now - timedelta(hours=1)) if at < since]
            agents = [a for a in config["agents"] if a not in EXTRA_AGENTS]  # a fifth agent is left out, never waited for
            blocked = service.usage_limits(db, agents, scheduled=True)
            if blocked:  # one provider at its limit is left out of the run; too few left still stops it here
                left, _ = service.scheduled_panel(db, list(config["agents"]))
                blocked = {a: why for a, why in blocked.items() if a in left}
            decision = gate.decide(gate.GateInput(
                mode=mode, settings=cfg, now=now, events=events,
                analysis_timeframe=config["timeframe"],
                busy=service.active(db) is not None,
                runs_today=analysis_schedule.runs_today(db, now),
                max_runs_per_day=int(config["max_runs_per_day"]), starts=starts,
                last_periodic_at=_dt(state.get("last_periodic_at")),
                recent_triggers=dict(state.get("triggers") or {}), pending=state.get("pending"),
                account_block="; ".join(f"{k}: {v}" for k, v in blocked.items()) or None,
            ))  # fmt: skip
            before = state.get("state_measure")
            trading, decision = self._refine(
                db, self._instrument_for(config, decision.trigger or {}, events), decision, starts, state, cfg, now)  # fmt: skip
            measured = state.get("state_measure")
            if decision.action == "start" and measured is not None:  # SCH-3: counted below, once the run has really started
                state["state_measure"] = state_aware.renewed(before, now)
            trigger = decision.trigger or {}
            if decision.action != "idle" and trigger.get("events"):
                first = db.scalars(select(SchedulerScanEvent).where(
                    SchedulerScanEvent.dedup_key == trigger["events"][0][:200])).first()  # fmt: skip
                if first is not None and first.decision is None:
                    first.decision = decision.code
            record = {"at": now.isoformat(), "code": decision.code, "detail": decision.detail,
                      "trigger": {k: trigger.get(k) for k in ("kind", "timeframe", "direction",
                                                             "version_id", "key")} if trigger else None}  # fmt: skip
            if decision.action != "idle":
                state["last_decision"] = record
            if decision.code == "dry_run":
                self._started(state, trigger, now)
            if state.get("pending") and not trigger.get("retry"):
                state["pending"] = None  # aged out (the gate only takes a pending retry first)
            modes._put(db, modes.STATE_KEY, state)
            instrument = self._instrument_for(config, trigger, events)
        if decision.action != "start" or instrument is None:
            return f"mode:{decision.code}"
        result = "market_closed" if self.scheduler.market_closed(instrument, now) else await self.scheduler._start(
            instrument, config, now, trigger={
            "mode": mode.value, "kind": trigger.get("kind"), "timeframe": trigger.get("timeframe"),
            "direction": trigger.get("direction"), "version_id": trigger.get("version_id"),
            "key": trigger.get("key"), "retry": bool(trigger.get("retry"))},
            context_enabled=bool(cfg["context_enabled"]), tried=self._tried(trigger))  # fmt: skip
        with self.ctx.database.session() as db:
            state = modes.state(db)
            if result == "started":
                self._started(state, trigger, now)
                state["pending"] = None
                if trading is not None:
                    state["state_key"] = trading.key(trigger)
                if measured is not None:
                    state["state_measure"] = measured
            else:  # nothing was called; maybe retry (never a provider retry)
                attempts = int(trigger.get("attempts") or 0)
                state["pending"] = ({**{k: v for k, v in trigger.items() if k != "retry"},
                                     "attempts": attempts + 1}
                                    if attempts < int(cfg["retry_budget"]) else None)  # fmt: skip
                if trigger.get("events"):  # SCH-2: the event list never shows a refused start as started
                    db.execute(update(SchedulerScanEvent).where(
                        SchedulerScanEvent.dedup_key == trigger["events"][0][:200], SchedulerScanEvent.decision == "start")
                        .values(decision=f"start:{result}"[:32]))  # fmt: skip
            state["last_decision"] = {**record, "code": f"start:{result}"}
            modes._put(db, modes.STATE_KEY, state)
        return f"mode:{result}"

    @staticmethod
    def _tried(trigger: Mapping[str, Any]) -> str:
        """One name for all tries of one trigger: the periodic run is due until it starts; an event is itself (its retry
        keeps ``created_at``), so the same kind of event on another day is recorded again."""
        if trigger.get("kind") == "periodic":
            return f"periodic|{trigger.get('timeframe')}"
        return f"{trigger.get('key')}|{trigger.get('created_at')}"

    def _refine(self, db: Session, instrument: str | None, decision: gate.Decision, starts: list[datetime],
                state: dict[str, Any], cfg: dict[str, Any],
                now: datetime) -> tuple[state_aware.TradingState | None, gate.Decision]:  # fmt: skip
        """v03.23.0: the state-aware skip. The gate's own decision unless the capability is active; while an approved
        activation is running (v03.24.0) the difference is measured and the gate's decision stays. AF21-10 (v03.24.1): the
        measurement goes on when the server ceiling leaves the scheduler out; such a server can never act on it."""
        from maq_api.fusion2 import activation, flags

        ceiling = self.ctx.settings.fusion2_capabilities
        if not ceiling:
            return None, decision
        live = flags.STATE_SCHEDULER in flags.active(ceiling, db)
        if not live and not activation.running(db):
            return None, decision
        try:
            with db.begin_nested():
                return self._compare(db, instrument, decision, starts, state, cfg, now, live)
        except Exception:  # the schedule never depends on this comparison
            log.exception("state-aware scheduler: the gate's own decision is used")
            return None, decision

    def _compare(self, db: Session, instrument: str | None, decision: gate.Decision, starts: list[datetime],
                 state: dict[str, Any], cfg: dict[str, Any], now: datetime,
                 live: bool) -> tuple[state_aware.TradingState | None, gate.Decision]:  # fmt: skip
        position = db.scalars(select(SignalPaperTrade).where(
            SignalPaperTrade.engine == "mt5", SignalPaperTrade.status == "open",
            SignalPaperTrade.instrument == instrument).order_by(SignalPaperTrade.opened_at.desc())).first()  # fmt: skip
        # shadow plans never steer the live schedule: plan_id stays empty until a baseline plan exists
        trading = state_aware.TradingState(position.id if position else None,
                                           position.opened_at if position else None, symbol=instrument)  # fmt: skip
        last = max(starts) if starts else None
        refined = state_aware.refine(decision, trading, now=now, last_start=last,
                                     last_state_key=state.get("state_key"), settings=cfg)  # fmt: skip
        extra = state_aware.wanted(trading, now=now, last_start=last, expires_at=position.expires_at if position else None,
                                   current_r=self._current_r(position))  # fmt: skip
        state["state_measure"] = state_aware.measure(state.get("state_measure"), decision, refined, extra, trading, now)
        return trading, refined if live else decision

    @staticmethod
    def _current_r(position: SignalPaperTrade | None) -> float | None:
        """Unrealized R at the price the last PAPER poll saw (memory of the ledger; no new quote)."""
        from maq_api.fusion2 import position_manager as pm
        from maq_api.fusion2.position_context import position_of

        held = position_of(position) if position is not None else None
        if position is None or held is None or position.last_price is None:
            return None
        return pm.gross(held, position.last_price) / held.initial_risk

    @staticmethod
    def _instrument_for(config: dict[str, Any], trigger: Mapping[str, Any],
                        events: list[scanner.ScanEvent]) -> str | None:  # fmt: skip
        keys = set(trigger.get("events") or [])
        for event in events:
            if event.dedup_key in keys:
                return event.symbol
        return str(trigger["symbol"]) if trigger.get("symbol") else (
            config["instruments"][0] if config["instruments"] else None)  # fmt: skip

    @staticmethod
    def _started(state: dict[str, Any], trigger: Mapping[str, Any], now: datetime) -> None:
        state["starts"] = [*(state.get("starts") or []), now.isoformat()][-KEEP_STARTS:]
        triggers = dict(state.get("triggers") or {})
        if trigger.get("key") and trigger.get("kind") != "periodic":
            triggers[str(trigger["key"])] = now.isoformat()
        state["triggers"] = dict(list(triggers.items())[-KEEP_TRIGGERS:])
        if trigger.get("kind") == "periodic":
            state["last_periodic_at"] = now.isoformat()

    # ------------------------------------------------------------------ contexts
    async def after_tick(self, now: datetime) -> int:
        """Build the contexts of finished scheduled runs (only with ``context_enabled``)."""
        with self.ctx.database.session() as db:
            if not modes.stored(db).get("context_enabled"):
                return 0
            cfg = modes.load(db)
            since = now - timedelta(days=2)  # requests of the last day; their contexts are newer
            done = {r for (r,) in db.execute(select(AiMarketContext.request_id)
                                             .where(AiMarketContext.created_at >= since))}  # fmt: skip
            pending = [r for r in db.scalars(
                select(AnalysisRequest).where(AnalysisRequest.state.in_(TERMINAL),
                                              AnalysisRequest.idempotency_key.like("sched-%"),
                                              AnalysisRequest.created_at >= now - timedelta(days=1))
                .order_by(AnalysisRequest.created_at)) if r.id not in done
                and (r.provenance or {}).get("context_features") is not None]  # fmt: skip
            built: list[AiMarketContext] = []
            for request in pending[:10]:
                row = self._build(db, request, int(cfg["context_ttl_minutes"]), now)
                if row is not None:
                    built.append(row)
            targets = [(row.id, dict(row.body)) for row in built
                       if hybrid_assignment_exists(db, row.symbol)]  # fmt: skip
        sender = getattr(self.ctx, "context_sender", None) or ctxmod.NoopContextSender()
        for context_id, body in targets:
            try:
                delivery = await sender.send_context(body)
            except Exception as error:
                delivery = ctxmod.ContextDelivery(False, f"error: {type(error).__name__}")
            with self.ctx.database.session() as db:
                row = db.get(AiMarketContext, context_id)
                if row is not None:
                    row.delivery = {"sent": delivery.sent, "detail": delivery.detail[:300],
                                    "seq": delivery.seq, "digest": delivery.digest,
                                    "at": now.isoformat()}  # fmt: skip
        return len(built)

    def _build(self, db: Session, request: AnalysisRequest, ttl: int,
               now: datetime) -> AiMarketContext | None:  # fmt: skip
        facts = context_facts(db, request)
        try:
            result = ctxmod.build(facts, ttl_minutes=ttl)
        except ValueError as error:
            log.warning("context not built for %s: %s", request.id, error)
            return None
        body = result.body
        row = AiMarketContext(
            id=body["context_id"], symbol=body["symbol"], request_id=request.id,
            run_id=facts.get("run_id"), state=body["state"], body=body,
            details=_finite(result.details), market_data_at=_dt(body["market_data_at"]),
            analysed_at=_dt(body["analysed_at"]), expires_at=_dt(body["expires_at"]),
        )  # fmt: skip
        try:
            with db.begin_nested():
                db.add(row)
        except IntegrityError:
            return None
        self.ctx.recorder.record(db, _category(), _severity(), "ai_context_built",
                                 f"AI context {body['state']} for {body['symbol']} until "
                                 f"{body['expires_at']}", details={"context_id": row.id,
                                                                   "request_id": request.id})  # fmt: skip
        return row


def _category() -> Any:
    from maq_api.status import EventCategory

    return EventCategory.ANALYSIS


def _severity() -> Any:
    from maq_api.status import Severity

    return Severity.INFO


def _finite(value: Any) -> Any:
    """JSON-safe copy (NaN / inf -> None)."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _finite(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_finite(v) for v in value]
    return value


def context_facts(db: Session, request: AnalysisRequest) -> dict[str, Any]:
    """What ``context.build`` needs from the stored rows of one analysis request."""
    run = db.get(AnalysisRun, request.run_id) if request.run_id else None
    fusion = db.scalars(select(FusionDecision).where(FusionDecision.run_id == run.id)).first() \
        if run is not None else None  # fmt: skip
    signal = db.scalars(select(Signal).where(Signal.run_id == run.id)).first() \
        if run is not None else None  # fmt: skip
    outputs = list(db.scalars(select(AgentOutput).where(AgentOutput.run_id == run.id))) \
        if run is not None else []  # fmt: skip
    provenance = (run.provenance if run is not None else None) or request.provenance or {}
    analysed = (run.completed_at if run is not None else None) or request.finished_at \
        or request.created_at  # fmt: skip
    return {
        "symbol": request.instrument, "analysis_id": request.id,
        "run_id": run.id if run is not None else None, "timeframe": request.timeframe,
        "fusion": None if fusion is None else {
            "action": fusion.action, "directional_score": fusion.directional_score,
            "regime": fusion.regime, "regime_ok": fusion.regime_ok,
            "average_confidence": fusion.average_confidence, "details": fusion.details or {}},
        "signal": None if signal is None else {
            "research_action": signal.research_action, "final_action": signal.final_action,
            "risk_outcome": signal.risk_outcome},
        "outputs": [{"agent": o.agent_id, "status": o.status, "action": o.action,
                     "confidence": o.confidence, "regime": o.regime,
                     "stop_loss_pips": o.stop_loss_pips,
                     "ttl_minutes": (o.payload or {}).get("ttl_minutes"),
                     "invalidation": (o.payload or {}).get("invalidation") or [],
                     "reason_codes": (o.payload or {}).get("reason_codes") or []}
                    for o in outputs],
        "market_data": provenance.get("market_data") or {},
        "features": (request.provenance or {}).get("context_features") or {},
        "analysed_at": analysed.isoformat() if analysed else None,
        "paper": (request.provenance or {}).get("paper_trade"),
    }  # fmt: skip


def planned_runs(db: Session, now: datetime, left: int) -> int | None:
    """Upper bound of the scheduled runs a non-default mode can still start today (UTC), or None
    in FIXED_INTERVAL (the caller keeps its own formula). Dry run starts nothing: 0."""
    cfg = modes.load(db)
    if cfg["mode"] == modes.Mode.FIXED_INTERVAL.value:
        return None
    if cfg["dry_run"]:
        return 0
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    hours = (midnight - now).total_seconds() / 3600
    return min(left, math.ceil(hours * int(cfg["max_cycles_per_hour"])))


def recent_events(db: Session, limit: int = 100) -> list[dict[str, Any]]:
    rows = db.scalars(select(SchedulerScanEvent).order_by(SchedulerScanEvent.id.desc())
                      .limit(max(1, min(limit, 500))))  # fmt: skip
    return [{"id": r.id, "kind": r.kind, "symbol": r.symbol, "timeframe": r.timeframe,
             "direction": r.direction, "at": _iso(r.at), "bar_time": _iso(r.bar_time),
             "detail": r.detail, "decision": r.decision, "mode": r.mode} for r in rows]  # fmt: skip


def event_counts(db: Session, since: datetime) -> dict[str, int]:
    rows = db.execute(select(SchedulerScanEvent.kind, func.count(SchedulerScanEvent.id))
                      .where(SchedulerScanEvent.created_at >= since)
                      .group_by(SchedulerScanEvent.kind)).all()  # fmt: skip
    return {kind: int(n) for kind, n in rows}


def context_view(row: AiMarketContext, now: datetime) -> dict[str, Any]:
    live = ctxmod.is_live(row.body, now)
    return {"context_id": row.id, "symbol": row.symbol, "state": row.state,
            "body": row.body, "details": row.details, "delivery": row.delivery,
            "expires_at": _iso(row.expires_at), "analysed_at": _iso(row.analysed_at),
            "expired": not live, "executable": row.state == "ACTIONABLE" and live,
            "created_at": _iso(row.created_at), "request_id": row.request_id}  # fmt: skip
