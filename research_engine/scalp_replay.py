"""R1-R3: the scalping replay of the research engine (``techi-scalp-replay/1``, bar-based fill model ``techi-scalp-bar-fill/1``).

A ``backtest`` job whose ``strategy_version`` names a ``techi-scalp-variant/1`` document (``research.scalp_study``) is
run here by ``runner.run_backtest``: one variant of the frozen preregistration, one cost scenario, one window. The
production code is reused UNCHANGED and only composed: ``scalping.signals.evaluate`` (B0's decisions),
``scalping.risk.decide`` (every entry rule, cooldown and size: 0.25 % / 5 positions / 1.25 % aggregate / 3 % per
session), ``scalping.risk.breaker_hit`` and ``scalping.schedule`` (the New York broker schedule of P4 with its reopen
and close guards; the loss budget per session). A variant only transforms B0's candidates (stop, filter, entry);
``maq_api.scalping`` is never edited.

Hold-out and data (as every runner job): the job window ends at or before 2026-08-10 (``jobs.parse_spec``); the dataset
is hash-bound, refused as a whole when it holds a bar at or after the boundary, and its whole range and the range read
(warm-up .. window end) pass the span register for development; in addition the replay reads D data only. M1 is the
dataset's own timeframe (``research.resolution``: ``native``); M5 and H1 context are derived by the ONE rule
(third-party M1 -> ``techi-aggregate-m1/1``, complete buckets only), from M1 bars that close at or before the window end.
Every trade lies inside the window (a position is only opened when its time limit ends inside it).

Fill model (``FILL_MODEL``; conservative, bar-based, never a tick):
* a signal of the completed M1 bar t is decided at t + 1 min and filled at the OPEN of bar t+1 (no bar at t+1 = no
  fill): BUY at bid open + modeled spread + slippage, SELL at bid open - slippage (``risk.Market.entry_fill``);
* the spread is the cost file's session spread model (``techi-research-costs/2``, ``engine.SpreadModel.at``), never a
  bar column; the ask of every bar = its bid + that spread;
* exits on the following bars, the live order: a quote beyond the stop at a bar open closes there (worse than the
  stop); beyond the target at the open closes at the target (``gap_unresolved`` after a missing minute); the time limit
  (900 s) closes at the open of the bar where it is reached; inside a bar the stop first, then the target (a bar that
  touches both is a stop); every exit pays the scenario's slippage, every position its commission;
* limit entries (S5 / S6) fill at the limit only when a later bar trades THROUGH it by at least one spread on the
  executable side, at the limit plus adverse slippage; on the fill bar only the stop is checked (the order inside the
  bar is unknown);
* the session breaker is judged on every bar close (realized + unrealized); when it trips every position closes at that
  close. Equity inside a bar is not seen;
* a cost scenario never changes which trades are taken: the path (signals, stop / target construction, the spread
  limit, sizing, exits, cooldowns, the breaker) runs on the cost file's BASE scenario (``base_costs``) and the scenario
  re-prices the same trades (``reprice``): a market BUY fill pays its stressed spread, every fill its stressed
  slippage, every lot its stressed commission, an ask-side exit at an observed quote its stressed spread; stop, target
  and limit levels keep their price.

Excursions (R3): MFE / MAE until the exit on the exit side, in price and in price R (excursion / stop distance); the
counterfactual over a fixed 15-minute horizon from the fill and the S11 horizons by ``maq_api.intelligence
.counterfactual.evaluate`` (stop first on ambiguous bars, a constant spread of the fill moment); money R = net / planned
loss, reported apart. Nothing after the window end is read for them (a horizon that would need it is
``insufficient_data``).
"""

from __future__ import annotations

import bisect
import hashlib
import importlib
import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.intelligence import counterfactual as cf
from maq_api.research import jobs, resolution
from maq_api.research import scalp_study as study
from maq_api.scalping import risk, schedule, signals
from maq_api.scalping.config import INITIAL_BALANCE, ScalpingConfig
from maq_api.scalping.risk import Approved, Candidate, Exposure, Limits, Market, Portfolio
from maq_api.services.freshness import new_york_offset
from maq_api.services.stops import atr
from research_engine import backtest, engine, runner
from research_engine.runner import RunError

BLOCK_FORMAT: Final = "techi-scalp-replay/1"
FILL_MODEL: Final = "techi-scalp-bar-fill/1"
#: the completed bars the live engine hands ``signals.evaluate`` (``services.scalping_bars.COUNT``; pinned by a test)
LIVE_BARS: Final = 120
#: the live engine skips a decision when its newest M5 bar is older than this (``scalping.engine.Engine._signals``)
M5_STALE: Final = timedelta(minutes=11)
ONE_MINUTE: Final = timedelta(minutes=1)
#: the volume grid's upper bound is not in the cost file's contract; 0.25 % of 10,000 USD never comes near it
VOLUME_MAX: Final = 100.0
#: ``scalping.ledger.MIN_RELIABLE_HOLD_SECONDS``: a position younger than this has no reliable value yet
SHORT_HOLD_SECONDS: Final = 10.0
#: the files whose content decides a scalp replay value, beside the runner's engine identity (hashed in this order)
SCALP_FILES: Final = ("research/scalp_study.py", "scalping/signals.py", "scalping/risk.py", "scalping/config.py",
                      "scalping/schedule.py", "scalping/session.py", "services/stops.py", "services/freshness.py",
                      "intelligence/counterfactual.py", "research/resolution.py",
                      "factory/market_research.py")  # fmt: skip
