"""Crypto plan phase 2: the D1 trend ensemble on two PAPER ledgers, next to the AI-first one.

Once per closed daily candle (Binance closes D1 at 00:00 UTC) and per coin:

1. the 12 pre-declared rules vote on the closed D1 history (``maq_markets.backtest.ensemble``,
   the same code as the backtest, so a live decision can be replayed on the same candles);
2. **exits**: an open position on either trend ledger is closed when fewer than half the rules
   are long (reason ``signal``); the stop (``stop_atr`` x ATR(20) daily below the entry) is
   checked every 2 s by the PAPER tick;
3. **entries** when at least half are long and the ledger holds nothing:
   * ``binance_rule`` opens at once;
   * ``binance_veto`` first asks the AI agents once (a paid D1 analysis, marked ``veto``): with
     ``block_at`` or more votes against (anything but BUY) the entry is blocked, with
     ``halve_at`` or more it is halved. The agents never open a position, widen a stop or block
     an exit. Without an answer (real analysis off, no account, failure) nothing is opened and
     the reason is recorded.

Sizing (both trend ledgers): 1 % of the ledger at the stop, at most 50 % of the ledger per coin,
never more than the free cash, Binance's minimum order value, quantity step, 0.1 % fee per side
plus ``slippage`` on the entry. The crypto kill switch (or the global one) stops new entries.
The crypto risk profile (``config/engines/binance_spot.yaml``) applies to each ledger.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from maq_api.db.models import AgentOutput, AnalysisRequest, DashboardSetting, SignalPaperTrade
from maq_api.status import ConnectionState, EventCategory, Severity
from maq_risk.sizing import SizingRefused, VolumeGrid, floor_to_step

log = logging.getLogger(__name__)

STRATEGY = "trend_ensemble_v1"
RULE_LEDGER = "binance_rule"
VETO_LEDGER = "binance_veto"
LLM_LEDGER = "binance_spot"
TREND_LEDGERS = (RULE_LEDGER, VETO_LEDGER)
STATE_KEY = "crypto_strategy_state"
D1_HISTORY = 500  # candles replayed per decision (the longest rule needs 201)
VETO_PREFIX = "veto-"
FAR_FUTURE = timedelta(days=3650)  # trend positions have no time limit


def _now() -> datetime:
    return datetime.now(UTC)


class CryptoStrategy:
    def __init__(self, context: Any) -> None:
        self.ctx = context

    # ------------------------------------------------------------------ state
    def _load(self, db: Any) -> dict[str, Any]:
        row = db.get(DashboardSetting, STATE_KEY)
        return dict(row.value) if row is not None and isinstance(row.value, dict) else {}

    def _save(self, db: Any, state: dict[str, Any]) -> None:
        row = db.get(DashboardSetting, STATE_KEY)
        if row is None:
            db.add(DashboardSetting(key=STATE_KEY, value=state))
        else:
            row.value = dict(state)

    def settings(self) -> Any:
        from maq_api.services.engine_profile import BINANCE_SPOT, load_profile

        return load_profile(self.ctx.settings.config_dir, BINANCE_SPOT)

    def view(self) -> dict[str, Any]:
        with self.ctx.database.session() as db:
            state = self._load(db)
        profile = self.settings()
        return {"strategy": STRATEGY, "enabled": profile.strategy.enabled,
                "settings": profile.strategy.model_dump(), "symbols": state}  # fmt: skip

    # ------------------------------------------------------------------ the daily decision
    async def tick(self, now: datetime | None = None) -> dict[str, str]:
        """Decide each coin once per closed D1 candle; retry pending entries and vetoes."""
        now = now or _now()
        crypto = self.ctx.analysis.crypto
        profile = self.settings()
        if not profile.strategy.enabled or crypto is None or not crypto.feed.active:
            return {}
        if crypto.feed.snapshot.state is not ConnectionState.CONNECTED:
            return {}
        out: dict[str, str] = {}
        for symbol in crypto.feed.symbols:
            try:
                out[symbol] = await self._symbol(symbol, crypto, profile, now)
            except Exception as error:  # one coin never stops the other
                log.exception("crypto strategy failed for %s", symbol)
                out[symbol] = f"error: {type(error).__name__}"
        return out

    async def _symbol(self, symbol: str, crypto: Any, profile: Any, now: datetime) -> str:
        from maq_markets.backtest import Bar
        from maq_markets.backtest.engine import atr
        from maq_markets.backtest.ensemble import replay

        closed, _ = await crypto.feed.live_bars(symbol, "D1", D1_HISTORY)
        bars = [Bar(c.open_time.date(), float(c.open), float(c.high), float(c.low), float(c.close),
                    float(c.volume)) for c in closed]  # fmt: skip
        if len(bars) < 210:
            return "not enough daily history"
        last_day = bars[-1].day.isoformat()
        with self.ctx.database.session() as db:
            state = self._load(db)
        entry = dict(state.get(symbol) or {})
        if entry.get("day") != last_day:  # a new closed daily candle: a new decision
            votes = replay(bars, len(bars) - 1)
            vol = atr(bars, len(bars) - 1, profile.strategy.atr_period)
            entry = {
                "day": last_day, "decided_at": now.isoformat(), "close": bars[-1].close,
                "rules_long": list(votes.long), "share": round(votes.share, 4),
                "wants_long": votes.wants_long, "atr": vol, "ledgers": {},
                "veto": None,
            }  # fmt: skip
            entry["last_flat_day"] = (last_day if not votes.wants_long
                                      else (state.get(symbol) or {}).get("last_flat_day"))  # fmt: skip
            self._record("crypto_strategy_decision", f"{symbol} D1 {last_day}: "
                         f"{len(votes.long)}/12 rules long -> {'LONG' if votes.wants_long else 'FLAT'}",
                         {"symbol": symbol, **{k: entry[k] for k in ("day", "share", "rules_long")}})  # fmt: skip
        result = await self._act(symbol, entry, crypto, profile, now)
        with self.ctx.database.session() as db:
            state = self._load(db)
            state[symbol] = entry
            self._save(db, state)
        return result

    async def _act(self, symbol: str, entry: dict[str, Any], crypto: Any, profile: Any,
                   now: datetime) -> str:  # fmt: skip
        from maq_api.services.engine_guard import halted

        ledgers = entry.setdefault("ledgers", {})
        if not entry["wants_long"]:
            for ledger in TREND_LEDGERS:
                if self._open_trade(ledger, symbol) is not None:
                    ledgers[ledger] = self._close(ledger, symbol, crypto, profile, now)
                else:
                    ledgers.setdefault(ledger, "flat")
            return "flat"
        halt = halted(LLM_LEDGER)
        for ledger in TREND_LEDGERS:
            if self._open_trade(ledger, symbol) is not None:
                ledgers[ledger] = "holding"
                continue
            status = ledgers.get(ledger, "")
            if status.startswith(("opened", "blocked", "skipped")):
                continue  # decided for this candle
            if self._stopped_since_flat(ledger, symbol, entry.get("last_flat_day")):
                # as in the backtest: after a stop the rule must go flat and long again
                ledgers[ledger] = "skipped: waiting for the rule to reset after a stop"
                continue
            if halt is not None:
                ledgers[ledger] = f"waiting: {halt.reason()}"
                continue
            if ledger == RULE_LEDGER:
                ledgers[ledger] = self._open(ledger, symbol, entry, crypto, profile, 1.0, now)
            else:
                ledgers[ledger] = await self._veto_entry(symbol, entry, crypto, profile, now)
        return "long"

    # ------------------------------------------------------------------ veto
    async def _veto_entry(self, symbol: str, entry: dict[str, Any], crypto: Any, profile: Any,
                          now: datetime) -> str:  # fmt: skip
        veto = profile.strategy.veto
        if not veto.enabled:
            return self._open(VETO_LEDGER, symbol, entry, crypto, profile, 1.0, now)
        info = entry.get("veto") or {}
        if not info.get("request_id"):
            started = await self._start_veto(symbol, entry, profile)
            if not started:  # another analysis is running: try again on the next tick
                return "waiting: another analysis is running"
            entry["veto"] = started
            if started.get("request_id"):
                return "waiting: AI veto running"
            return f"skipped: no AI veto ({started.get('error')})"
        with self.ctx.database.session() as db:
            request = db.get(AnalysisRequest, info["request_id"])
            if request is None:
                return "skipped: the veto request disappeared"
            if request.state in ("queued", "running", "awaiting_confirmation"):
                return "waiting: AI veto running"
            outputs = list(db.scalars(select(AgentOutput).where(AgentOutput.run_id == request.run_id))) \
                if request.run_id else []  # fmt: skip
            votes = {o.agent_id: (o.action or "").upper() for o in outputs if o.action}
        against = [a for a, action in votes.items() if action != "BUY"]
        info.update(votes=votes, against=len(against), state=request.state)
        if not votes:
            info["outcome"] = "unavailable"
            return f"skipped: the AI veto gave no answer ({request.state})"
        if len(against) >= veto.block_at:
            info["outcome"] = "blocked"
            self._record("crypto_veto_blocked", f"{symbol}: {len(against)} of {len(votes)} agents "
                         "against: the trend entry is blocked on the veto ledger",
                         {"symbol": symbol, "votes": votes})  # fmt: skip
            return f"blocked by the AI veto ({len(against)}/{len(votes)} against)"
        fraction = 0.5 if len(against) >= veto.halve_at else 1.0
        info["outcome"] = "halved" if fraction < 1 else "allowed"
        return self._open(VETO_LEDGER, symbol, entry, crypto, profile, fraction, now)

    async def _start_veto(self, symbol: str, entry: dict[str, Any], profile: Any) -> dict[str, Any]:
        from maq_api.routes.operator import analysis_preferences
        from maq_api.services.analysis import AnalysisError

        service = self.ctx.analysis
        agents = [a for a in profile.strategy.veto.agents
                  if a in service.selectable_agents() and not service.selectable_agents()[a]]  # fmt: skip
        if not agents:
            return {"error": "no selectable AI agent"}
        try:
            market = await service.market_context(symbol, "D1", "research")
        except AnalysisError as error:
            return {"error": str(error)[:200]}
        market.snapshot["decision_context"] = {
            "proposal": "BUY (open a long position) proposed by a systematic daily trend rule",
            "trend_rules_long": f"{len(entry['rules_long'])} of 12",
            "question": ("A trend-following rule wants to buy at the next price. Answer BUY to let "
                         "it enter. Answer HOLD (or SELL) only if you see a concrete reason not to "
                         "enter now (an event, news, exhaustion, a broken level). You cannot open, "
                         "size or exit positions here; you can only object to this entry."),
            "stop": f"{profile.strategy.stop_atr:g} x ATR(20) daily below the entry, set by the system",
        }  # fmt: skip
        with self.ctx.database.session() as db:
            try:
                request, code = service.create(
                    db, instrument=symbol, timeframe="D1", mode="research", agents=agents,
                    cost_per_call=analysis_preferences(db).cost_per_call_usd,
                    idempotency_key=f"{VETO_PREFIX}{uuid.uuid4().hex[:24]}",
                )  # fmt: skip
                assert code is not None
                request = service.confirm(db, request.id, code=code, acknowledge_costs=True)
                request.provenance = {**(request.provenance or {}), "trigger": {
                    "kind": "veto", "strategy": STRATEGY, "day": entry["day"]}}  # fmt: skip
                request_id = request.id
            except AnalysisError as error:
                db.rollback()
                if error.code == "busy":
                    return {}  # another analysis runs: retried on the next tick
                return {"error": str(error)[:200]}
        service.submit(request_id, market)
        self.ctx.bump()
        return {"request_id": request_id, "agents": agents}

    # ------------------------------------------------------------------ positions
    def _stopped_since_flat(self, ledger: str, symbol: str, last_flat_day: str | None) -> bool:
        with self.ctx.database.session() as db:
            last = db.scalars(select(SignalPaperTrade).where(
                SignalPaperTrade.engine == ledger, SignalPaperTrade.instrument == symbol,
                SignalPaperTrade.status == "closed").order_by(SignalPaperTrade.closed_at.desc())).first()  # fmt: skip
            if last is None or last.close_reason != "stop_loss" or last.closed_at is None:
                return False
            closed = last.closed_at if last.closed_at.tzinfo else last.closed_at.replace(tzinfo=UTC)
            return last_flat_day is None or closed.date().isoformat() > last_flat_day

    def _open_trade(self, ledger: str, symbol: str) -> SignalPaperTrade | None:
        with self.ctx.database.session() as db:
            trade: SignalPaperTrade | None = db.scalars(select(SignalPaperTrade).where(
                SignalPaperTrade.engine == ledger, SignalPaperTrade.instrument == symbol,
                SignalPaperTrade.status == "open")).first()  # fmt: skip
            if trade is not None:
                db.expunge(trade)
            return trade

    def _open(self, ledger: str, symbol: str, entry: dict[str, Any], crypto: Any, profile: Any,
              fraction: float, now: datetime) -> str:  # fmt: skip
        from maq_api.services import signal_paper

        quote = signal_paper._fresh_quote(crypto, symbol)
        spec = crypto.snapshot.specs.get(symbol)
        vol = entry.get("atr")
        if quote is None or not spec:
            return "waiting: no fresh quote"
        if not vol or vol <= 0:
            return "skipped: no ATR"
        risk = profile.risk_model
        per_trade = min(risk.trade_level.per_trade_risk, signal_paper.MAX_RISK_FRACTION) * fraction
        bid, ask, _ = quote
        slip = profile.strategy.slippage
        fill = ask * (1 + slip)
        stop = ask - profile.strategy.stop_atr * vol
        if stop <= 0 or fill <= stop:
            return "skipped: invalid stop"
        with self.ctx.database.session() as db:
            state = signal_paper.risk_state(db, engine=ledger)
            limit = risk.daily_level.daily_loss_limit
            notes, multiplier = signal_paper.account_checks(
                state, profile.risk.get("account_level") or {}, per_trade,
                float(limit) if limit is not None else None)  # fmt: skip
            if notes:
                return f"skipped: risk ({', '.join(notes)})"
            balance = float(state["balance"])
            per_trade *= multiplier
            try:  # v03.4.8: the shared grid (no default, rounded down, capped at volume_max)
                grid = VolumeGrid.from_spec(spec)
            except SizingRefused as error:
                return f"skipped: {error}"
            # the loss at the stop includes both fees, so it never exceeds the risk budget
            per_unit = (fill - stop) + signal_paper.SPOT_FEE_RATE * (fill + stop)
            by_risk = balance * per_trade / per_unit
            cash = max(balance - float(state["open_notional"]), 0.0)
            cap = profile.paper.max_position_fraction
            if cap is not None:
                cash = min(cash, balance * cap)
            by_cash = cash / (fill * (1 + signal_paper.SPOT_FEE_RATE))
            units = min(floor_to_step(min(by_risk, by_cash), grid.volume_step), grid.upper)
            if grid.below_minimum(units) or units * fill < float(spec["min_notional"]):
                return "skipped: below Binance's minimum order"
            loss = units * (fill - stop) + signal_paper.SPOT_FEE_RATE * units * (fill + stop)
            trade = SignalPaperTrade(
                instrument=symbol, broker_symbol=symbol, side="BUY", volume=units,
                entry_price=fill, stop_loss=stop, take_profit=None, risk_money=round(loss, 2),
                confidence=entry["share"], opened_at=now, expires_at=now + FAR_FUTURE,
                status="open", last_price=fill, last_checked_at=now, data_origin="paper",
                engine=ledger,
                details={"sizing_version": signal_paper.SIZING_VERSION, "engine": ledger,
                         "strategy": STRATEGY, "decision_day": entry["day"],
                         "rules_long": entry["rules_long"], "share": entry["share"],
                         "fraction": fraction, "atr_d1": vol, "stop_atr": profile.strategy.stop_atr,
                         "fee_rate": signal_paper.SPOT_FEE_RATE, "slippage": slip,
                         "tick_size": spec["tick_size"], "tick_value_used": spec["tick_value"],
                         "notional": round(units * fill, 2), "balance_at_open": round(balance, 2),
                         "risk_pct": round(loss / balance, 5) if balance else None,
                         "capped_by_cash": by_cash < by_risk, "quote_bid": bid, "quote_ask": ask,
                         "veto": entry.get("veto") if ledger == VETO_LEDGER else None},
            )  # fmt: skip
            db.add(trade)
            db.flush()
            signal_paper._record(self.ctx.recorder, db, "paper_trade_opened",
                                 f"PAPER {ledger} BUY {units:g} {symbol} at {fill:g} (stop {stop:g}, "
                                 f"{len(entry['rules_long'])}/12 rules long)",
                                 {"trade_id": trade.id, "ledger": ledger})  # fmt: skip
        self.ctx.bump()
        return f"opened {units:g} at {fill:.2f}" + (" (halved by the veto)" if fraction < 1 else "")

    def _close(self, ledger: str, symbol: str, crypto: Any, profile: Any, now: datetime) -> str:
        from maq_api.services import signal_paper

        quote = signal_paper._fresh_quote(crypto, symbol)
        if quote is None:
            return "waiting: exit on the next fresh quote"
        bid, ask, _ = quote
        with self.ctx.database.session() as db:
            trade = db.scalars(select(SignalPaperTrade).where(
                SignalPaperTrade.engine == ledger, SignalPaperTrade.instrument == symbol,
                SignalPaperTrade.status == "open")).first()  # fmt: skip
            if trade is None:
                return "flat"
            price = bid * (1 - profile.strategy.slippage)
            signal_paper._close(db, self.ctx.recorder, trade, price, "signal",
                                crypto.snapshot.specs.get(symbol), now,
                                signal_paper._quote_evidence(crypto, symbol, now, bid, ask))  # fmt: skip
        self.ctx.bump()
        return f"closed at {price:.2f} (rule exit)"

    def _record(self, code: str, message: str, details: dict[str, Any]) -> None:
        with self.ctx.database.session() as db:
            self.ctx.recorder.record(db, EventCategory.ANALYSIS, Severity.INFO, code, message,
                                     source="crypto-strategy", details=details)  # fmt: skip
