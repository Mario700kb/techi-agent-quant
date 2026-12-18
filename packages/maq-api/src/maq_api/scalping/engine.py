"""The local execution loop of Scalping Experimental PAPER. One pass about every 2 s, in its own task and transaction.

It reads the quote the market monitor already holds and completed M1 / M5 bars handed over by ``services.scalping_bars``. It
calls nothing outside the process. An error is logged and never reaches the Intraday PAPER engine.

One pass: lock the account, check the ledger, protect the open positions, check the day, then (only when running and nothing
blocks it) fill a waiting intent or decide on the signals of a new bar. Exits always come before entries.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AnalysisRun, ScalpAccount, ScalpPosition, Signal
from maq_api.scalping import ledger, protocol, risk, signals
from maq_api.scalping.config import INSTRUMENT, ScalpingConfig, sha256
from maq_api.scalping.risk import Approved, Candidate, Limits, Market, Portfolio

log = logging.getLogger(__name__)

MAX_SIGNAL_AGE: Final = timedelta(seconds=20)  # from the close of the signal's bar to the decision
SLOW_TICK_SECONDS: Final = 1.5
LATE_TICK_SECONDS: Final = 8.0
OVERLOAD_PAUSE: Final = timedelta(seconds=60)
MAX_ERRORS: Final = 3
MAX_TRADING_DAYS: Final = 60


@dataclass(frozen=True)
class Bars:
    m1: tuple[Any, ...]
    m5: tuple[Any, ...]
    server: str | None  # the broker server they were read from


class Engine:
    """In-process state is only a cache: everything a decision depends on is read from the ledger again."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.bars: Bars | None = None
        self.running = False  # as of the last pass; decides whether bars are read at all
        self.recovered = False
        self.errors = 0
        self.blockers: tuple[str, ...] = ()
        self.evaluated: datetime | None = None
        self.last_tick: datetime | None = None
        self.overload_until: datetime | None = None
        self.durations: deque[float] = deque(maxlen=300)

    # ------------------------------------------------------------ inputs
    def server(self) -> str | None:
        return getattr(getattr(self.ctx.monitor.snapshot, "identity", None), "server", None)

    def market(self, now: datetime) -> Market | None:
        """The monitor's quote when it is current AND was observed just now; anything else is no price."""
        monitor = self.ctx.monitor
        quote = monitor.snapshot.quotes.get(INSTRUMENT)
        if quote is None or not quote.bid or not quote.ask or quote.ask < quote.bid:
            return None
        if quote.quote_time is None or quote.observed_at is None or not monitor.verdict(INSTRUMENT, now=now).current:
            return None
        if (now - quote.observed_at).total_seconds() > ledger.MAX_GAP_SECONDS:
            return None
        return Market(float(quote.bid), float(quote.ask), quote.quote_time, quote.observed_at)

    def limits(self) -> Limits | None:
        config = self.ctx.config()
        if config is None:
            return None
        r = config.risk
        return Limits(
            per_trade_risk=r.trade_level.per_trade_risk, daily_loss=r.daily_level.daily_loss_limit,
            open_risk=r.account_level.max_open_risk if r.account_level.max_open_risk is not None else 1.0,
            positions=r.account_level.max_concurrent_positions, max_drawdown=r.account_level.max_drawdown,
            margin_usage=r.pre_trade.max_margin_usage,
            throttle={float(k): float(v) for k, v in (r.account_level.drawdown_throttle or {}).items()},
        )  # fmt: skip

    # ------------------------------------------------------------ the pass
    def tick(self, now: datetime | None = None) -> bool:
        """Never raises. True when something changed."""
        if not self.ctx.settings.scalping_paper:
            return False
        now, started = now or datetime.now(UTC), time.perf_counter()
        if self.last_tick is not None and (now - self.last_tick).total_seconds() > LATE_TICK_SECONDS:
            self.overload_until = now + OVERLOAD_PAUSE
        self.last_tick = now
        changed = False
        try:
            with self.ctx.database.session() as db:
                changed = self._pass(db, now)
            self.errors, self.recovered = 0, True  # only once the pass is stored
        except ledger.LedgerError as error:
            log.error("scalping PAPER halted: %s", error)
            self._halt(str(error), now)
            changed = True
        except Exception:
            self.errors += 1
            log.exception("scalping PAPER: this pass was lost")
        spent = time.perf_counter() - started
        self.durations.append(spent)
        if spent > SLOW_TICK_SECONDS:
            self.overload_until = now + OVERLOAD_PAUSE
        return changed

    def _halt(self, reason: str, now: datetime) -> None:
        self.running = False
        try:
            with self.ctx.database.session() as db:
                row = ledger.lock(db)
                if row is not None and row.status != "halted":
                    ledger.set_status(db, row, "halted", reason, now)
        except Exception:
            self.errors += 1
            log.exception("scalping PAPER: the halt could not be stored; it is tried again on the next pass")

    def _pass(self, db: Session, now: datetime) -> bool:
        seen = ledger.account(db)
        if seen is None:
            self.running, self.blockers = False, ("not_activated",)
            return False
        if seen.status != "running" and not seen.flatten_requested and not ledger.active_positions(db):
            self.running, self.blockers = False, (seen.status,)
            return False
        row = ledger.lock(db)
        assert row is not None
        active = ledger.active_positions(db)
        if row.status != "halted":  # a halted ledger still protects its open positions
            ledger.verify(db, row, active)
        version = len(active)
        config = self._config(db, row)
        changed = False
        if not self.recovered:  # a restart never continues a waiting intent
            for p in active:
                changed |= p.status == "reserved" and ledger.cancel(db, p, "restart", now)
            ledger.event(db, now, "account", "recovered", details={"open": sum(p.status == "open" for p in active)})
        market = self.market(now)
        server = self.server()
        for p in active:
            if p.status == "open" and market is not None:
                ledger.same_source(db, p, server)
                changed |= ledger.observe(db, row, p, market, config, now) is not None
        limits = self.limits()
        halt = self._kill_switch()
        if row.status == "running" and self._outdated(db, row, now):
            changed = True
        state, tripped = self._day(db, row, market, config, limits or Limits(), now)
        changed |= self._flatten(db, row, market, config, now, tripped, halt)
        blockers = self._blockers(row, market, config, limits, halt, state, now)
        changed |= self._intents(db, market, config, now, blockers)
        if not blockers and market is not None and limits is not None:
            changed |= self._signals(db, row, market, config, limits, now)
        self.running, self.blockers = row.status == "running", tuple(blockers)
        return changed or len(ledger.active_positions(db)) != version

    def _config(self, db: Session, row: ScalpAccount) -> ScalpingConfig:
        found = ledger.experiment(db, row)
        if found is None:
            raise ledger.LedgerError("the account has no experiment")
        try:
            config = ScalpingConfig.model_validate(found.config)
        except ValueError:
            raise ledger.LedgerError("the experiment's configuration is not valid") from None
        if sha256(config) != found.config_sha256:
            raise ledger.LedgerError("the experiment's configuration does not match its sha256")
        return config

    def _outdated(self, db: Session, row: ScalpAccount, now: datetime) -> bool:
        """A release with another protocol, or the end of the observation, stops the entries."""
        found = ledger.experiment(db, row)
        assert found is not None
        reason = None
        if found.protocol_sha256 != protocol.PROTOCOL_SHA256:
            reason = "this release has another protocol: it needs a new activation"
        elif ledger.trading_days(db, found.id) >= MAX_TRADING_DAYS and not ledger.active_positions(db):
            reason = f"the observation ended after {MAX_TRADING_DAYS} trading days"
        if reason is None:
            return False
        ledger.set_status(db, row, "stopped", reason, now)
        return True

    @staticmethod
    def _kill_switch() -> Any:
        from maq_api.services.engine_guard import halted

        return halted("mt5")  # the global switch; an unreadable file counts as engaged

    def _day(self, db: Session, row: ScalpAccount, market: Market | None, config: ScalpingConfig, limits: Limits,
             now: datetime) -> tuple[Portfolio | None, bool]:  # fmt: skip
        state = ledger.portfolio(db, row, ledger.active_positions(db), market, config, now)
        if state is None:
            return None, False
        state = ledger.ensure_day(db, state, now)
        if not state.breaker_tripped and risk.breaker_hit(config, limits, state):
            ledger.trip_breaker(db, state, now)
            return state, True
        return state, state.breaker_tripped

    def _flatten(self, db: Session, row: ScalpAccount, market: Market | None, config: ScalpingConfig, now: datetime,
                 tripped: bool, halt: Any) -> bool:  # fmt: skip
        """Close every virtual position at the observed price. Without a price it is tried again on the next pass."""
        reason = ("emergency_stop" if row.flatten_requested else "daily_breaker" if tripped
                  else "kill_switch" if halt is not None and halt.flatten else None)  # fmt: skip
        if reason is None:
            return False
        changed = False
        for p in ledger.active_positions(db):
            if p.status == "reserved":
                changed |= ledger.cancel(db, p, reason, now)
            elif market is not None:
                changed |= ledger.close(db, row, p, market.exit_side(p.side), reason, market, config, now, [])
        if row.flatten_requested and not ledger.active_positions(db):
            row.flatten_requested = False
            db.flush()
            ledger.event(db, now, "account", "flattened")
            changed = True
        return changed

    def _blockers(self, row: ScalpAccount, market: Market | None, config: ScalpingConfig, limits: Limits | None, halt: Any,
                  state: Portfolio | None, now: datetime) -> list[str]:  # fmt: skip
        """Why no entry is possible right now, whatever the signal."""
        from maq_api.fusion2 import resources

        age = (now - market.quote_time).total_seconds() if market is not None else None
        checks = (
            ("not_running", row.status != "running"),
            ("kill_switch", halt is not None),
            ("risk_config_unavailable", limits is None),
            ("quote_unavailable", market is None),
            ("quote_too_old", age is not None and age > config.max_quote_age_seconds),
            ("equity_unavailable", state is None),
            ("daily_loss_breaker", state is not None
             and (state.breaker_tripped or risk.breaker_hit(config, limits or Limits(), state))),
            ("outside_session", now.weekday() > 4 or not config.session_start_hour <= now.hour < config.session_end_hour),
            ("overload", self.overload_until is not None and now < self.overload_until),
            ("repeated_errors", self.errors >= MAX_ERRORS),
            ("low_disk", resources.collection_paused()),
        )  # fmt: skip
        return [code for code, blocked in checks if blocked]

    def _intents(self, db: Session, market: Market | None, config: ScalpingConfig, now: datetime,
                 blockers: list[str]) -> bool:  # fmt: skip
        """Fill a waiting intent at the first later quote, or release it."""
        changed = False
        waiting = {"quote_unavailable", "quote_too_old", "equity_unavailable"}  # may pass before the intent expires
        for p in [p for p in ledger.active_positions(db) if p.status == "reserved"]:
            hard = [b for b in blockers if b not in waiting]
            if hard:
                changed |= ledger.cancel(db, p, hard[0], now)
            elif now >= p.reserve_expires_at:
                changed |= ledger.cancel(db, p, "intent_expired", now)
            elif (blockers or market is None or market.quote_time <= p.signal_quote_time
                  or market.spread > config.max_spread):  # fmt: skip
                continue
            else:
                wanted = p.signal_ask if p.side == "BUY" else p.signal_bid
                price = market.ask if p.side == "BUY" else market.bid
                if abs(price - wanted) > 0.5 * p.stop_distance:
                    changed |= ledger.cancel(db, p, "price_moved", now)
                else:
                    changed |= ledger.fill(db, p, market, config, now, server=self.server())
        return changed

    # ------------------------------------------------------------ entries
    def _signals(self, db: Session, row: ScalpAccount, market: Market, config: ScalpingConfig, limits: Limits,
                 now: datetime) -> bool:  # fmt: skip
        from maq_api.services.signal_paper import checked_tick_value

        bars = self.bars
        if bars is None or not bars.m1 or bars.server != self.server() or bars.m1[-1].time == self.evaluated:
            return False
        bar = bars.m1[-1].time
        closed_for = now - (bar + timedelta(minutes=1))
        if closed_for > MAX_SIGNAL_AGE or closed_for < timedelta(0):
            return False
        if not bars.m5 or now - bars.m5[-1].time > timedelta(minutes=11):
            return False
        spec = self.ctx.monitor.snapshot.specs.get(INSTRUMENT) or {}
        currency = getattr(getattr(self.ctx.monitor.snapshot, "account", None), "currency", None)
        tick, _, _ = checked_tick_value(spec, currency, (market.bid + market.ask) / 2)
        size = float(spec.get("tick_size") or 0)
        self.evaluated = bar
        if not tick or size <= 0:
            ledger.event(db, now, "decision", "refused", code="tick_value_unavailable")
            return True
        value = tick / size
        found = signals.evaluate(bars.m1, bars.m5, market.spread, value, config)
        conflict = len({c.side for c in found}) > 1
        for c in found:
            code, facts = ("conflicting_signals", {}) if conflict else self._enter(db, row, c, market, config, limits, spec,
                                                                                  value, now)  # fmt: skip
            ledger.event(db, now, "decision", "accepted" if code == "reserved" else "refused", entity=c.signal_id,
                         code=None if code == "reserved" else code,
                         details={"strategy": c.strategy, "side": c.side, "bar_time": bar.isoformat(), **facts})  # fmt: skip
        return bool(found)

    def _enter(self, db: Session, row: ScalpAccount, c: Candidate, market: Market, config: ScalpingConfig, limits: Limits,
               spec: dict[str, Any], value: float, now: datetime) -> tuple[str, dict[str, Any]]:  # fmt: skip
        if ledger.known_signal(db, c.signal_id):
            return "duplicate_signal", {}
        active = ledger.active_positions(db)
        state = ledger.portfolio(db, row, active, market, config, now)
        if state is None:
            return "equity_unavailable", {}
        result = risk.decide(config, limits, state, c, market, spec, value, now)
        if not isinstance(result, Approved):
            return result.code, result.facts
        margin, problem = self._margin(active, state, result.volume, market, limits, spec, now)
        if problem is not None:
            return problem, {}
        quote = {"signal_quote": {"age_s": round((now - market.quote_time).total_seconds(), 2)},
                 "ai_context": self._ai_context(db, now)}  # fmt: skip
        position: ScalpPosition = ledger.reserve(db, row, active, c, result, market, margin, config, now, quote)
        return "reserved", {"position": position.id}

    def _margin(self, active: list[ScalpPosition], state: Portfolio, volume: float, market: Market, limits: Limits,
                spec: dict[str, Any], now: datetime) -> tuple[float, str | None]:  # fmt: skip
        """The PAPER margin model of the Intraday ledger, on this account's own equity and positions."""
        from maq_api.services.signal_paper import _account_terms, paper_margin
        from maq_risk.sizing import SizingRefused

        terms = _account_terms(self.ctx.monitor, now)
        if isinstance(terms, SizingRefused):
            return 0.0, terms.code.value
        try:
            margin, _ = paper_margin(spec, volume, market.ask, leverage=terms[0], currency=terms[1])
        except SizingRefused as error:
            return 0.0, error.code.value
        held = sum(p.margin for p in active)
        if held + margin > limits.margin_usage * state.eligible_equity:
            return margin, "margin_insufficient"
        return margin, None

    @staticmethod
    def _ai_context(db: Session, now: datetime) -> dict[str, Any] | None:
        """The latest recorded Intraday decision. Kept as context only: it never changes an entry and asks nobody."""
        found = db.execute(select(Signal.final_action, AnalysisRun.completed_at).join(
            AnalysisRun, AnalysisRun.id == Signal.run_id).where(
            AnalysisRun.instrument == INSTRUMENT, AnalysisRun.simulated.is_(False),
            AnalysisRun.completed_at > now - timedelta(hours=1), AnalysisRun.completed_at <= now)
            .order_by(AnalysisRun.completed_at.desc()).limit(1)).first()  # fmt: skip
        return {"action": found[0], "completed_at": found[1].isoformat()} if found and found[1] else None