#: sizing modules of other workspace packages the replay's decisions read (``scalping.risk`` -> ``maq_risk.sizing``
#: -> ``maq_core.domain``): (package, file), hashed after ``SCALP_FILES``
SCALP_PACKAGE_FILES: Final = (("maq_risk", "sizing.py"), ("maq_core", "domain.py"))
LIMITATIONS: Final = (
    "bar-based fills on third-party M1 bid bars: never a tick fill; the order of events inside a bar is unknown (stop "
    "first; a limit fill bar checks the stop only)",
    "the spread is the modeled session spread of the cost file, constant inside each session bucket; HistData's own "
    "ask is never read",
    "the decision and the fill use the same quote (the open of the next bar): the live 'price_moved' refusal between "
    "reservation and fill cannot occur",
    "the session breaker is judged on bar closes only; equity inside a bar is not seen",
    "at most one entry per bar (the live 30 s cooldown with every decision of a bar at the same moment)",
    "intraday exits are stamped at the end of their bar (minute resolution); cooldowns count from then",
    "no margin check (the cost file has no margin model); the live global risk limits are not read (only the "
    "experiment's own: Limits() with the configuration's 0.25 % / 5 / 1.25 % / 3 %)",
    "the volume grid's maximum is VOLUME_MAX and the broker's stops level is 0 (not in the cost file)",
    "M5 and H1 context are complete buckets of the M1 data; the live engine reads the broker's own M5 bars",
    "limit orders of S5 / S6 are research-only: they reserve no slot while they wait (the live engine has no limit)",
    "positions are never held across a session close (the schedule's close guard), so no swap is charged",
    "B0 uses the P4 broker schedule on the New York clock (scalping.schedule: reopen and close guards, holidays, the "
    "loss budget per session), not P1's configured 07-20 UTC entry hours",
    "cost stress is an overlay on ONE path: entries, exits, stop / target construction, sizing, the spread limit and "
    "every portfolio rule are decided with the base scenario's spread and costs; a stress scenario re-prices the same "
    "trades (market BUY fills pay the stressed spread, every fill the stressed slippage, every lot the stressed "
    "commission, an ask-side exit at an observed quote the stressed spread); stop, target and limit levels keep "
    "their price",
    "the runner.py dispatch moves the general research engine identity (engine_source_sha256 8ae72e6a8351... -> "
    "853e34b04f63... with this change): validator reproductions of evidence recorded before it report 'mismatch' on "
    "the new image by design",
)


def engine_identity() -> str:
    """The scalp replay identity: the runner's ``engine_source_sha256`` + this module + ``SCALP_FILES``."""
    import maq_api

    package = Path(maq_api.__file__).resolve().parent
    digest = hashlib.sha256(runner.engine_source_sha256().encode() + b"\0")
    digest.update(b"scalp_replay.py\0" + Path(__file__).read_bytes() + b"\0")
    for name in SCALP_FILES:
        digest.update(f"maq_api/{name}".encode() + b"\0" + (package / name).read_bytes() + b"\0")
    for module, name in SCALP_PACKAGE_FILES:
        root = Path(importlib.import_module(module).__file__ or "").resolve().parent
        digest.update(f"{module}/{name}".encode() + b"\0" + (root / name).read_bytes() + b"\0")
    return digest.hexdigest()


# ---------------------------------------------------------------------------- state
@dataclass
class Position:
    seq: int
    candidate: Candidate
    side: str  # BUY | SELL
    fill_index: int
    fill_time: datetime
    entry: float
    stop_level: float
    target_level: float
    volume: float
    risk_money: float
    expires_at: datetime
    spread: float
    limit: bool
    facts: dict[str, Any]
    best: float = 0.0
    worst: float = 0.0
    gap: bool = False

    @property
    def sign(self) -> float:
        return 1.0 if self.side == "BUY" else -1.0


@dataclass
class Order:
    """A research-only limit entry (S5 / S6) waiting for a bar that trades through it."""

    candidate: Candidate
    price: float
    last_time: datetime
    facts: dict[str, Any]


@dataclass
class Closed:
    position: Position
    exit_index: int
    exit_time: datetime
    exit_price: float
    reason: str
    gross: float
    commission: float
    net: float
    inconclusive: bool
    observed: bool  # closed at an observed quote (not at a stop / target level): an ask-side exit pays the spread


@dataclass
class Book:
    balance: float
    peak: float
    unproven: float = 0.0
    open: list[Position] = field(default_factory=list)
    closed: list[Closed] = field(default_factory=list)
    baselines: dict[str, float] = field(default_factory=dict)
    tripped: set[str] = field(default_factory=set)
    entries: deque[datetime] = field(default_factory=deque)
    losses: dict[str, datetime] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    seq: int = 0

    def skip(self, code: str, n: int = 1) -> None:
        self.skipped[code] = self.skipped.get(code, 0) + n


