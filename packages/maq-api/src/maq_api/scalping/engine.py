"""The local execution loop of Scalping Experimental PAPER. One pass about every 2 s, in its own task and transaction.

It reads the quote that the monitor of its experiment's own terminal already holds, and completed M1 / M5 bars handed over by
``services.scalping_bars``. Another terminal is never asked (OD-47). It calls nothing outside the process. An error is logged and never reaches the Intraday PAPER engine.

One pass is two transactions. The first protects: it freezes the day's baseline, then applies stops, targets, time limits, the
daily breaker and the operator's stops, and commits. Only then, in a second one, a waiting intent may fill and a new bar may be
judged. A problem with an entry can therefore never undo an exit, and a problem with an exit leaves the entries out.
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
from maq_api.market_source import SourceUnavailable
from maq_api.scalping import ledger, protocol, risk, session, signals
from maq_api.scalping.config import INSTRUMENT, ScalpingConfig, for_protection
from maq_api.scalping.risk import Approved, Candidate, Limits, Market, Portfolio
from maq_api.services import config_versions as cv

log = logging.getLogger(__name__)

MAX_SIGNAL_AGE: Final = timedelta(seconds=20)  # from the close of the signal's bar to the decision
SLOW_TICK_SECONDS: Final = 1.5
LATE_TICK_SECONDS: Final = 8.0
OVERLOAD_PAUSE: Final = timedelta(seconds=60)
ERROR_WINDOW: Final = timedelta(minutes=5)
MAX_ERRORS: Final = 3  # failed passes within the window: no entry
HALT_ERRORS: Final = 10  # within the window: the engine halts and needs a new activation


@dataclass(frozen=True)
class Bars:
    m1: tuple[Any, ...]
    m5: tuple[Any, ...]
    server: str | None  # the broker server they were read from
    source: dict[str, str | None] | None = None  # ... with its terminal and account


class Engine:
    """In-process state is only a cache: everything a decision depends on is read from the ledger again."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.log: Any = log  # the shadow of protocol 4 logs under its own name
        self.terminal = protocol.TERMINALS[self.next_protocol()]  # whose quotes: follows the account's experiment
        self.bars: Bars | None = None
        self.running = False  # as of the last pass; decides whether bars are read at all
        self.recovered = False
        self.failures: deque[datetime] = deque(maxlen=HALT_ERRORS)
        self.blockers: tuple[str, ...] = ()
        self.evaluated: datetime | None = None
        self.recorded: datetime | None = None  # the last bar whose signals a blocked minute recorded (version 4)
        self.last_tick: datetime | None = None
        self.overload_until: datetime | None = None
        self.durations: deque[float] = deque(maxlen=300)
        self.overload: dict[str, Any] | None = None  # which limit started the latest pause, and what the pass spent its time on
        self.slow: deque[dict[str, Any]] = deque(maxlen=20)  # the latest ones, for the diagnostics
        self.last_quote: datetime | None = None  # the quote of the last stored pass
        self.reading: datetime | None = None  # ... and of the running one
        self.pending_halt: str | None = None  # a halt the database could not store yet
        self.coverage: tuple[datetime, dict[str, Any]] | None = None  # the panel's copy; an activation measures again

    def next_protocol(self) -> str:
        """The protocol an activation would start now."""
        return protocol.PROTOCOL_SHA256

    def supports(self, protocol_sha256: str) -> bool:
        """Whether this engine can run an experiment of this protocol. The tick protocol needs ``tick_engine``."""
        return protocol_sha256 in protocol.POLLED

    # ------------------------------------------------------------ the loss budget's day
    def sessions(self) -> bool:
        """Whether the followed experiment counts trading sessions (version 4) instead of UTC dates."""
        return False

    def day(self, now: datetime) -> str:
        """The key of the loss budget that ``now`` belongs to."""
        return ledger.day_key(now)

    def day_began(self, now: datetime) -> datetime:
        return datetime.fromisoformat(ledger.day_key(now)).replace(tzinfo=UTC)

    def schedule_blockers(self, now: datetime, config: ScalpingConfig) -> list[tuple[str, bool]]:
        """Versions 1 to 3: the configured UTC hours, and no entry that the next closure could cut short."""
        return [("outside_session", not session.entry_hour(now, config.session_start_hour, config.session_end_hour)),
                ("session_closing", session.closes_within(now, config.max_holding_seconds, self._server_offset()))]  # fmt: skip

    def live_blockers(self, now: datetime) -> list[tuple[str, bool]]:
        """Conditions of the live source beyond the quote itself (version 4)."""
        return []

    def why(self, blockers: list[str]) -> dict[str, Any]:
        """The measured limit behind a technical refusal, for its record. Read by nothing that decides."""
        return {"overload": dict(self.overload)} if "overload" in blockers and self.overload is not None else {}

    def market_status(self, now: datetime, config: ScalpingConfig) -> Any:
        """For the pages: the state of this experiment's own terminal. None without its monitor. Decides nothing."""
        from maq_api.services import market_status

        return market_status.of_monitor(self.monitor, self.terminal, INSTRUMENT, now) if self.monitor is not None else None

    def _entry_facts(self, now: datetime) -> dict[str, Any]:
        """What else a position's record keeps about the moment of its decision."""
        return {}

    def records_blocked(self) -> bool:
        """Whether signals of a blocked minute are still evaluated and recorded as refused, with the reasons (version 4)."""
        return False

    def unfinished(self) -> bool:
        """Whether an earlier run left something to close. Unknown counts as yes."""
        try:
            with self.ctx.database.session() as db:
                row = ledger.account(db)
                return row is not None and (row.status == "running" or row.flatten_requested
                                            or bool(ledger.active_positions(db)))  # fmt: skip
        except Exception:
            self.log.exception("scalping PAPER: the earlier state could not be read")
            return True

    # ------------------------------------------------------------ inputs
    @property
    def monitor(self) -> Any | None:
        """The monitor of this experiment's own terminal. None when this process has none: then there is no price at all."""
        try:
            return self.ctx.markets.monitor(self.terminal)
        except SourceUnavailable:
            return None

    def _followed(self, db: Session, row: ScalpAccount | None) -> str:
        """The protocol of the experiment that still runs or holds positions; otherwise that of the next activation."""
        busy = row is not None and (row.status == "running" or row.flatten_requested or bool(ledger.active_positions(db)))
        found = ledger.experiment(db, row) if busy and row is not None else None
        return found.protocol_sha256 if found is not None else self.next_protocol()

    def _wanted(self, db: Session, row: ScalpAccount | None) -> str:
        return protocol.TERMINALS.get(self._followed(db, row), self.terminal)

    def follow(self, db: Session, row: ScalpAccount | None) -> None:
        wanted = self._wanted(db, row)
        if wanted != self.terminal:
            self.terminal, self.bars, self.evaluated, self.last_quote, self.reading = wanted, None, None, None, None

    def reader(self, db: Session, row: ScalpAccount | None) -> Engine:
        """For the pages: this engine, or before its first pass after a restart one that reads the right terminal. Changes nothing."""
        wanted = self._wanted(db, row)
        if wanted == self.terminal:
            return self
        other = type(self)(self.ctx)
        other.terminal = wanted
        return other

    def source(self) -> dict[str, str | None]:
        """Whose prices these are, as stored with every position."""
        identity = getattr(getattr(self.monitor, "snapshot", None), "identity", None)
        return {"terminal_id": self.terminal, "broker_server": getattr(identity, "server", None),
                "account_login_masked": getattr(identity, "login_masked", None)}  # fmt: skip

    def server(self) -> str | None:
        return self.source()["broker_server"]

    def _source_changed(self, db: Session, row: ScalpAccount) -> bool:
        """Whether the terminal is no longer on the account, server and account type this experiment was activated on. Protocol 1
        recorded none of them and keeps its own rules; an experiment that should have recorded them and did not opens nothing."""
        found = ledger.experiment(db, row)
        if found is None or found.protocol_sha256 == protocol.PROTOCOL_V1_SHA256:
            return False
        now = protocol.source_now(db, self.ctx)
        return now is None or not now.complete or now.as_dict() != (found.eligibility or {}).get("source")

    def market(self, now: datetime) -> Market | None:
        """The monitor's quote when it is current, was read just now AND is itself at most 10 s old. Anything else is no price."""
        found = self._quote(now)
        return None if found is None or found.late else found

    def _entry_market(self, now: datetime) -> Market | None:
        """The price of this pass's entries."""
        return self.market(now)

    def _protection_market(self, now: datetime) -> Market | None:
        """As ``market``, but a late quote still counts when it is a NEW one: waiting for a better one could leave every stop
        without effect. The same old quote read again proves nothing and closes nothing."""
        found = self._quote(now)
        self.reading = found.quote_time if found is not None else None
        if found is not None and found.late and (self.last_quote is None or found.quote_time <= self.last_quote):
            return None
        return found

    def _quote(self, now: datetime) -> Market | None:
        monitor = self.monitor
        quote = monitor.snapshot.quotes.get(INSTRUMENT) if monitor is not None else None
        if monitor is None or quote is None or not quote.bid or not quote.ask or quote.ask < quote.bid:
            return None
        if quote.quote_time is None or quote.observed_at is None or not monitor.verdict(INSTRUMENT, now=now).current:
            return None
        if (now - quote.observed_at).total_seconds() > ledger.MAX_GAP_SECONDS:
            return None
        return Market(float(quote.bid), float(quote.ask), quote.quote_time, quote.observed_at,
                      late=(now - quote.quote_time).total_seconds() > ledger.MAX_GAP_SECONDS)  # fmt: skip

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
        now, started, worked = now or datetime.now(UTC), time.perf_counter(), time.thread_time()
        spans: dict[str, float] = {}
        if self.last_tick is not None and (gap := (now - self.last_tick).total_seconds()) > LATE_TICK_SECONDS:
            self.overload_until = now + OVERLOAD_PAUSE
            before = self.overload if self.overload and self.overload["at"] == self.last_tick.isoformat() and "spans" in self.overload else None
            # the pass before was itself the reason: its parts stay in the record
            self._overloaded(now, "between_passes", LATE_TICK_SECONDS, gap, **(
                {"pass_seconds": before["seconds"], "cpu_seconds": before["cpu_seconds"], "spans": before["spans"]} if before else {}))  # fmt: skip
        self.last_tick = now
        changed, good = False, False
        for step in (self._protect, self._enter_step):
            good, name, begun = False, "protect" if step == self._protect else "entries", time.perf_counter()
            judged: float | None = None
            try:
                try:
                    with self.ctx.database.session() as db:
                        moved, good = step(db, now)
                        judged = time.perf_counter()
                finally:  # a commit that took long and then failed is still a commit
                    ended = time.perf_counter()
                    spans |= {name: ended - begun} if judged is None else {name: judged - begun, f"{name}_commit": ended - judged}
                changed |= moved
            except ledger.LedgerError as error:
                self.log.error("scalping PAPER halted: %s", error)
                self._halt(str(error), now)
                return True
            except Exception:
                self.log.exception("scalping PAPER: this step was lost")
            else:
                if step == self._protect:  # what was stored was processed, even when one part of it failed
                    self.recovered, self.pending_halt, self.last_quote = True, None, self.reading or self.last_quote
                    self._stored()
            if not good:
                break
            if not self.running:
                break
        if not good:
            self._failed(now)
            if len(self._recent_failures(now)) >= HALT_ERRORS:
                self._halt(f"{HALT_ERRORS} failed passes within {ERROR_WINDOW.seconds // 60} minutes", now)
                changed = True
        spent = time.perf_counter() - started
        self.durations.append(spent)
        if spent > SLOW_TICK_SECONDS:
            self.overload_until = now + OVERLOAD_PAUSE
            self._overloaded(now, "pass_seconds", SLOW_TICK_SECONDS, spent, cpu_seconds=round(time.thread_time() - worked, 3),
                             spans={k: round(v, 3) for k, v in spans.items()})  # fmt: skip
        return changed

    def _overloaded(self, now: datetime, limit: str, limit_seconds: float, seconds: float, **facts: Any) -> None:
        self.overload = {"limit": limit, "limit_seconds": limit_seconds, "seconds": round(seconds, 3), "at": now.isoformat(), **facts}
        self.slow.append(self.overload)

    def _stored(self) -> None:
        """The protection of this pass is committed."""

    def _failed(self, now: datetime) -> None:
        self.failures.append(now)

    def _observe(self, db: Session, row: ScalpAccount, p: ScalpPosition, market: Market, config: ScalpingConfig, now: datetime) -> bool:
        if ledger.ticked(p):  # opened by the tick protocol, whose permission was taken away: protected, but no evidence any more
            ledger.taint(db, p, "polled_after_ticks")
        return ledger.observe(db, row, p, market, config, now) is not None

    def _recent_failures(self, now: datetime) -> list[datetime]:
        return [at for at in self.failures if now - at < ERROR_WINDOW]

    def _halt(self, reason: str, now: datetime) -> None:
        self.running = False
        try:
            with self.ctx.database.session() as db:
                row = ledger.lock(db)
                if row is not None and row.status != "halted":
                    ledger.set_status(db, row, "halted", reason, now)
        except Exception:
            self.pending_halt = reason
            self.log.exception("scalping PAPER: the halt could not be stored; the next good pass stores it")

    def _protect(self, db: Session, now: datetime) -> tuple[bool, bool]:
        """Everything that only reduces risk. Returns (something changed, everything worked)."""
        seen = ledger.account(db)
        self.follow(db, seen)
        if seen is None:
            self.running, self.blockers = False, ("not_activated",)
            return False, True
        if seen.status != "running" and not seen.flatten_requested and not ledger.active_positions(db):
            self.running, self.blockers = False, (seen.status,)
            return False, True
        row = ledger.lock(db)
        assert row is not None
        active = ledger.active_positions(db)
        if row.status != "halted":  # a halted ledger still protects its open positions
            ledger.verify(db, row, active)
        config, problem = self._config(db, row)
        used_up = "the virtual account is used up" if row.balance <= 0 else None
        changed = self._status(db, row, problem or self.pending_halt or used_up, now)
        if not self.recovered:
            ledger.event(db, now, "account", "recovered", details={"open": sum(p.status == "open" for p in active)})
        for p in active:  # a waiting intent survives neither a restart nor the end of the run
            if p.status == "reserved" and (row.status != "running" or not self.recovered):
                changed |= ledger.cancel(db, p, "restart" if row.status == "running" else "not_running", now)
        good = True
        market, server, halt = self._protection_market(now), self.server(), self._kill_switch()
        if market is not None:
            self._begin_day(db, row, market, config, now)  # before any exit: its loss belongs to this day
            for p in active:
                if p.status != "open":
                    continue
                try:
                    with db.begin_nested():  # one unreadable position never keeps another one from its stop
                        ledger.same_source(db, p, server, self.source())
                        changed |= self._observe(db, row, p, market, config, now)
                except Exception:
                    good = False
                    self.log.exception("scalping PAPER: position %s could not be evaluated", p.id)
        tripped = False
        try:
            limits = self.limits() or Limits()
        except Exception:  # the experiment's own limit still applies
            good, limits = False, Limits()
            self.log.exception("scalping PAPER: the global limits could not be read")
        try:
            with db.begin_nested():  # never undoes an exit of this pass
                tripped = self._breaker(db, row, market, config, limits, now)
        except Exception:
            good = False
            self.log.exception("scalping PAPER: the daily breaker could not be evaluated")
        moved, closed = self._flatten(db, row, market, config, now, tripped, halt)
        changed, good = changed or moved, good and closed
        self.running = row.status == "running"
        if not self.running:
            self.blockers = (row.status,)
        return changed, good

    def _status(self, db: Session, row: ScalpAccount, problem: str | None, now: datetime) -> bool:
        """End the run when it may not go on. Open positions are still protected to their exit."""
        if row.status != "running":
            return False
        if problem is not None:
            ledger.set_status(db, row, "halted", problem, now)
            return True
        if not self.ctx.settings.scalping_paper:
            ledger.set_status(db, row, "stopped", "the server no longer allows it: a new activation is needed", now)
            return True
        return self._outdated(db, row, now)

    def _enter_step(self, db: Session, now: datetime) -> tuple[bool, bool]:
        """Everything that can add risk, on the state the protection has just stored."""
        row = ledger.lock(db)
        if row is None or row.status != "running":  # stopped in between
            self.running = False
            return False, True
        config, problem = self._config(db, row)
        if problem is not None:
            return False, False
        market, limits = self._entry_market(now), self.limits()
        changed_source = market is not None and self._source_changed(db, row)  # after the quote: one of a new account finds it changed
        state = ledger.portfolio(db, row, ledger.active_positions(db), market, config, now, day=self.day(now))
        blockers = self._blockers(row, market, config, limits, self._kill_switch(), state, now, changed_source)
        self.blockers = tuple(blockers)
        changed = self._intents(db, row, market, config, limits or Limits(), now, blockers)
        if not blockers and market is not None and limits is not None:
            changed |= self._signals(db, row, market, config, limits, now)
        elif blockers and self.records_blocked() and market is not None and limits is not None and row.status == "running":
            changed |= self._signals(db, row, market, config, limits, now, blocked=blockers)
        return changed, True

    def _config(self, db: Session, row: ScalpAccount) -> tuple[ScalpingConfig, str | None]:
        """The experiment's configuration, or what is needed to protect its positions and why it cannot go on."""
        found = ledger.experiment(db, row)
        if found is None:
            return ScalpingConfig(), "the account has no experiment"
        if cv.sha256(found.config) != found.config_sha256:  # the stored text itself, never a newer model's rendering of it
            return for_protection(found.config), "the experiment's configuration does not match its sha256"
        try:
            return ScalpingConfig.model_validate(found.config), None
        except ValueError:
            return for_protection(found.config), "this release cannot use the experiment's configuration"

    def _outdated(self, db: Session, row: ScalpAccount, now: datetime) -> bool:
        """A release with another protocol, or the end of the observation, stops the entries."""
        found = ledger.experiment(db, row)
        assert found is not None
        reason = None
        if not self.supports(found.protocol_sha256):
            reason = "this release has another protocol: it needs a new activation"
        elif ledger.trading_days(db, found.id, before=self.day(now), sessions=self.sessions()) >= protocol.MAX_TRADING_DAYS:
            reason = f"the observation ended after {protocol.MAX_TRADING_DAYS} trading days"
        if reason is None:
            return False
        ledger.set_status(db, row, "stopped", reason, now)
        return True

    @staticmethod
    def _kill_switch() -> Any:
        from maq_api.services.engine_guard import SCALPING, halted

        return halted(SCALPING)  # the global switch only; an unreadable file counts as engaged

    def _begin_day(self, db: Session, row: ScalpAccount, market: Market, config: ScalpingConfig, now: datetime) -> None:
        state = ledger.portfolio(db, row, ledger.active_positions(db), market, config, now, day=self.day(now))
        assert state is not None  # there is a price
        ledger.ensure_day(db, state, now, day=self.day(now), since=self.day_began(now) if self.sessions() else None)

    def _breaker(self, db: Session, row: ScalpAccount, market: Market | None, config: ScalpingConfig, limits: Limits,
                 now: datetime) -> bool:  # fmt: skip
        """Whether the day's breaker is tripped, tripping it when the limit is reached."""
        state = ledger.portfolio(db, row, ledger.active_positions(db), market, config, now, day=self.day(now))
        if state is None:
            return ledger.breaker_tripped(db, now, day=self.day(now))
        if not state.breaker_tripped and risk.breaker_hit(config, limits, state):
            ledger.trip_breaker(db, state, now, day=self.day(now))
            return True
        return state.breaker_tripped

    def _flatten(self, db: Session, row: ScalpAccount, market: Market | None, config: ScalpingConfig, now: datetime,
                 tripped: bool, halt: Any) -> tuple[bool, bool]:  # fmt: skip
        """Close every virtual position at the observed price, each on its own. Without a price it is tried again on the next
        pass. Returns (something changed, everything worked)."""
        reason = ("emergency_stop" if row.flatten_requested else "daily_breaker" if tripped
                  else "kill_switch" if halt is not None and halt.flatten else None)  # fmt: skip
        if reason is None:
            return False, True
        changed, good = False, True
        for p in ledger.active_positions(db):
            try:
                with db.begin_nested():
                    if p.status == "reserved":
                        changed |= ledger.cancel(db, p, reason, now)
                    elif market is not None:
                        changed |= ledger.close(db, row, p, ledger.closing_level(p, market), reason, market, config, now,
                                                ledger.position_notes(p))
            except Exception:
                good = False
                self.log.exception("scalping PAPER: position %s could not be closed", p.id)
        if row.flatten_requested and not ledger.active_positions(db):
            row.flatten_requested = False
            db.flush()
            ledger.event(db, now, "account", "flattened")
            changed = True
        return changed, good

    def _blockers(self, row: ScalpAccount, market: Market | None, config: ScalpingConfig, limits: Limits | None, halt: Any,
                  state: Portfolio | None, now: datetime, changed_source: bool) -> list[str]:  # fmt: skip
        """Why no entry is possible right now, whatever the signal."""
        from maq_api.fusion2 import resources

        age = (now - market.quote_time).total_seconds() if market is not None else None
        checks = (
            ("not_running", row.status != "running"),
            ("kill_switch", halt is not None),
            ("risk_config_unavailable", limits is None),
            ("source_unavailable", self.monitor is None),
            ("quote_source_changed", changed_source),
            ("quote_unavailable", market is None),
            ("quote_too_old", age is not None and age > config.max_quote_age_seconds),
            ("quote_clock_ahead", age is not None and age < -protocol.MAX_CLOCK_AHEAD_SECONDS),
            ("server_clock_unknown", self._server_offset() is None),
            ("equity_unavailable", state is None),
            ("daily_loss_breaker", state is not None
             and (state.breaker_tripped or risk.breaker_hit(config, limits or Limits(), state))),
            *self.schedule_blockers(now, config),
            *self.live_blockers(now),
            ("overload", self.overload_until is not None and now < self.overload_until),
            ("repeated_errors", len(self._recent_failures(now)) >= MAX_ERRORS),
            ("low_disk", resources.collection_paused()),
        )  # fmt: skip
        return [code for code, blocked in checks if blocked]

    def _server_offset(self) -> float | None:
        read = getattr(self.monitor, "server_offset_hours", None)
        return read() if read is not None else None

    def _intents(self, db: Session, row: ScalpAccount, market: Market | None, config: ScalpingConfig, limits: Limits,
                 now: datetime, blockers: list[str]) -> bool:  # fmt: skip
        """Fill a waiting intent at the first later quote, or release it."""
        changed = False
        waiting = {"quote_unavailable", "quote_too_old", "equity_unavailable"}  # may pass before the intent expires
        hard = [b for b in blockers if b not in waiting]
        for p in [p for p in ledger.active_positions(db) if p.status == "reserved"]:
            reason = hard[0] if hard else "intent_expired" if now >= p.reserve_expires_at else None
            facts = p.details or {}
            if reason is None and (facts.get("broker_server") != self.server() or facts.get("source", self.source()) != self.source()):
                reason = "quote_source_changed"
            if reason is None:
                if blockers or market is None or not self._reached(p, market) or market.spread > config.max_spread:
                    continue
                reason = self._fill_problem(db, row, p, market, config, limits, now)
            if reason is not None:
                changed |= ledger.cancel(db, p, reason, now, self.why([reason]))
            else:
                changed |= ledger.fill(db, p, market, config, now, server=self.server(), decided=self._decided(p))  # type: ignore[arg-type]
        return changed

    def _reached(self, p: ScalpPosition, market: Market) -> bool:
        """Whether this quote may fill the intent. Versions 1 to 6: any quote newer than the signal's, also one made before the decision."""
        return market.quote_time > p.signal_quote_time

    def _decided(self, p: ScalpPosition) -> datetime | None:
        """When the decision was stored, for the record of the entry. Only version 7 knows it."""
        return None

    def _fill_problem(self, db: Session, row: ScalpAccount, p: ScalpPosition, market: Market, config: ScalpingConfig,
                      limits: Limits, now: datetime) -> str | None:  # fmt: skip
        """The price has moved since the signal: every rule that depends on it is asked again."""
        wanted, price = (p.signal_ask, market.ask) if p.side == "BUY" else (p.signal_bid, market.bid)
        if abs(price - wanted) > 0.5 * p.stop_distance:
            return "price_moved"
        active = ledger.active_positions(db)
        atr = float(((p.details or {}).get("signal") or {}).get("atr_m1") or 0.0)
        others = ledger.exposures([q for q in active if q.id != p.id], market, config, now)
        conflict = risk.entry_conflict(config, p.side, atr, market, others)
        if conflict is not None:
            return conflict.code
        state = ledger.portfolio(db, row, active, market, config, now, day=self.day(now))
        worst = risk.day_worst_case(state) if state is not None else None
        if state is None or state.baseline is None or worst is None:
            return "daily_baseline_missing"
        return "daily_risk_exhausted" if worst > risk.daily_limit(config, limits, state.baseline) + risk.EPS else None

    # ------------------------------------------------------------ entries
    def _signals(self, db: Session, row: ScalpAccount, market: Market, config: ScalpingConfig, limits: Limits,
                 now: datetime, blocked: list[str] | None = None) -> bool:  # fmt: skip
        """``blocked``: the minute's entry is refused for these reasons; its signals are only judged and recorded, nothing is reserved."""
        from maq_api.services.signal_paper import checked_tick_value

        bars, monitor = self.bars, self.monitor
        if monitor is None:
            return False
        if bars is None or not bars.m1 or bars.server != self.server() or bars.source not in (None, self.source()) or bars.m1[-1].time == self.evaluated:
            return False
        if blocked is not None and (bars.m1[-1].time == self.recorded or "low_disk" in blocked):
            return False  # recorded once per bar; a full disk gets no more records
        bar = bars.m1[-1].time
        closed_for = now - (bar + timedelta(minutes=1))
        if closed_for > MAX_SIGNAL_AGE or closed_for < timedelta(0):
            return False
        if not bars.m5 or now - bars.m5[-1].time > timedelta(minutes=11):
            return False
        spec = monitor.snapshot.specs.get(INSTRUMENT) or {}
        currency = getattr(getattr(monitor.snapshot, "account", None), "currency", None)
        tick, _, _ = checked_tick_value(spec, currency, (market.bid + market.ask) / 2)
        size = float(spec.get("tick_size") or 0)
        if blocked is None:
            self.evaluated = bar
        else:
            self.recorded = bar  # recorded, but not consumed: a pass whose blockers cleared may still enter on this bar
        if not tick or size <= 0:
            ledger.event(db, now, "decision", "refused", code="tick_value_unavailable")
            return True
        value = tick / size
        found = self._found(bars, market, value, config)
        conflict = len({c.side for c in found}) > 1
        for c in found:
            code, facts = (blocked[0], {"blockers": blocked, **self.why(blocked)}) if blocked else ("conflicting_signals", {}) if conflict else self._enter(
                db, row, c, market, config, limits, spec, value, now)  # fmt: skip
            ledger.event(db, now, "decision", "accepted" if code == "reserved" else "refused", entity=c.signal_id,
                         code=None if code == "reserved" else code,
                         details={"strategy": c.strategy, "side": c.side, "bar_time": bar.isoformat(), **facts})  # fmt: skip
        return bool(found)

    def _found(self, bars: Bars, market: Market, value: float, config: ScalpingConfig) -> list[Candidate]:
        """The signals of the newest bar."""
        return signals.evaluate(bars.m1, bars.m5, market.spread, value, config)

    def _enter(self, db: Session, row: ScalpAccount, c: Candidate, market: Market, config: ScalpingConfig, limits: Limits,
               spec: dict[str, Any], value: float, now: datetime) -> tuple[str, dict[str, Any]]:  # fmt: skip
        if ledger.known_signal(db, c.signal_id):
            return "duplicate_signal", {}
        active = ledger.active_positions(db)
        state = ledger.portfolio(db, row, active, market, config, now, day=self.day(now))
        if state is None:
            return "equity_unavailable", {}
        result = risk.decide(config, limits, state, c, market, spec, value, now)
        if not isinstance(result, Approved):
            return result.code, result.facts
        margin, problem = self._margin(active, state, result.volume, market, limits, spec, now)
        if problem is not None:
            return problem, {}
        quote = {"signal_quote": {"age_s": round((now - market.quote_time).total_seconds(), 2)},
                 "broker_server": self.server(), "source": self.source(), "ai_context": self._ai_context(db, now),
                 **self._entry_facts(now)}  # fmt: skip
        position: ScalpPosition = ledger.reserve(db, row, active, c, result, market, margin, config, now, quote)
        return "reserved", {"position": position.id}

    def _margin(self, active: list[ScalpPosition], state: Portfolio, volume: float, market: Market, limits: Limits,
                spec: dict[str, Any], now: datetime) -> tuple[float, str | None]:  # fmt: skip
        """The PAPER margin model of the Intraday ledger, on this account's own equity and positions."""
        from maq_api.services.signal_paper import _account_terms, paper_margin
        from maq_risk.sizing import SizingRefused

        terms = _account_terms(self.monitor, now)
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