# ---------------------------------------------------------------------------- context features
class Regime:
    """Causal regime context at a decision: ATR(M5) percentile among the M5 ATRs of the last ``days`` and the H1 trend
    (``signals.trend`` on H1: the EMA20/EMA50 rule with 0.25 ATR). Completed bars only."""

    def __init__(self, m5: Sequence[engine.Bar], h1: Sequence[engine.Bar], days: int = 20) -> None:
        self.m5, self.h1, self.span = m5, h1, timedelta(days=days)
        self.k5 = self.k1 = 0  # completed bars so far
        self.values: list[float] = []  # sorted ATR(M5) values inside the lookback
        self.queue: deque[tuple[datetime, float]] = deque()

    def advance(self, now: datetime) -> None:
        while self.k5 < len(self.m5) and self.m5[self.k5].time + timedelta(minutes=5) <= now:
            self.k5 += 1
            if self.k5 >= 15:
                width = atr(_rows(self.m5[self.k5 - 15 : self.k5]))
                if width:
                    end = self.m5[self.k5 - 1].time
                    self.queue.append((end, width))
                    bisect.insort(self.values, width)
        while self.queue and self.queue[0][0] < now - self.span:
            _, old = self.queue.popleft()
            del self.values[bisect.bisect_left(self.values, old)]
        while self.k1 < len(self.h1) and self.h1[self.k1].time + timedelta(hours=1) <= now:
            self.k1 += 1

    def m5_window(self) -> Sequence[engine.Bar]:
        return self.m5[max(0, self.k5 - LIVE_BARS) : self.k5]

    def atr_percentile(self, now: datetime) -> float | None:
        """The share of the lookback's ATR(M5) values below the newest one; None without a full lookback."""
        if self.k5 < 15 or not self.queue or self.m5[0].time > now - self.span:
            return None
        current = self.queue[-1][1]
        return bisect.bisect_left(self.values, current) / len(self.values)

    def h1_trend(self) -> int | None:
        found = signals.trend(self.h1[max(0, self.k1 - LIVE_BARS) : self.k1])
        return None if found is None else found[0]


def _rows(bars: Sequence[engine.Bar]) -> list[dict[str, float]]:
    return [{"high": b.high, "low": b.low, "close": b.close} for b in bars]


# ---------------------------------------------------------------------------- variants
def _target(stop: float, cost: float, config: ScalpingConfig) -> float:
    """``signals.evaluate``'s target rule for another stop: net reward/risk ``TARGET_R`` after costs."""
    return max(signals.TARGET_R, config.min_reward_risk) * (stop + cost) + cost


def _fractal(m1: Sequence[engine.Bar], side: str, size: int) -> float | None:
    """The newest confirmed ``size``-bar fractal low (BUY) / high (SELL) before the signal bar's close."""
    half = size // 2
    for c in range(len(m1) - 1 - half, half - 1, -1):
        around = [*m1[c - half : c], *m1[c + 1 : c + half + 1]]
        if side == "BUY" and all(m1[c].low < b.low for b in around):
            return m1[c].low
        if side == "SELL" and all(m1[c].high > b.high for b in around):
            return m1[c].high
    return None


def transform(v: study.Variant, found: Sequence[Candidate], m1: Sequence[engine.Bar], m5: Sequence[engine.Bar],
              spread: float, cost: float, config: ScalpingConfig, regime: Mapping[str, Any],
              book: Book) -> list[tuple[Candidate, float | None]]:  # fmt: skip
    """B0's candidates of one bar -> the variant's (candidate, limit price or None for a market entry)."""
    last = m1[-1]
    out: list[tuple[Candidate, float | None]] = []
    for c in found:
        if c.strategy not in v.strategies:
            book.skip("variant_strategy_disabled")
            continue
        if v.regime_band is not None:
            pct = regime.get("atr_m5_percentile")
            if pct is None:
                book.skip("regime_history_short")
                continue
            if not v.regime_band[0] <= pct <= v.regime_band[1]:
                book.skip("regime_outside_band")
                continue
            if v.h1_trend_agreement and regime.get("h1_trend") != (1 if c.side == "BUY" else -1):
                book.skip("regime_h1_disagrees")
                continue
        level = None
        if c.strategy == "breakout":
            window = m1[-signals.LOOKBACK - 1 : -1]
            level = max(b.high for b in window) if c.side == "BUY" else min(b.low for b in window)
            if v.breakout_close_beyond_atr is not None:
                beyond = (last.close - level) if c.side == "BUY" else (level - last.close)
                too_wide = v.breakout_max_range_atr is not None and last.high - last.low > v.breakout_max_range_atr * c.atr
                if beyond < v.breakout_close_beyond_atr * c.atr or too_wide:
                    book.skip("breakout_filter")
                    continue
        stop = c.stop_distance
        if v.stop_basis in ("atr_m1", "atr_m5"):
            width = c.atr if v.stop_basis == "atr_m1" else atr(_rows(m5))
            if not width:
                book.skip("stop_basis_unavailable")
                continue
            stop = max(v.stop_k * width, risk.MIN_STOP_SPREADS * spread)
        elif v.stop_basis == "structure":
            swing = _fractal(m1, c.side, v.fractal_bars)
            if swing is None:
                book.skip("no_structure")
                continue
            buffer = v.buffer_spreads * spread
            raw = (last.close + spread - (swing - buffer)) if c.side == "BUY" else (swing + spread + buffer - last.close)
            lo, hi = v.stop_bounds_atr
            stop = max(min(max(raw, lo * c.atr), hi * c.atr), risk.MIN_STOP_SPREADS * spread)
        if stop > signals.MAX_STOP_ATR * c.atr:
            book.skip("stop_above_maximum")
            continue
        if stop != c.stop_distance:
            c = replace(c, stop_distance=stop, target_distance=_target(stop, cost, config))
        limit: float | None = None
        if v.entry == "retest_limit":
            limit = level if c.strategy == "breakout" else None
        elif v.entry == "pullback_limit":
            span = last.high - last.low
            limit = (last.high - v.retracement * span) if c.side == "BUY" else (last.low + v.retracement * span)
        out.append((c, limit))
    return out


# ---------------------------------------------------------------------------- the replay
class Replay:
    def __init__(self, variant: study.Variant, bars: Sequence[engine.Bar], m5: Sequence[engine.Bar],
                 h1: Sequence[engine.Bar], start: int, window: jobs.Window, costs: engine.Costs,
                 contract: engine.Contract) -> None:  # fmt: skip
        assert costs.spread_model is not None
        self.v, self.bars, self.start, self.window = variant, bars, start, window
        self.costs, self.model, self.contract = costs, costs.spread_model, contract
        self.config, self.limits = ScalpingConfig(), Limits()
        self.vpp = contract.value_per_price
        self.cost_in_price = risk.costs_in_price(self.config, self.vpp)
        self.spec = {"volume_min": contract.volume_min, "volume_step": contract.volume_step, "volume_max": VOLUME_MAX,
                     "point": contract.point, "stops_level": 0}  # fmt: skip
        self.regime = Regime(m5, h1, variant.regime_lookback_days)
        self.book = Book(balance=INITIAL_BALANCE, peak=INITIAL_BALANCE)
        self.intents: list[tuple[Candidate, dict[str, Any]]] = []
        self.orders: list[Order] = []
        #: every decision the variant acts on (signal bar, strategy, side, stop, target, limit): the parity record
        self.decisions: list[tuple[datetime, str, str, float, float, float | None]] = []

    # ------------------------------------------------------------ prices
    def spread(self, at: datetime) -> float:
        return self.model.at(at)[0]

    def exit_side(self, side: str, bid: float, spread: float) -> float:
        return bid if side == "BUY" else bid + spread

    def closing_level(self, p: Position, price: float) -> float:
        return min(price, p.target_level) if p.side == "BUY" else max(price, p.target_level)

    def value(self, p: Position, price: float, now: datetime) -> float:
        """``ledger.net_at`` / ``ledger.exposures``: what closing at ``price`` would leave; never positive when the
        position is too young or has seen a gap (no reliable value)."""
        level = self.closing_level(p, price)
        fill = level - p.sign * self.costs.slippage
        net = p.sign * (fill - p.entry) * self.vpp * p.volume - self.costs.commission_per_lot * p.volume
        young = (now - p.fill_time).total_seconds() < SHORT_HOLD_SECONDS
        return min(net, 0.0) if (young or p.gap) else net

    def portfolio(self, now: datetime, prices: Mapping[int, float]) -> Portfolio:
        b = self.book
        while b.entries and now - b.entries[0] >= timedelta(hours=1):
            b.entries.popleft()
        day = schedule.day_key(now)
        held = tuple(Exposure(p.candidate.strategy, p.side, p.entry, p.risk_money,  # type: ignore[arg-type]
                              self.value(p, prices[p.seq], now)) for p in b.open)  # fmt: skip
        losses = {s: t for s, t in b.losses.items() if now - t < timedelta(hours=1)}
        return Portfolio(balance=b.balance - b.unproven, peak_balance=b.peak, baseline=b.baselines.get(day),
                         breaker_tripped=day in b.tripped, exposures=held, entries=tuple(b.entries),
                         strategy_losses=losses, unproven_gain=b.unproven)  # fmt: skip

    def prices_at(self, bar: engine.Bar, *, close: bool) -> dict[int, float]:
        spread = self.spread(bar.time)
        bid = bar.close if close else bar.open
        return {p.seq: self.exit_side(p.side, bid, spread) for p in self.book.open}

    # ------------------------------------------------------------ positions
    def close(self, p: Position, i: int, at: datetime, level: float, reason: str, *, observed: bool) -> None:
        price = level - p.sign * self.costs.slippage
        gross = p.sign * (price - p.entry) * self.vpp * p.volume
        paid = self.costs.commission_per_lot * p.volume
        net = gross - paid
        inconclusive = p.gap or reason in ("gap_unresolved", "data_end")
        b = self.book
        b.open.remove(p)
        b.closed.append(Closed(p, i, at, price, reason, gross, paid, net, inconclusive, observed))
        b.balance += net
        if reason == "gap_unresolved" and net > 0:
            b.unproven += net
        b.peak = max(b.peak, b.balance - b.unproven)
        if net < 0:
            b.losses[p.candidate.strategy] = at

    def observe(self, p: Position, price: float) -> None:
        if p.sign * (price - p.best) > 0:
            p.best = price
        if p.sign * (price - p.worst) < 0:
            p.worst = price

    def at_open(self, p: Position, i: int, bar: engine.Bar, gap: bool) -> bool:
        """The live order on the bar's opening quote: stop, target, time limit. Returns True when it closed."""
        spread = self.spread(bar.time)
        price = self.exit_side(p.side, bar.open, spread)
        p.gap = p.gap or gap
        self.observe(p, price)
        if p.sign * (price - p.stop_level) <= 0:
            self.close(p, i, bar.time, price, "stop_loss", observed=True)
        elif p.sign * (price - p.target_level) >= 0:
            self.close(p, i, bar.time, p.target_level, "gap_unresolved" if gap else "take_profit", observed=False)
        elif bar.time >= p.expires_at:
            level = self.closing_level(p, price)
            self.close(p, i, bar.time, level, "time_limit", observed=level == price)
        else:
            return False
        return True

    def inside(self, p: Position, i: int, bar: engine.Bar, *, stop_only: bool) -> None:
        spread = self.spread(bar.time)
        if p.side == "BUY":
            adverse, favorable = bar.low, bar.high
        else:
            adverse, favorable = bar.high + spread, bar.low + spread
        self.observe(p, adverse)
        end = bar.time + ONE_MINUTE
        if p.sign * (adverse - p.stop_level) <= 0:
            self.close(p, i, end, p.stop_level, "stop_loss", observed=False)
            return
        if stop_only:
            return
        self.observe(p, favorable)
        if p.sign * (favorable - p.target_level) >= 0:
            self.close(p, i, end, p.target_level, "take_profit", observed=False)

    def enter(self, c: Candidate, i: int, now: datetime, market: Market, facts: dict[str, Any], *,
              limit: bool) -> bool:  # fmt: skip
        if now + timedelta(seconds=self.config.max_holding_seconds) + ONE_MINUTE > self.window.end:
            self.book.skip("window_end")
            return False
        blocked = schedule.no_entry(now, self.config.max_holding_seconds)
        if blocked is not None:
            self.book.skip(f"schedule:{blocked}")
            return False
        state = self.portfolio(now, {p.seq: self.exit_side(p.side, market.bid, market.spread) for p in self.book.open})
        decided = risk.decide(self.config, self.limits, state, c, market, self.spec, self.vpp, now)
        if not isinstance(decided, Approved):
            self.book.skip(f"refused:{decided.code}")
            return False
        entry = market.entry_fill(c.side, self.costs.slippage)
        sign = 1.0 if c.side == "BUY" else -1.0
        b = self.book
        b.seq += 1
        p = Position(seq=b.seq, candidate=c, side=c.side, fill_index=i, fill_time=now, entry=entry,
                     stop_level=entry - sign * c.stop_distance, target_level=entry + sign * c.target_distance,
                     volume=decided.volume, risk_money=decided.risk_money,
                     expires_at=now + timedelta(seconds=self.config.max_holding_seconds), spread=market.spread,
                     limit=limit, facts=facts, best=market.exit_side(c.side), worst=market.exit_side(c.side))  # fmt: skip
        b.open.append(p)
        b.entries.append(now)
        return True

    # ------------------------------------------------------------ one bar
    def run(self) -> None:
        bars, b = self.bars, self.book
        for i in range(self.start, len(bars)):
            bar = bars[i]
            gap = i > 0 and bar.time - bars[i - 1].time > ONE_MINUTE
            spread = self.spread(bar.time)
            # 1. the session's frozen baseline, before any exit of the session (ledger.ensure_day)
            day = schedule.day_key(bar.time)
            if day not in b.baselines:
                opened = self.prices_at(bar, close=False)
                equity = b.balance - b.unproven + sum(self.value(p, opened[p.seq], bar.time) for p in b.open)
                b.baselines[day] = max(b.balance - b.unproven, equity)
            # 2. the opening quote of every open position
            for p in list(b.open):
                self.at_open(p, i, bar, gap)
            # 3. market entries decided at the previous bar's close fill at this open
            intents, self.intents = self.intents, []
            if intents:
                if gap or bar.time != bars[i - 1].time + ONE_MINUTE:
                    b.skip("no_quote_after_signal", len(intents))
                else:
                    market = Market(bid=bar.open, ask=bar.open + spread, quote_time=bar.time, observed_at=bar.time)
                    for c, facts in intents:
                        self.enter(c, i, bar.time, market, facts, limit=False)
            # 4. waiting limit orders: a fill only when this bar trades through the limit by the declared spreads
            limit_filled: set[int] = set()
            for o in list(self.orders):
                if bar.time > o.last_time:
                    self.orders.remove(o)
                    b.skip("limit_unfilled")
                    continue
                through = self.v.fill_through_spreads * spread
                if o.candidate.side == "BUY":
                    hit, market = bar.low + spread <= o.price - through, Market(
                        bid=o.price - spread, ask=o.price, quote_time=bar.time, observed_at=bar.time)
                else:
                    hit, market = bar.high >= o.price + through, Market(
                        bid=o.price, ask=o.price + spread, quote_time=bar.time, observed_at=bar.time)
                if hit:
                    self.orders.remove(o)
                    if self.enter(o.candidate, i, bar.time, market, o.facts, limit=True):
                        limit_filled.add(b.seq)
            # 5. inside the bar: stop first, then target (a limit fill bar: the stop only)
            for p in list(b.open):
                self.inside(p, i, bar, stop_only=p.seq in limit_filled)
            # 6. the session breaker on the bar close: tripped once per session; every open position closes there
            end = bar.time + ONE_MINUTE
            closing = self.prices_at(bar, close=True)
            state = self.portfolio(end, closing)
            day = schedule.day_key(end)
            if state.baseline is not None and day not in b.tripped and risk.breaker_hit(self.config, self.limits, state):
                b.tripped.add(day)
                for p in list(b.open):
                    level = self.closing_level(p, closing[p.seq])
                    self.close(p, i, end, level, "daily_breaker", observed=level == closing[p.seq])
            # 7. the signals of this completed bar, decided at its close
            self.decide(i, end)
        for p in list(b.open):  # the data ended inside the window (missing bars): the last close, inconclusive
            last = bars[-1]
            price = self.exit_side(p.side, last.close, self.spread(last.time))
            level = self.closing_level(p, price)
            self.close(p, len(bars) - 1, last.time + ONE_MINUTE, level, "data_end", observed=level == price)

    def decide(self, i: int, now: datetime) -> None:
        b = self.book
        self.regime.advance(now)
        if now + timedelta(seconds=self.config.max_holding_seconds) + ONE_MINUTE > self.window.end:
            return
        if schedule.no_entry(now, self.config.max_holding_seconds) is not None:
            return
        m5 = self.regime.m5_window()
        if not m5 or now - m5[-1].time > M5_STALE:
            b.skip("m5_stale")
            return
        m1 = self.bars[max(0, i - LIVE_BARS + 1) : i + 1]
        spread = self.spread(now)
        found = signals.evaluate(m1, m5, spread, self.vpp, self.config)
        if not found:
            return
        b.skip("signals_b0", len(found))
        regime = {"atr_m5_percentile": self.regime.atr_percentile(now), "h1_trend": self.regime.h1_trend()}
        chosen = transform(self.v, found, m1, m5, spread, self.cost_in_price, self.config, regime, b)
        if len({c.side for c, _ in chosen}) > 1:  # the live rule: signals of both sides on one bar open nothing
            b.skip("conflicting_signals", len(chosen))
            return
        self.decisions += [(m1[-1].time, c.strategy, c.side, c.stop_distance, c.target_distance, limit)
                           for c, limit in chosen]  # fmt: skip
        last = m1[-1]
        span = last.high - last.low
        for c, limit in chosen:
            location = None if span <= 0 else ((last.close - last.low) if c.side == "BUY" else (last.high - last.close)) / span
            facts = {"signal_index": i, "signal_bar": last.time, "close_location": location,
                     "stop_over_bar_range": None if span <= 0 else c.stop_distance / span, **regime}  # fmt: skip
            if self.v.entry == "market" or (self.v.entry == "retest_limit" and limit is None):
                self.intents.append((c, facts))
            elif limit is not None:
                self.orders.append(Order(c, limit, now + timedelta(minutes=self.v.limit_bars - 1), facts))


# ---------------------------------------------------------------------------- the job
def _session_ny(at: datetime) -> str:
    local = at.astimezone(UTC) + new_york_offset(at)
    return study.session_label(local.hour)


@dataclass(frozen=True)
class Priced:
    """One path trade priced under a cost scenario (the overlay)."""

    entry: float
    exit: float
    gross: float
    commission: float
    net: float
    spread: float  # the spread paid at the fill under the scenario
    shift: float  # the adverse price shift against the base path (excursions are re-measured with it)


def reprice(c: Closed, path: engine.Costs, stress: engine.Costs, vpp: float) -> Priced:
    """The overlay: the SAME trade (fill and exit moments, levels, volume) priced with ``stress``. A market BUY fill pays
    the stressed spread, every fill the stressed slippage, every lot the stressed commission, an ask-side (SELL) exit
    at an observed quote the stressed spread of its moment; stop, target and limit levels keep their price."""
    assert path.spread_model is not None and stress.spread_model is not None
    p = c.position
    dslip = stress.slippage - path.slippage
    fill_spread = stress.spread_model.at(p.fill_time)[0]
    dfill = 0.0 if p.limit else fill_spread - p.spread
    if p.side == "BUY":
        entry, exit_ = p.entry + dfill + dslip, c.exit_price - dslip
        shift = dfill + dslip
    else:
        dexit = (stress.spread_model.at(c.exit_time)[0] - path.spread_model.at(c.exit_time)[0]) if c.observed else 0.0
        entry, exit_ = p.entry - dslip, c.exit_price + dexit + dslip
        shift = dslip + (fill_spread - p.spread)  # the ask side of the path is higher by the stressed spread
    gross = p.sign * (exit_ - entry) * vpp * p.volume
    paid = stress.commission_per_lot * p.volume
    return Priced(entry, exit_, gross, paid, gross - paid, p.spread + dfill if p.side == "BUY" else fill_spread,
                  max(shift, 0.0))  # fmt: skip


def _excursions(c: Closed, priced: Priced, bars: Sequence[engine.Bar], path: engine.Costs, stress: engine.Costs,
                vpp: float) -> dict[str, Any]:  # fmt: skip
    """R3: until exit (the path the replay saw, re-measured from the scenario's fill) and the fixed-horizon
    counterfactuals from the fill under the scenario's costs."""
    p = c.position
    stop = p.candidate.stop_distance
    mfe = max(0.0, max(0.0, p.sign * (p.best - p.entry)) - priced.shift)
    mae = max(0.0, p.sign * (p.entry - p.worst)) + priced.shift
    window = [cf.Bar(b.time, b.open, b.high, b.low, b.close) for b in bars[p.fill_index : p.fill_index + 31]]
    bid0 = p.entry - p.spread - path.slippage if p.side == "BUY" else p.entry + path.slippage
    money = cf.Costs(spread=priced.spread, slippage=stress.slippage, commission=stress.commission_per_lot / vpp)
    side: cf.Side = "BUY" if p.side == "BUY" else "SELL"
    free = cf.evaluate(side, p.fill_time, bid0, window, money, cf.Plan(stop=math.inf),
                       horizons=(study.EXCURSION_HORIZON_MINUTES,)).horizons[0]  # fmt: skip
    planned = cf.evaluate(side, p.fill_time, bid0, window, money, cf.Plan(stop=stop, target=signals.TARGET_R * stop),
                          horizons=study.S11_HORIZONS)  # fmt: skip
    horizon: dict[str, Any] = {"status": free.status}
    if free.status == "ok" and free.mfe is not None and free.mae is not None:
        horizon.update({"mfe": round(free.mfe, 6), "mae": round(free.mae, 6), "mfe_r": round(free.mfe / stop, 4),
                        "mae_r": round(free.mae / stop, 4)})  # fmt: skip
    return {"until_exit": {"mfe": round(mfe, 6), "mae": round(mae, 6), "mfe_r": round(mfe / stop, 4),
                           "mae_r": round(mae / stop, 4)},
            "horizon_15": horizon,
            "s11": {str(h.horizon): (h.exit if h.status == "ok" else "insufficient_data") for h in planned.horizons}}  # fmt: skip


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def base_costs(v2: runner.CostsV2) -> engine.Costs:
    """The base scenario of the SAME cost file (multipliers 1, no addition): the path's costs."""
    unstressed = {"id": "base", "spread_multiplier": 1, "slippage_add_points": 0, "commission_multiplier": 1}
    return runner.CostsV2(doc={**v2.doc, "scenario": unstressed}, sha256=v2.sha256).engine_costs()


def _check_costs(costing: runner.Costing, path: engine.Costs, config: ScalpingConfig) -> dict[str, Any]:
    """The cost file's base IS the frozen live cost assumption (slippage 0.10 per side, 7.00 per lot round turn) and a
    stress scenario never lowers it. Anything else is not the preregistered study (``cost_model_mismatch``)."""
    assert costing.v2 is not None
    scenario = dict(costing.v2.doc["scenario"])
    slip, commission = costing.costs.slippage, costing.costs.commission_per_lot
    frozen = (config.slippage_per_side, config.commission_per_lot)
    if abs(path.slippage - frozen[0]) > 1e-9 or abs(path.commission_per_lot - frozen[1]) > 1e-9:
        raise RunError("cost_model_mismatch", f"the base scenario must be slippage {frozen[0]} and commission "
                                              f"{frozen[1]} per lot (the frozen live costs), not {path.slippage} / "
                                              f"{path.commission_per_lot}")  # fmt: skip
    if slip < frozen[0] - 1e-9 or commission < frozen[1] - 1e-9 or float(scenario.get("spread_multiplier", 1)) < 1:
        raise RunError("cost_model_mismatch", "a stress scenario never lowers the frozen live costs")
    return {"scenario": scenario, "slippage": slip, "commission_per_lot": commission,
            "spread_multiplier": scenario.get("spread_multiplier"),
            "path": {"slippage": path.slippage, "commission_per_lot": path.commission_per_lot,
                     "note": "every decision, exit moment, sizing and portfolio rule uses the base scenario; this "
                             "scenario only re-prices the same trades"},
            "sizing_costs": {"slippage_per_side": frozen[0], "commission_per_lot": frozen[1],
                             "note": "sizing and targets use the frozen live configuration"}}  # fmt: skip


def run_job(job: jobs.BacktestJob, strategy_raw: bytes, dataset_raw: bytes, costs_raw: bytes, *,
            purpose: str) -> dict[str, Any]:  # fmt: skip
    """One scalp replay job (``runner.run_backtest`` dispatches here). Refusals are ``RunError`` with a stable code."""
    try:
        doc, variant = study.load_variant(strategy_raw)
    except study.VariantError as error:
        raise RunError("invalid_strategy", str(error)) from error
    if study.version_id(doc) != job.strategy_version:
        raise RunError("strategy_mismatch", "the variant is not the job's strategy version")
    if job.gap_policy is not None or job.features is not None:
        raise RunError("unsupported_strategy_feature", "a scalp replay has no gap policy and no external features")
    if purpose != "development":
        raise RunError("invalid_purpose", "the scalping study reads development data only")
    costing = runner.load_costing(costs_raw)
    if costing.v2 is None or costing.costs.spread_model is None:
        raise RunError("modeled_spread_required", f"a scalp replay needs {runner.COSTS_FORMAT_V2}")
    config = ScalpingConfig()
    path = base_costs(costing.v2)
    execution = _check_costs(costing, path, config)
    third_party, provenance = runner.check_header(dataset_raw, costing)
    source = runner.parse_source(dataset_raw, costing, third_party, provenance, purpose)
    if source.dataset_span["span_class"] != "D":
        raise RunError("span_refused", f"the scalping study reads D data only, not {source.dataset_span['span_class']}")
    kind = "third_party" if third_party else "mt5_export"
    found: dict[str, dict[str, str]] = {}
    for target in ("M1", "M5", "H1"):  # the ONE resolution rule: M1 native, M5 / H1 derived (complete buckets)
        try:
            found[target] = resolution.resolve(kind, source.export.meta.get("timeframe"), target)
        except resolution.ResolutionError as error:
            raise RunError("timeframe_mismatch", str(error)) from error
    if found["M1"]["mode"] != "native" or found["M5"]["method"] != backtest.M1_METHOD:
        raise RunError("timeframe_mismatch", "the scalp replay needs M1 bars of its own (third-party M1 today)")
    window = job.window
    bars = [b for b in source.bars if b.time + ONE_MINUTE <= window.end]  # nothing after the window end is read
    start = next((k for k, b in enumerate(bars) if b.time >= window.start), None)
    if start is None:
        raise RunError("empty_window", "the dataset has no M1 bar inside the window")
    read_span = runner._span(bars[0].time, window.end, purpose, "read range")
    if read_span["span_class"] != "D":
        raise RunError("span_refused", f"the scalping study reads D data only, not {read_span['span_class']}")
    m5, agg5 = backtest.aggregate_m1(bars, "M5")
    h1, agg1 = backtest.aggregate_m1(bars, "H1")
    contract = costing.v2.contract()
    replay = Replay(variant, bars, m5, h1, start, window, path, contract)
    replay.run()
    book = replay.book
    closed = sorted(book.closed, key=lambda c: (c.position.fill_time, c.position.seq))
    for c in closed:  # 5. the result: every trade inside the window
        if not (window.start <= c.position.fill_time and c.exit_time <= window.end):
            raise RunError("result_outside_window", f"a trade at {_iso(c.position.fill_time)} lies outside the window")
    vpp = contract.value_per_price
    stress = costing.costs
    trade_list, extended, engine_trades, nets = [], [], [], []
    for k, c in enumerate(closed):
        p = c.position
        side = p.side.lower()
        priced = reprice(c, path, stress, vpp)
        nets.append(priced.net)
        ex = _excursions(c, priced, bars, path, stress, vpp)
        trade_list.append({"trade_id": k + 1, "side": side, "entry_time": _iso(p.fill_time), "entry_price": priced.entry,
                           "exit_time": _iso(c.exit_time), "exit_price": priced.exit, "volume": p.volume,
                           "stop": p.stop_level, "target": p.target_level,
                           "entry_reason": f"{p.candidate.strategy}_{side}", "exit_reason": c.reason,
                           "gross": round(priced.gross, 6), "commission": round(priced.commission, 6), "swap": 0.0,
                           "spread_cost": round(priced.spread * vpp * p.volume, 6),
                           "slippage_cost": round(2 * stress.slippage * vpp * p.volume, 6),
                           "net": round(priced.net, 6), "mfe": ex["until_exit"]["mfe"], "mae": ex["until_exit"]["mae"]})  # fmt: skip
        facts = p.facts
        extended.append({
            "trade_id": k + 1, "strategy": p.candidate.strategy, "side": p.side, "signal_bar": _iso(facts["signal_bar"]),
            "fill_time": _iso(p.fill_time), "exit_time": _iso(c.exit_time), "exit_reason": c.reason,
            "entry": "limit" if p.limit else "market", "evidence": "inconclusive" if c.inconclusive else "reliable",
            "stop_distance": round(p.candidate.stop_distance, 6), "target_distance": round(p.candidate.target_distance, 6),
            "atr_m1": round(p.candidate.atr, 6), "spread": round(priced.spread, 6), "volume": p.volume,
            "risk_money": round(p.risk_money, 6), "net": round(priced.net, 6),
            "money_r": round(priced.net / p.risk_money, 6), "path_net": round(c.net, 6),
            "session": _session_ny(p.fill_time), "session_date": schedule.session_date(p.fill_time).isoformat(),
            "regime": {"atr_m5_percentile": None if facts.get("atr_m5_percentile") is None
                       else round(float(facts["atr_m5_percentile"]), 4), "h1_trend": facts.get("h1_trend")},
            "s1": {"close_location": None if facts.get("close_location") is None else round(facts["close_location"], 4),
                   "stop_over_bar_range": None if facts.get("stop_over_bar_range") is None
                   else round(facts["stop_over_bar_range"], 4),
                   "seconds_to_exit": round((c.exit_time - p.fill_time).total_seconds(), 1)},
            "excursions": ex,
        })  # fmt: skip
        engine_trades.append(engine.Trade(side=side, signal_index=int(facts["signal_index"]), entry_index=p.fill_index,
                                          entry_time=p.fill_time.isoformat(), entry_price=priced.entry,
                                          volume=p.volume, stop=p.stop_level, target=p.target_level,
                                          exit_index=c.exit_index, exit_time=c.exit_time.isoformat(),
                                          exit_price=priced.exit, reason=c.reason, gross=priced.gross,
                                          commission=priced.commission, net=priced.net))  # fmt: skip
    net = round(sum(nets), 2)
    skipped = dict(sorted(book.skipped.items()))
    digest = hashlib.sha256(runner.canonical({"trades": trade_list, "skipped": skipped})).hexdigest()
    result = engine.Result(trades=engine_trades, equity=[], skipped=skipped)
    out: dict[str, Any] = {
        "format": runner.RESULT_FORMAT_V2, "job_sha256": jobs.spec_sha256(job), "kind": job.kind,
        "strategy_version": job.strategy_version, "dataset": job.dataset, "cost_model": job.cost_model,
        "window": {"start": _iso(window.start), "end": _iso(window.end)}, "holdout_boundary": _iso(jobs.PROTECTED_FROM),
        "bars": {"first": _iso(bars[0].time), "last": _iso(bars[-1].time), "count": len(bars), "warmup": start},
        "trades": len(trade_list), "net": net, "skipped": skipped, "result_digest": digest,
        "engine_sha256": engine_identity(), "trades_sha256": runner.sha256(runner.canonical(trade_list)),
        "trade_list": trade_list,
        "benchmark": runner.g2_benchmark(bars, result, contract, costing.costs, start=start, net=net),
        "costs": costing.v2.summary(),
        "dataset_provenance": {**source.provenance, "aggregation": {"M5": agg5, "H1": agg1}, "resolution": found},
        "span": {"purpose": purpose, "dataset": runner._span_view(source.dataset_span),
                 "read": runner._span_view(read_span)},
        "data_gaps": {"policy": "a fill needs the next M1 bar; a missing minute while a position is open makes its "
                                "result inconclusive (a target first seen after it is gap_unresolved)",
                      "missing_minute_stretches_read": sum(1 for k in range(1, len(bars))
                                                           if bars[k].time - bars[k - 1].time > ONE_MINUTE)},
        "scalping": {
            "format": BLOCK_FORMAT, "fill_model": FILL_MODEL, "study": study.STUDY_FORMAT,
            "prereg_sha256": study.PREREG_SHA256, "variant": doc["id"], "hypothesis": doc["hypothesis"],
            "params": doc["params"], "execution": execution,
            "signals_sha256": runner.sha256(runner.canonical(signals.SIGNALS)),
            "account": {"initial_balance": INITIAL_BALANCE, "final_balance_path": round(book.balance, 2),
                        "final_balance": round(INITIAL_BALANCE + sum(nets), 2),
                        "risk_per_position": config.risk_per_position, "max_positions": config.max_positions,
                        "max_aggregate_risk": config.max_aggregate_risk, "session_loss": config.daily_drawdown_limit,
                        "sessions_breaker_tripped": len(book.tripped), "sessions": len(book.baselines)},
            "limitations": list(LIMITATIONS), "trades": extended,
        },
    }  # fmt: skip
    return out


def is_scalp_strategy(strategy_raw: bytes) -> bool:
    return study.is_variant_document(strategy_raw)


def variant_meta(strategy_raw: bytes) -> tuple[str, str]:
    """(instrument, timeframe) of a staged variant (evidence sealing); ``VariantError`` off the grid."""
    doc, _ = study.load_variant(strategy_raw)
    return str(doc["instrument"]), str(doc["timeframe"])
